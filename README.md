# 🦚 Weather Israel MCP

שרת MCP שעונה על שאלות מזג אוויר בישראל, בלי API: הוא פותח דפדפן בעזרת Playwright, נכנס לאתר [weather2day.co.il](https://www.weather2day.co.il/forecast), מחפש את העיר, בוחר אותה ומעביר ל-LLM את תוכן דף התחזית, כדי שיענה בעצמו בצ'אט.

## 🎯 מטרת הפרויקט

- לממש MCP Server עצמאי שחושף Tools ל-LLM.
- להשתמש ב-Playwright כדי לתת ל-LLM שליטה בדפדפן.
- לחלץ ולנקות את תוכן הדף ולהעביר אותו ל-LLM כהקשר (RAG).

## 🧩 מבנה הפרויקט

```
├── host.py            # צ'אט בטרמינל: מחבר את Gemini לכל שרתי ה-MCP
├── client.py          # MCP Client גנרי (אחד לכל שרת)
├── weather_USA.py     # MCP Server לארה"ב, מבוסס API
└── weather_Israel.py  # MCP Server לישראל, מבוסס Playwright
```

## 🛠️ ה-Tools של weather_Israel

| Tool | מה הוא עושה |
|---|---|
| `open_weather_forecast_israel` | פותח דפדפן ונכנס לדף התחזית באתר |
| `enter_weather_forecast_city_israel(city)` | מקליד את שם העיר בשדה החיפוש ומחזיר את ההצעות מהרשימה הנפתחת |
| `select_weather_forecast_city_israel` | בוחר את הפריט הראשון ברשימה ופותח את דף התחזית של העיר |
| `get_weather_forecast_content_israel` | מחלץ ומנקה את תוכן הדף: מזג האוויר עכשיו, תחזית יומית (המודל האירופאי והשירות המטאורולוגי) ותחזית שעתית ל-3 ימים |

ה-LLM מפעיל את הכלים לפי הסדר ועונה על השאלה מתוך תוכן הדף.

## 🚀 התקנה והרצה

דרישות: [uv](https://docs.astral.sh/uv/) ומפתח API של Google Gemini ([Google AI Studio](https://aistudio.google.com/apikey)).

1. התקנת התלויות:
   ```bash
   uv sync
   ```
2. התקנת דפדפן ל-Playwright:
   ```bash
   uv run python -m playwright install chromium
   ```
   אם ההורדה נחסמת, אין צורך בה: השרת משתמש אוטומטית ב-Chrome או ב-Edge שמותקנים במחשב.
3. יצירת קובץ `.env` (לפי `.env.example`):
   ```
   GOOGLE_API_KEY=your_google_api_key
   ```
4. הרצה:
   ```bash
   uv run host.py
   ```

### הגדרות אופציונליות (ב-`.env`)

| משתנה | ברירת מחדל | משמעות |
|---|---|---|
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` | המודל של Gemini |
| `HEADLESS` | `0` | `1` מריץ את הדפדפן ברקע, בלי חלון |

## 💬 דוגמאות לשאלות

- מה מזג האוויר עכשיו בחיפה?
- ירד גשם מחר בירושלים?
- כמה קר יהיה בלילה בבאר שבע?
- מה התחזית לסוף השבוע באילת?
- Will it rain in Tel Aviv tomorrow?
- What's the forecast for New York? (משתמש בשרת של ארה"ב)

דוגמה לריצה:

```
Query: מה מזג האוויר עכשיו בחיפה?
[Calling tool weather_Israel__open_weather_forecast_israel with args {}]
[Calling tool weather_Israel__enter_weather_forecast_city_israel with args {'city': 'חיפה'}]
[Calling tool weather_Israel__select_weather_forecast_city_israel with args {}]
[Calling tool weather_Israel__get_weather_forecast_content_israel with args {}]

מזג האוויר כעת בחיפה:
* טמפרטורה: כ-13°C
* לחות: 91%
* רוח: כ-19 קמ"ש (משבים עד 31 קמ"ש) מכיוון דרום
* תנאים: מעונן חלקית עם גשם מקומי
```

## 📝 הערות

- **Gemini במקום Claude:** התבנית המקורית השתמשה ב-Claude. כאן `host.py` הותאם ל-Gemini. שרתי ה-MCP לא השתנו, כי MCP עובד עם כל מודל.
- **רשתות מסוננות (Netfree / אתרוג):** החיבור ל-Gemini נקטע לפעמים, ולכן `host.py` מנסה שוב אוטומטית. בנוסף, בדיקת תעודות ה-SSL כבויה, כי הסינון מחליף אותן.
- **בחירת העיר:** לפי הגדרת המשימה נבחר תמיד הפריט הראשון ברשימה, ולפעמים זה מקום בתוך העיר (למשל "חוף הילטון, תל אביב").
