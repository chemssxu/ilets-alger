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
# format id -> (English, French, Arabic)
FORMATS = {2: ("Computer", "Ordinateur", "الحاسوب"),
           1: ("Paper", "Papier", "الورقي")}
ALG = timezone(timedelta(hours=1))   # Algeria is UTC+1 all year
PAGE_SIZE = 15

WD_EN = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
WD_FR = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
WD_AR = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]

HEADERS = {
    "Content-Type": "application/json",
    "Accept": "application/json",
    "Origin": "https://ieltsregistration.britishcouncil.org",
    "Referer": LINK,
}

BUTTON = {"inline_keyboard": [[{"text": "🔗 Book now · Réserver · احجز الآن", "url": LINK}]]}

GONE = ("❌ No longer available\n"
        "❌ Plus disponible\n"
        "❌ لم يعد متاحاً")

WELCOME = ("👋 Welcome! This bot watches IELTS Academic test dates in Algiers (British Council Algeria).\n"
           "👋 Bienvenue ! Ce bot surveille les dates du test IELTS Academic à Alger (British Council Algérie).\n"
           "👋 مرحباً! هذا البوت يراقب مواعيد اختبار IELTS Academic في الجزائر العاصمة (المجلس الثقافي البريطاني).\n\n"
           f"📢 {CHANNEL_LINK}\n\n"
           "/status - bot status · état du bot · حالة البوت\n\n"
           "Unofficial bot, not affiliated with the British Council. Replies can take a few minutes.\n"
           "Bot non officiel, sans lien avec le British Council. Les réponses peuvent prendre quelques minutes.\n"
           "بوت غير رسمي وغير تابع للمجلس الثقافي البريطاني. قد تستغرق الردود بضع دقائق.")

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

def send(text, chat=None, button=False):
    """Send a message. Returns the message id, or None if it failed."""
    data = {"chat_id": chat or CHAT_ID, "text": text[:3500], "disable_web_page_preview": True}
    if button:
        data["reply_markup"] = json.dumps(BUTTON)
    try:
        r = requests.post(f"https://api.telegram.org/bot{TOKEN}/sendMessage",
                          data=data, timeout=20).json()
        if r.get("ok"):
            return r["result"]["message_id"]
        print("send failed:", r)
    except Exception as e:
        print("send failed:", e)
    return None

def notify(text, chat=None):
    return send(text, chat)

def broadcast(text):
    """Send an alert (with Book now button) to you and the channel."""
    msgs = []
    for chat in (CHAT_ID, CHANNEL_ID):
        if chat:
            mid = send(text, chat, button=True)
            if mid:
                msgs.append([str(chat), mid])
    return msgs

def mark_gone(alert):
    """Edit old alert messages to say the slot is gone and remove the button."""
    text = GONE + "\n\n" + alert.get("details", "")
    for chat, mid in alert.get("msgs", []):
        try:
            requests.post(
                f"https://api.telegram.org/bot{TOKEN}/editMessageText",
                json={"chat_id": chat, "message_id": mid, "text": text[:3500],
                      "disable_web_page_preview": True,
                      "reply_markup": {"inline_keyboard": []}},
                timeout=20,
            )
        except Exception as e:
            print("edit failed:", e)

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
        dt = datetime.strptime(str(it["examDate"])[:10], "%Y-%m-%d")
        wd = dt.weekday()
        d = f"{dt:%d/%m/%Y} — {WD_EN[wd]} / {WD_FR[wd]} / {WD_AR[wd]}"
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
        lines.append("⚠️ Last seats! / Dernières places ! / مقاعد أخيرة!")
    if it.get("venueMapsUrl"):
        lines.append(f"🗺 {it['venueMapsUrl']}")
    return "\n".join(lines)

def alert_text(fmt_name, details):
    return (f"🚨 NEW IELTS Academic slot – Algiers ({fmt_name[0]})\n"
            f"🚨 NOUVELLE place IELTS Academic – Alger ({fmt_name[1]})\n"
            f"🚨 موعد جديد IELTS Academic – الجزائر ({fmt_name[2]})\n\n"
            f"{details}")

def check(state):
    seen = set(state.get("seen", []))
    alerts = state.get("alerts", {})
    was_failing = state.get("failing", False)

    current, errors = {}, []
    for fmt, name in FORMATS.items():
        try:
            items = fetch(fmt)
        except Exception as e:
            errors.append(f"{name[0]}: {e}")
            continue
        for it in items:
            ident = it.get("plannedExamId") or json.dumps(it, sort_keys=True)
            current[f"{fmt}|{ident}"] = (name, it)

    # new slots -> alert
    for key, (name, it) in current.items():
        if key not in seen:
            details = describe(it)
            msgs = broadcast(alert_text(name, details))
            alerts[key] = {"details": details, "msgs": msgs}

    # slots that disappeared -> edit the old alert (only if the check was complete)
    if not errors:
        for key in list(alerts):
            if key not in current:
                mark_gone(alerts.pop(key))

    if errors and not was_failing:
        notify("⚠️ IELTS bot can't read the site:\n" + "\n".join(errors))

    state["seen"] = sorted((seen | set(current)) if errors else set(current))
    state["alerts"] = alerts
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
                "⚠️ Le bot fonctionne mais ne peut pas lire le site du British Council\n"
                "⚠️ البوت يعمل لكنه لا يستطيع قراءة موقع المجلس الثقافي البريطاني\n\n"
                f"🕒 Last successful check: {fmt_time(state.get('last_ok'))} ({ago(state.get('last_ok'))})\n"
                f"❌ {state.get('last_error', '')}")
    return ("✅ Bot is working\n"
            "✅ Le bot fonctionne\n"
            "✅ البوت يعمل\n\n"
            f"🕒 Last check / Dernière vérification / آخر فحص: {fmt_time(state.get('last_run'))} ({ago(state.get('last_run'))})\n"
            f"🎯 Open slots / Places ouvertes / مواعيد متاحة: {state.get('slots', 0)}")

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
    elif arg == "demo":
        # sends a sample alert to YOUR chat only, then marks it as gone after 8 seconds
        sample = {"examDate": "2027-01-16T00:00:00", "startTime": "17:00:00", "endTime": "19:45:00",
                  "venueName": "Jardy Hotel CB", "venueStreetAddress1": "Route Nationale n°05 Bab Ezzouar, Algiers",
                  "fee": 40000.0, "currencyCode": "DZD", "lastSeats": True}
        details = describe(sample)
        mid = send(alert_text(FORMATS[2], details), CHAT_ID, button=True)
        print("sample alert sent, message id:", mid)
        time.sleep(8)
        if mid:
            mark_gone({"details": details, "msgs": [[str(CHAT_ID), mid]]})
            print("marked as gone")
    elif arg == "setup":
        requests.post(f"https://api.telegram.org/bot{TOKEN}/setMyCommands", json={"commands": [
            {"command": "status", "description": "Bot status / État / حالة البوت"},
            {"command": "start", "description": "About this bot / À propos / حول البوت"}]}, timeout=20)
        print("commands set")
    elif arg == "loop":
        while True:
            run_once()
            time.sleep(300)
    else:
        run_once()
