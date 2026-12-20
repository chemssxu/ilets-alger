import json, os, sys, time
from datetime import datetime, timezone, timedelta
from pathlib import Path
import requests
from curl_cffi import requests as cr

TOKEN = os.environ["TG_TOKEN"]
CHAT_ID = os.environ["TG_CHAT_ID"]

API = ("https://ieltsregistration.britishcouncil.org/modernisation/api/"
       "districts/exams/PF~IELTS/exam-dates?lang=en-GB")
LINK = "https://ieltsregistration.britishcouncil.org/ors/find-test"
STATE = Path("seen.json")
FORMATS = {2: "Computer", 1: "Paper"}
ALG = timezone(timedelta(hours=1))   # Algeria is UTC+1 all year

HEADERS = {
    "Content-Type": "application/json",
    "Accept": "application/json",
    "Origin": "https://ieltsregistration.britishcouncil.org",
    "Referer": LINK,
}

HELP = ("Commands:\n"
        "/status - is the bot working and when was the last check\n"
        "/help - this message\n\n"
        "Replies can take up to about 5 minutes.")

# ---------- helpers ----------
def utcnow():
    return datetime.now(timezone.utc)

def fmt_time(iso):
    if not iso:
        return "never"
    return datetime.fromisoformat(iso).astimezone(ALG).strftime("%a %d %b, %H:%M")

def ago(iso):
    if not iso:
        return ""
    mins = int((utcnow() - datetime.fromisoformat(iso)).total_seconds() // 60)
    if mins < 1:
        return "just now"
    if mins < 60:
        return f"{mins} min ago"
    return f"{mins // 60} h {mins % 60} min ago"

def notify(text):
    requests.post(
        f"https://api.telegram.org/bot{TOKEN}/sendMessage",
        data={"chat_id": CHAT_ID, "text": text[:3500], "disable_web_page_preview": True},
        timeout=20,
    )

def load_state():
    try:
        s = json.loads(STATE.read_text())
        return s if isinstance(s, dict) else {}
    except Exception:
        return {}

# ---------- British Council check ----------
def fetch(fmt):
    payload = {"daysToNearestCdExam": 0, "daysToNearestPbExam": 0,
               "ieltsModule": 1, "examFormat": fmt, "districtIds": [3298]}
    r = cr.post(API, json=payload, headers=HEADERS, impersonate="chrome", timeout=30)
    r.raise_for_status()
    return r.json()

def describe(item):
    if isinstance(item, dict):
        return json.dumps(item, ensure_ascii=False, indent=1)[:1500]
    return str(item)[:1500]

def check(state):
    seen = set(state.get("seen", []))
    was_failing = state.get("failing", False)

    current, errors = {}, []
    for fmt, name in FORMATS.items():
        try:
            items = fetch(fmt)
        except Exception as e:
            errors.append(f"{name}: {e}")
            continue
        if not isinstance(items, list):
            items = [items] if items else []
        for it in items:
            current[f"{fmt}|{json.dumps(it, sort_keys=True)}"] = (name, it)

    for key, (name, it) in current.items():
        if key not in seen:
            notify(f"🚨 IELTS slot available in Algiers ({name})\n\n{describe(it)}\n\n👉 {LINK}")

    if errors
