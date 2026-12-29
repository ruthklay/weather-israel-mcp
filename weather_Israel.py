import os
import re
from typing import Any

from mcp.server.fastmcp import FastMCP
from playwright.async_api import TimeoutError as PlaywrightTimeout
from playwright.async_api import async_playwright


mcp = FastMCP("weather-Israel")

FORECAST_URL = "https://www.weather2day.co.il/forecast"

# Selectors on weather2day.co.il
SEARCH_INPUT = "#city_search_forecast"
AUTOCOMPLETE_ITEMS = "#city_search_forecastautocomplete-list > div"

# Visible browser by default, so you can watch it work. Set HEADLESS=1 to hide it.
HEADLESS = os.getenv("HEADLESS", "0") == "1"

# The browser lives for the whole life of the MCP server process,
# so consecutive tool calls work on the same page.
_state: dict[str, Any] = {"playwright": None, "browser": None, "page": None}


async def _launch_browser():
    """Launch Playwright's Chromium; fall back to installed Chrome / Edge."""
    pw = _state["playwright"] = _state["playwright"] or await async_playwright().start()
    errors = []
    for channel in (None, "chrome", "msedge"):
        try:
            return await pw.chromium.launch(channel=channel, headless=HEADLESS)
        except Exception as e:  # browser not installed / blocked
            errors.append(f"{channel or 'chromium'}: {e.__class__.__name__}")
    raise RuntimeError("No browser could be launched (" + "; ".join(errors) + ")")


async def _get_page():
    """Return the open page, creating the browser if needed."""
    browser = _state["browser"]
    if browser is None or not browser.is_connected():
        browser = _state["browser"] = await _launch_browser()
        _state["page"] = None

    page = _state["page"]
    if page is None or page.is_closed():
        # ignore_https_errors: Netfree replaces SSL certificates
        context = await browser.new_context(ignore_https_errors=True, locale="he-IL")
        page = _state["page"] = await context.new_page()
    return page


def _require_page():
    page = _state["page"]
    if page is None or page.is_closed():
        raise RuntimeError(
            "The forecast site is not open. Call open_weather_forecast_israel first."
        )
    return page


@mcp.tool()
async def open_weather_forecast_israel() -> str:
    """Step 1 of getting an Israeli weather forecast.
    Opens a browser and navigates to the weather2day.co.il forecast page.
    Use for any weather question about a city or place in Israel.
    Next step: enter_weather_forecast_city_israel.
    """
    try:
        page = await _get_page()
        await page.goto(FORECAST_URL, wait_until="domcontentloaded", timeout=60000)
        await page.locator(SEARCH_INPUT).wait_for(state="visible", timeout=15000)
        return f"Opened {page.url}. Now call enter_weather_forecast_city_israel with the city name."
    except Exception as e:
        return f"Failed to open the forecast site: {e}"


@mcp.tool()
async def enter_weather_forecast_city_israel(city: str) -> str:
    """Step 2: types a city name into the search box of the forecast site
    and returns the suggestions that appear in the dropdown list.

    Args:
        city: City name in Hebrew (e.g. ירושלים, תל אביב, באר שבע, חיפה).
              Translate English names to Hebrew before calling.
    Next step: select_weather_forecast_city_israel.
    """
    try:
        page = _require_page()
        search = page.locator(SEARCH_INPUT)
        await search.click()
        await search.fill("")
        # Type key by key so the site's autocomplete script reacts like for a human.
        await search.press_sequentially(city, delay=80)

        items = page.locator(AUTOCOMPLETE_ITEMS)
        await items.first.wait_for(state="visible", timeout=10000)
        suggestions = [s.strip() for s in await items.all_inner_texts()]
        return (
            f"Typed '{city}'. Suggestions: {', '.join(suggestions)}. "
            "Now call select_weather_forecast_city_israel."
        )
    except PlaywrightTimeout:
        return f"No suggestions appeared for '{city}'. Try another spelling, in Hebrew."
    except Exception as e:
        return f"Failed to enter the city: {e}"


@mcp.tool()
async def select_weather_forecast_city_israel() -> str:
    """Step 3: selects the first city in the dropdown list and opens its forecast page.
    Next step: get_weather_forecast_content_israel, to read the forecast.
    """
    try:
        page = _require_page()
        first = page.locator(AUTOCOMPLETE_ITEMS).first
        name = (await first.inner_text()).strip()
        async with page.expect_navigation(wait_until="domcontentloaded", timeout=30000):
            await first.click()
        return (
            f"Selected '{name}'. Forecast page open: {page.url}. "
            "Call get_weather_forecast_content_israel to read it."
        )
    except PlaywrightTimeout:
        return "The forecast page did not open. Call enter_weather_forecast_city_israel again."
    except Exception as e:
        return f"Failed to select the city: {e}"


# ---------- Stage B: extract the page content for the LLM (RAG) ----------

# Lines of the page that carry no weather information.
_NOISE = re.compile(
    r"עוגיות|^אישור$|^לא, תודה$|שדרג|טלגרם|^Chart$|chart|data series|axis|axes",
    re.IGNORECASE,
)


def _clean_text(text: str) -> str:
    lines = []
    for line in text.splitlines():
        line = re.sub(r"\s+", " ", line).strip()
        if line and not _NOISE.search(line):
            lines.append(line)
    return "\n".join(lines)


SOURCE_NAMES = {"ecmwf": "European model (ECMWF)", "ims": "Israel Meteorological Service"}
HOURLY_DAYS = 3  # hourly data for every day is too long for the LLM's context

# Runs in the browser: reads each forecast source (daily chart data + hourly table).
_EXTRACT_JS = """() => [...document.querySelectorAll('.forecast-source')].map(src => {
    const chart = (window.Highcharts ? Highcharts.charts : [])
        .find(c => c && src.contains(c.renderTo));
    const daily = chart ? {
        days: chart.xAxis[0].categories || [],
        series: chart.series.map(s => ({name: s.name, data: s.data.map(p => p.y)}))
    } : null;
    const hourly = [...src.querySelectorAll('.hourly_forecast_container details')].map(d => ({
        day: d.querySelector('summary').textContent.trim(),
        rows: [...d.querySelectorAll('tr.hourly_data')].map(tr => {
            const sky = tr.querySelector('img') ? tr.querySelector('img').alt : '';
            const cells = [...tr.children].map(c => c.textContent.replace(/\\s+/g, ' ').trim())
                .filter(Boolean);
            return [cells[0], sky, ...cells.slice(1)].filter(Boolean).join(' | ');
        })
    }));
    return {id: src.id, daily, hourly};
})"""


def _format_sources(sources: list[dict]) -> str:
    blocks = []
    for src in sources:
        name = SOURCE_NAMES.get(src["id"], src["id"])
        daily = src["daily"]
        if daily and daily["days"]:
            header = "day | " + " | ".join(s["name"] for s in daily["series"])
            rows = [
                day + " | " + " | ".join(str(s["data"][j]) for s in daily["series"])
                for j, day in reversed(list(enumerate(daily["days"])))  # site lists last day first
            ]
            blocks.append(f"### Daily forecast - {name}\n{header}\n" + "\n".join(rows))

        hourly = [d for d in src["hourly"] if d["rows"]][:HOURLY_DAYS]
        if hourly:
            parts = [
                f"### Hourly forecast - {name}",
                "hour | sky | temperature | rain | humidity | wind | wind gusts",
            ]
            for d in hourly:
                parts.append(d["day"])
                parts.extend(d["rows"])
            blocks.append("\n".join(parts))
    return "\n\n".join(blocks)


@mcp.tool()
async def get_weather_forecast_content_israel() -> str:
    """Step 4: reads the open city forecast page and returns its cleaned content:
    current conditions (temperature, wind, humidity, sunrise/sunset),
    a daily forecast table (max/min temperature, rain in mm) for the coming days,
    and today's hourly forecast. Use it to answer the user's weather question.
    """
    try:
        page = _require_page()
        await page.wait_for_load_state("domcontentloaded")
        main = page.locator("main")
        raw = await main.inner_text() if await main.count() else await page.inner_text("body")

        # The page text is useful only up to the chart: title + current conditions.
        # Everything after it (forecast tables) is read below as structured data.
        current = _clean_text(raw.split("\nChart\n")[0])
        forecasts = _format_sources(await page.evaluate(_EXTRACT_JS))

        return f"Source: {page.url}\n\n## Current conditions\n{current}\n\n{forecasts}".strip()
    except Exception as e:
        return f"Failed to read the forecast page: {e}"


def main():
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
