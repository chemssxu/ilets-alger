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
               if isinstance(items, dict):
            items = [items]
        for it in items:
            current[f"{fmt}|{json.dumps(it, sort_keys=True)}"] = (name, it)

    for key, (name, it) in current.items():
        if key not in seen:
            notify(f"🚨 IELTS slot available in Algiers ({name})\n\n{describe(it)}\n\n👉 {LINK}")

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
            "🔁 Checks run about every 5 minutes")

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
            continue                      # skip old messages on the very first run
        msg = u.get("message") or {}
        if str(msg.get("chat", {}).get("id")) != str(CHAT_ID):
            continue                      # ignore anyone else
        parts = (msg.get("text") or "").strip().lower().split()
        if not parts:
            continue
        cmd = parts[0].split("@")[0]
        if cmd in ("/status", "/ping", "/last"):
            notify(status_text(state))
        elif cmd in ("/help", "/start"):
            notify(HELP)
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
    elif arg == "setup":                  # adds the / menu in Telegram (run once)
        requests.post(f"https://api.telegram.org/bot{TOKEN}/setMyCommands", json={"commands": [
            {"command": "status", "description": "Is the bot working? Last check time"},
            {"command": "help", "description": "Show commands"}]}, timeout=20)
        print("commands set")
    elif arg == "loop":
        while True:
            run_once()
            time.sleep(300)
    else:
        run_once()
