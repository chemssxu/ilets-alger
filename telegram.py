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
BOOK_URL = LINK   # later: replace with a direct per-session link if we find one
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

BUTTON = {"inline_keyboard": [[{"text": "🔗 Book now · Réserver · احجز الآن", "url": BOOK_URL}]]}

GONE = ("❌ No longer available\n"
        "❌ Plus disponible\n"
        "❌ لم يعد متاحاً")

# ---------- helpers ----------
def utcnow():
    return datetime.now(timezone.utc).replace(microsecond=0)

def fmt_time(iso):
    if not iso:
        return "never"
    return datetime.fromisoformat(iso).astimezone(ALG).strftime("%d %b, %H:%M")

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

def edit_message(chat, mid, text, markup=None):
    body = {"chat_id": chat, "message_id": mid, "text": text[:3500],
            "disable_web_page_preview": True}
    if markup is not None:
        body["reply_markup"] = markup
    try:
        return requests.post(f"https://api.telegram.org/bot{TOKEN}/editMessageText",
                             json=body, timeout=20).json()
    except Exception as e:
        print("edit failed:", e)
        return {}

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
        edit_message(chat, mid, text, {"inline_keyboard": []})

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

def alert_text(fmt, details):
    n = FORMATS[fmt]
    return (f"🚨 NEW IELTS Academic slot – Algiers ({n[0]})\n"
            f"🚨 NOUVELLE place IELTS Academic – Alger ({n[1]})\n"
            f"🚨 موعد جديد IELTS Academic – الجزائر ({n[2]})\n\n"
            f"{details}")

def compact(fmt, it):
    """Small version of a session, saved in seen.json for the /slots command."""
    return {"date": str(it.get("examDate", ""))[:10],
            "start": str(it.get("startTime", ""))[:5],
            "end": str(it.get("endTime", ""))[:5],
            "venue": it.get("venueName", "?"),
            "fee": it.get("fee"),
            "cur": it.get("currencyCode", "DZD"),
            "last": bool(it.get("lastSeats")),
            "fmt": fmt}

def check(state):
    seen = set(state.get("seen", []))
    alerts = state.get("alerts", {})
    was_failing = state.get("failing", False)

    current, errors = {}, []
    for fmt in FORMATS:
        try:
            items = fetch(fmt)
        except Exception as e:
            errors.append(f"{FORMATS[fmt][0]}: {e}")
            continue
        for it in items:
            ident = it.get("plannedExamId") or json.dumps(it, sort_keys=True)
            current[f"{fmt}|{ident}"] = (fmt, it)

    # new slots -> alert
    for key, (fmt, it) in current.items():
        if key not in seen:
            details = describe(it)
            msgs = broadcast(alert_text(fmt, details))
            alerts[key] = {"details": details, "msgs": msgs}

    # slots that disappeared -> edit the old alert (only when the check was complete)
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
    if errors:
        state["last_error"] = "; ".join(errors)[:300]
    else:
        state["last_ok"] = state["last_run"]
        state["last_error"] = ""
        state["slots"] = len(current)
        state["open"] = sorted((compact(f, i) for f, i in current.values()),
                               key=lambda o: (o["date"], o["start"]))
    print("ok" if not errors else f"errors: {errors}", "| open slots:", len(current))

# ---------- self-updating status message in the channel ----------
def channel_status_text(state):
    when = fmt_time(state.get("last_run"))
    if state.get("failing"):
        return ("⚠️ Temporarily unable to read the British Council site\n"
                "⚠️ Lecture du site du British Council momentanément impossible\n"
                "⚠️ تعذّرت قراءة موقع المجلس الثقافي البريطاني مؤقتاً\n\n"
                f"🕒 {when}")
    return ("🟢 Bot is working · Le bot fonctionne · البوت يعمل\n"
            f"🕒 Last check · Dernière vérification · آخر فحص: {when} (Algiers)\n"
            f"🎯 Open slots · Places ouvertes · مواعيد متاحة: {state.get('slots', 0)}")

def update_channel_status(state):
    if not CHANNEL_ID:
        return
    text = channel_status_text(state)
    mid = state.get("status_msg")
    if mid:
        r = edit_message(CHANNEL_ID, mid, text)
        desc = str(r.get("description", "")).lower()
        if r.get("ok") or "not modified" in desc:
            return
        if not (r and ("not found" in desc or "can't be edited" in desc or "invalid" in desc)):
            return          # temporary problem: try again next run
    new = send(text, CHANNEL_ID)
    if new:
        state["status_msg"] = new

# ---------- run ----------
def run_once():
    state = load_state()
    check(state)
    update_channel_status(state)
    STATE.write_text(json.dumps(state))

if __name__ == "__main__":
    arg = sys.argv[1] if len(sys.argv) > 1 else ""
    if arg == "test":
        notify("✅ test message from my IELTS bot")
    elif arg == "demo":
        # sends a sample alert to YOUR private chat only, then marks it as gone after 8 seconds
        sample = {"examDate": "2027-01-16T00:00:00", "startTime": "17:00:00", "endTime": "19:45:00",
                  "venueName": "Jardy Hotel CB",
                  "venueStreetAddress1": "Route Nationale n°05 Bab Ezzouar, Algiers",
                  "fee": 40000.0, "currencyCode": "DZD", "lastSeats": True}
        details = describe(sample)
        mid = send(alert_text(2, details), CHAT_ID, button=True)
        print("sample alert sent, message id:", mid)
        time.sleep(8)
        if mid:
            mark_gone({"details": details, "msgs": [[str(CHAT_ID), mid]]})
            print("marked as gone")
    elif arg == "setup":
        requests.post(f"https://api.telegram.org/bot{TOKEN}/setMyCommands", json={"commands": [
            {"command": "status", "description": "Bot status / État / حالة البوت"},
            {"command": "slots", "description": "Open slots / Places / المواعيد المتاحة"},
            {"command": "start", "description": "About this bot / À propos / حول البوت"}]}, timeout=20)
        print("commands set")
    elif arg == "loop":
        while True:
            run_once()
            time.sleep(300)
    else:
        run_once()
