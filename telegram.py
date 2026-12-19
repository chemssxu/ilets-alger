import json, os, sys, time
from pathlib import Path
import requests

TOKEN = os.environ["TG_TOKEN"]
CHAT_ID = os.environ["TG_CHAT_ID"]

API = ("https://ieltsregistration.britishcouncil.org/modernisation/api/"
       "districts/exams/PF~IELTS/exam-dates?lang=en-GB")
LINK = "https://ieltsregistration.britishcouncil.org/ors/find-test"
STATE = Path("seen.json")
FORMATS = {2: "Computer", 1: "Paper"}

HEADERS = {
    "Content-Type": "application/json",
    "Accept": "application/json",
    "Origin": "https://ieltsregistration.britishcouncil.org",
    "Referer": LINK,
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
}

def notify(text):
    requests.post(
        f"https://api.telegram.org/bot{TOKEN}/sendMessage",
        data={"chat_id": CHAT_ID, "text": text[:3500], "disable_web_page_preview": True},
        timeout=20,
    )

def fetch(fmt):
    payload = {"daysToNearestCdExam": 0, "daysToNearestPbExam": 0,
               "ieltsModule": 1, "examFormat": fmt, "districtIds": [3298]}
    r = requests.post(API, json=payload, headers=HEADERS, timeout=30)
    r.raise_for_status()
    return r.json()

def describe(item):
    lines = [f"{k}: {v}" for k, v in item.items() if not isinstance(v, (dict, list))]
    return "\n".join(lines)

def check():
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    seen = set(state.get("seen", []))
    was_failing = state.get("failing", False)

    current, errors = {}, []
    for fmt, name in FORMATS.items():
        try:
            items = fetch(fmt)
        except Exception as e:
            errors.append(f"{name}: {e}")
            continue
        for it in items:
            current[f"{fmt}|{json.dumps(it, sort_keys=True)}"] = (name, it)

    for key, (name, it) in current.items():
        if key not in seen:
            notify(f"🚨 IELTS slot available in Algiers ({name})\n\n{describe(it)}\n\n👉 {LINK}")

    if errors and not was_failing:
        notify("⚠️ IELTS bot can't read the site:\n" + "\n".join(errors))

    new_seen = (seen | set(current)) if errors else set(current)
    STATE.write_text(json.dumps({"seen": sorted(new_seen), "failing": bool(errors)}))
    print("ok" if not errors else f"errors: {errors}", "| open slots:", len(current))

if __name__ == "__main__":
    arg = sys.argv[1] if len(sys.argv) > 1 else ""
    if arg == "test":
        notify("✅ test message from my IELTS bot")
    elif arg == "loop":
        while True:
            check()
            time.sleep(300)
    else:
        check()
