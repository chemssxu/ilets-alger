# ielts_bot.py
import asyncio, json, os, requests
from pathlib import Path
from playwright.async_api import async_playwright

TOKEN = os.environ["TG_TOKEN"]
CHAT_ID = os.environ["TG_CHAT_ID"]
BOOKING_URL = "https://ielts.britishcouncil.org/alg"
STATE = Path("seen.json")
INTERVAL = 300  # seconds; don't go much lower, to avoid being blocked

def notify(text):
    requests.post(
        f"https://api.telegram.org/bot{TOKEN}/sendMessage",
        data={"chat_id": CHAT_ID, "text": text, "disable_web_page_preview": True},
        timeout=20,
    )

async def fetch_dates():
    """Return a list of dicts: {id, date, venue, link}"""
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        page = await browser.new_page()
        await page.goto(BOOKING_URL, wait_until="networkidle")

        # --- ADAPT THIS PART to the real page (see step 3) ---
        # e.g. choose Academic, choose Algiers, then read the rows:
        # await page.click("text=Academic")
        # await page.select_option("#location", label="Algiers")
        rows = await page.query_selector_all("ROW_SELECTOR")
        results = []
        for r in rows:
            date = (await (await r.query_selector("DATE_SELECTOR")).inner_text()).strip()
            venue = (await (await r.query_selector("VENUE_SELECTOR")).inner_text()).strip()
            href = await (await r.query_selector("a")).get_attribute("href")
            link = href if href.startswith("http") else BOOKING_URL.rstrip("/") + "/" + href.lstrip("/")
            results.append({"id": f"{date}|{venue}", "date": date, "venue": venue, "link": link})
        # -----------------------------------------------------
        await browser.close()
        return results

async def main():
    seen = set(json.loads(STATE.read_text())) if STATE.exists() else set()
    current = await fetch_dates()
    for d in current:
        if d["id"] not in seen:
            notify(f"🚨 IELTS Academic slot available\n📅 {d['date']}\n📍 {d['venue']}\n👉 {d['link']}")
    STATE.write_text(json.dumps([d["id"] for d in current]))
    notify("✅ test message from my script")

asyncio.run(main())
