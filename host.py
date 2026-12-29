import asyncio
import os
import time
from contextlib import AsyncExitStack
from typing import Any

import httpx
from google import genai
from google.genai import errors, types

from client import MCPClient
from dotenv import load_dotenv

load_dotenv()

GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
MAX_RETRIES = 6

SYSTEM_PROMPT = """You are a weather assistant.
For places in the USA use the weather_USA tools.
For places in Israel use the weather_Israel tools, in this order:
open -> enter city (in Hebrew) -> select -> get content.
Then answer the user's question from the page content, in the user's language."""


class ChatHost:
    def __init__(self):
        self.mcp_clients: list[MCPClient] = [
            MCPClient("./weather_USA.py"),
            MCPClient("./weather_Israel.py"),
        ]
        self.tool_clients: dict[str, tuple[MCPClient, str]] = {}
        self.clients_connected = False
        self.exit_stack = AsyncExitStack()
        # verify=False: content filters (Netfree / Etrog) replace SSL certificates
        self.gemini = genai.Client(
            api_key=os.getenv("GOOGLE_API_KEY"),
            http_options=types.HttpOptions(httpx_client=httpx.Client(verify=False, timeout=120)),
        )

    async def connect_mcp_clients(self):
        """Connect all configured MCP clients once."""
        if self.clients_connected:
            return

        for client in self.mcp_clients:
            if client.session is None:
                await client.connect_to_server()

        if not self.mcp_clients:
            raise RuntimeError("No MCP clients are connected")

        self.clients_connected = True

    async def get_available_tools(self) -> list[types.Tool]:
        """Collect tools from all MCP clients and map them back to their owner."""
        await self.connect_mcp_clients()
        self.tool_clients = {}
        declarations: list[types.FunctionDeclaration] = []

        for client in self.mcp_clients:
            if client.session is None:
                print(f"Warning: MCP client {client.client_name} is not connected, skipping")
                continue

            try:
                response = await client.session.list_tools()
                for tool in response.tools:
                    exposed_name = f"{client.client_name}__{tool.name}"
                    if exposed_name in self.tool_clients:
                        raise RuntimeError(f"Duplicate tool name detected: {exposed_name}")

                    self.tool_clients[exposed_name] = (client, tool.name)
                    # MCP tools describe their inputs with JSON Schema; Gemini accepts it as is.
                    declarations.append(
                        types.FunctionDeclaration(
                            name=exposed_name,
                            description=f"[{client.client_name}] {tool.description}",
                            parameters_json_schema=tool.inputSchema,
                        )
                    )
            except Exception as e:
                print(f"Warning: Failed to get tools from {client.client_name}: {str(e)}")
                continue

        if not declarations:
            raise RuntimeError("No tools available from any MCP client")

        return [types.Tool(function_declarations=declarations)]

    def generate(self, contents: list[types.Content], tools: list[types.Tool]):
        """Call Gemini, retrying when the network drops the connection."""
        config = types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            tools=tools,
            max_output_tokens=2000,
        )
        for attempt in range(1, MAX_RETRIES + 1):
            try:
                return self.gemini.models.generate_content(
                    model=GEMINI_MODEL, contents=contents, config=config
                )
            except (httpx.TransportError, errors.ServerError) as e:
                if attempt == MAX_RETRIES:
                    raise
                print(f"[Connection problem ({e.__class__.__name__}), retry {attempt}...]")
                time.sleep(2 * attempt)

    async def process_query(self, query: str) -> str:
        """Process a query using Gemini and available tools"""
        contents = [types.Content(role="user", parts=[types.Part(text=query)])]
        tools = await self.get_available_tools()
        final_text = []

        while True:
            response = self.generate(contents, tools)
            content = response.candidates[0].content
            if content is None or not content.parts:
                final_text.append("[The model returned an empty answer]")
                break
            contents.append(content)

            text = "".join(p.text for p in content.parts if p.text)
            if text:
                final_text.append(text)

            function_calls = [p.function_call for p in content.parts if p.function_call]
            if not function_calls:
                break

            tool_results = []
            for call in function_calls:
                tool_name = call.name
                tool_args = dict(call.args or {})

                if tool_name not in self.tool_clients:
                    raise RuntimeError(f"Unknown tool requested by model: {tool_name}")

                client, original_tool_name = self.tool_clients[tool_name]
                if client.session is None:
                    raise RuntimeError(f"MCP client {client.client_name} is not connected")

                print(f"[Calling tool {tool_name} with args {tool_args}]")
                result = await client.session.call_tool(original_tool_name, tool_args)
                text = "\n".join(c.text for c in result.content if c.type == "text")
                tool_results.append(
                    types.Part.from_function_response(name=tool_name, response={"result": text})
                )

            contents.append(types.Content(role="user", parts=tool_results))

        return "\n".join(final_text)

    async def chat_loop(self):
        """Run an interactive chat loop"""
        print("\nMCP Client Started!")
        print("Type your queries or 'quit' to exit.")

        while True:
            try:
                query = input("\nQuery: ").strip()

                if query.lower() == 'quit':
                    break

                response = await self.process_query(query)
                print("\n" + response)

            except Exception as e:
                print(f"\nchat_loop Error: {str(e)}")

    async def cleanup(self):
        """Clean up resources"""
        for client in reversed(self.mcp_clients):
            await client.cleanup()
        await self.exit_stack.aclose()


async def main():
    host = ChatHost()
    try:
        await host.chat_loop()
    finally:
        await host.cleanup()

if __name__ == "__main__":
    asyncio.run(main())
