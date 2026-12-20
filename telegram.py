import json, os, sys, time
from datetime import datetime, timezone, timedelta
from pathlib import Path
import requests
from curl_cffi import requests as cr

TOKEN = os.environ["TG_TOKEN"]
CHAT_ID = os.environ["TG_CHAT_ID"]
CHANNEL_ID = os.environ.get("TG_CHANNEL_ID", "")

API = ("https://ieltsregistration.britishcouncil.org/modernisation/api/"
       "district-exams/PF~IELTS?lang=en-GB")
LINK = "https://ieltsregistration.britishcouncil.org/ors/find-test"
CHANNEL_LINK = "https://t.me/YOUR_CHANNEL_USERNAME"
STATE = Path("seen.json")
FORMATS = {2: "Computer", 1: "Paper"}
ALG = timezone(timedelta(hours=1))   # Algeria is UTC+1 all year
PAGE_SIZE = 15

HEADERS = {
    "Content-Type": "application/json",
    "Accept": "application/json",
    "Origin": "https://ieltsregistration.britishcouncil.org",
    "Referer": LINK,
}

WELCOME = ("👋 Welcome! This bot watches IELTS Academic test dates in Algiers "
           "(British Council Algeria).\n\n"
           f"📢 Join the channel to get the alerts: {CHANNEL_LINK}\n\n"
           "Commands:\n"
           "/status - is the bot working and when was the last check\n\n"
           "Unofficial bot, not affiliated with the British Council. "
           "Replies can take a few minutes.")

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

def notify(text, chat=None):
    requests.post(
        f"https://api.telegram.org/bot{TOKEN}/sendMessage",
        data={"chat_id": chat or CHAT_ID, "text": text[:3500], "disable_web_page_preview": True},
        timeout=20,
    )

def broadcast(text):
    notify(text)                       # to you
    if CHANNEL_ID:
        notify(text, CHANNEL_ID)       # to the public channel

def load_state():
    try:
        s = json.loads(STATE.read_text())
        return s if isinstance(s, dict) else {}
    except Exception:
        return {}

# ---------- British Council check ----------
def fetch(fmt):
    results, page = [], 1
    while page <= 5:
        payload = {
            "daysToNearestCdExam": 0,
            "daysToNearestPbExam": 0,
            "districtIds": [3298],
            "examFormat": fmt,
            "ieltsModule": 1,
            "pagination": {"page": page, "pageSize": PAGE_SIZE},
            "sorting": [{"sortField": "examDate", "sortDir": 1},
                        {"sortField": "startTime", "sortDir": 1}],
        }
        r = cr.post(API, json=payload, headers=HEADERS, impersonate="chrome", timeout=30)
        r.raise_for_status()
        data = r.json()
        batch = data.get("results", []) if isinstance(data, dict) else []
        results += batch
        if len(batch) < PAGE_SIZE:
            break
        page += 1
    return results

def describe(it):
    try:
        d = datetime.strptime(str(it["examDate"])[:10], "%Y-%m-%d").strftime("%a %d %b %Y")
    except Exception:
        d = str(it.get("examDate", "?"))
    lines = [
        f"📅 {d}",
        f"🕒 {str(it.get('startTime', ''))[:5]} - {str(it.get('endTime', ''))[:5]}",
        f"📍 {it.get('venueName', '?')}",
    ]
    addr = " ".join(str(it.get("venueStreetAddress1") or "").split())
    if addr:
        lines.append(f"🏠 {addr}")
    try:
        lines.append(f"💰 {int(float(it['fee'])):,} {it.get('currencyCode', 'DZD')}")
    except Exception:
        pass
    if it.get("lastSeats"):
        lines.append("⚠️ Last seats!")
    if it.get("venueMapsUrl"):
        lines.append(f"🗺 {it['venueMapsUrl']}")
    return "\n".join(lines)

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
        for it in items:
            ident = it.get("plannedExamId") or json.dumps(it, sort_keys=True)
            current[f"{fmt}|{ident}"] = (name, it)

    for key, (name, it) in current.items():
        if key not in seen:
            broadcast(f"🚨 IELTS Academic slot in Algiers ({name})\n\n{describe(it)}\n\n👉 {LINK}")

    if errors and not was_failing:
        notify("⚠️ IELTS bot can't read the site:\n" + "\n".join(errors))

    state["seen"] = sorted((seen | set(current)) if errors else set(current))
    state["failing"] = bool(errors)
    state["last_run"] = utcnow().isoformat()
    state["slots"] = len(current)
    if errors:
        state["last_error"] = "; ".join(errors)[:300]
    else:
        state["last_ok"] = state["last_run"]
        state["last_error"] = ""
    print("ok" if not errors else f"errors: {errors}", "| open slots:", len(current))

# ---------- Telegram commands ----------
def status_text(state):
    if state.get("failing"):
        return ("⚠️ Bot is running but can't read the British Council site\n"
                f"🕒 Last successful check: {fmt_time(state.get('last_ok'))} ({ago(state.get('last_ok'))})\n"
                f"❌ Error: {state.get('last_error', '')}")
    return ("✅ Bot is working\n"
            f"🕒 Last check: {fmt_time(state.get('last_run'))} ({ago(state.get('last_run'))})\n"
            f"🎯 Open slots in Algiers: {state.get('slots', 0)}\n"
            "🔁 Checks run every few minutes")

def handle_commands(state):
    first_time = "offset" not in state
    try:
        r = requests.get(
            f"https://api.telegram.org/bot{TOKEN}/getUpdates",
            params={"offset": state.get("offset", 0), "timeout": 0}, timeout=20,
        ).json()
    except Exception as e:
        print("getUpdates failed:", e)
        return
    for u in r.get("result", []):
        state["offset"] = u["update_id"] + 1
        if first_time:
            continue
        msg = u.get("message") or {}
        chat = msg.get("chat", {})
        if chat.get("type") != "private":
            continue
        parts = (msg.get("text") or "").strip().lower().split()
        if not parts:
            continue
        cmd = parts[0].split("@")[0]
        if cmd in ("/status", "/ping", "/last"):
            notify(status_text(state), chat["id"])
        elif cmd in ("/start", "/help"):
            notify(WELCOME, chat["id"])
    state.setdefault("offset", 0)

# ---------- run ----------
def run_once():
    state = load_state()
    check(state)
    handle_commands(state)
    STATE.write_text(json.dumps(state))

if __name__ == "__main__":
    arg = sys.argv[1] if len(sys.argv) > 1 else ""
    if arg == "test":
        notify("✅ test message from my IELTS bot")
    elif arg == "setup":
        requests.post(f"https://api.telegram.org/bot{TOKEN}/setMyCommands", json={"commands": [
            {"command": "status", "description": "Is the bot working? Last check time"},
            {"command": "start", "description": "About this bot"}]}, timeout=20)
        print("commands set")
    elif arg == "loop":
        while True:
            run_once()
            time.sleep(300)
    else:
        run_once()
