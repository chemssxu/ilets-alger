import json, os, sys, time
from datetime import datetime, timezone, timedelta
from pathlib import Path
import requests
from curl_cffi import requests as cr

TOKEN = os.environ["TG_TOKEN"]
CHAT_ID = os.environ["TG_CHAT_ID"]
CHANNEL_ID = os.environ.get("TG_CHANNEL_ID", "")

BASE = "https://ieltsregistration.britishcouncil.org/modernisation/api/"
API = BASE + "district-exams/PF~IELTS?lang=en-GB"                      # sessions (venue, time, fee)
DATES_API = BASE + "districts/exams/PF~IELTS/exam-dates?lang=en-GB"    # the site's date list
LINK = "https://ieltsregistration.britishcouncil.org/ors/find-test"

# Direct booking link per session. Leave EMPTY until we know the real link.
# When we do, it will look like: "https://.../page?exam={plannedExamId}"
BOOK_URL_TEMPLATE = ""

STATE = Path("seen.json")
# format id -> (English, French, Arabic)
FORMATS = {2: ("Computer", "Ordinateur", "الحاسوب"),
           1: ("Paper", "Papier", "الورقي")}
ALG = timezone(timedelta(hours=1))   # Algeria is UTC+1 all year
PAGE_SIZE = 15
STALE_AFTER = 3   # failed checks in a row before a format's old slots are dropped

WD_EN = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
WD_FR = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
WD_AR = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]

HEADERS = {
    "Content-Type": "application/json",
    "Accept": "application/json",
    "Origin": "https://ieltsregistration.britishcouncil.org",
    "Referer": LINK,
}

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

class _Safe(dict):
    def __missing__(self, key):
        return ""

def book_url(it):
    """Direct link for a session, or the general page if no template is set."""
    if not BOOK_URL_TEMPLATE or not it:
        return LINK
    try:
        data = _Safe(it)
        data["date"] = str(it.get("examDate", ""))[:10]
        return BOOK_URL_TEMPLATE.format_map(data)
    except Exception:
        return LINK

def button_for(it=None):
    return {"inline_keyboard": [[{"text": "🔗 Book now · Réserver · احجز الآن",
                                  "url": book_url(it)}]]}

def send(text, chat=None, markup=None):
    """Send a message. Returns the message id, or None if it failed."""
    data = {"chat_id": chat or CHAT_ID, "text": text[:3500], "disable_web_page_preview": True}
    if markup:
        data["reply_markup"] = json.dumps(markup)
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

def broadcast(text, it=None):
    """Send an alert (with Book now button) to you and the channel."""
    markup = button_for(it)
    msgs = []
    for chat in (CHAT_ID, CHANNEL_ID):
        if chat:
            mid = send(text, chat, markup=markup)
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

# ---------- British Council ----------
def date_key(x):
    if isinstance(x, dict):
        x = x.get("examDate") or x.get("date") or ""
    return str(x)[:10]

def fetch_dates(fmt):
    """The site's own date list. Empty list = the site shows 'No test dates found'."""
    payload = {"daysToNearestCdExam": 0, "daysToNearestPbExam": 0,
               "ieltsModule": 1, "examFormat": fmt, "districtIds": [3298]}
    r = cr.post(DATES_API, json=payload, headers=HEADERS, impersonate="chrome", timeout=30)
    r.raise_for_status()
    data = r.json()
    if not isinstance(data, list):
        raise ValueError(f"unexpected exam-dates response: {str(data)[:100]}")
    return {date_key(x) for x in data} - {""}

def fetch_sessions(fmt):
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

def get_format(fmt, probe=False):
    """Returns (sessions, hidden).
    If the site's date list is empty, sessions is [] (the site shows nothing).
    hidden = sessions the API still lists in that case (only looked up when probe=True)."""
    if not fetch_dates(fmt):
        hidden = []
        if probe:
            try:
                hidden = fetch_sessions(fmt)
            except Exception:
                hidden = []
        return [], hidden
    return fetch_sessions(fmt), []

def ident(it):
    return str(it.get("plannedExamId") or json.dumps(it, sort_keys=True))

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
            "fmt": fmt,
            "url": book_url(it)}

def check(state):
    seen = set(state.get("seen", []))
    alerts = state.get("alerts", {})
    history = state.get("history", [])
    had_errors = state.get("had_errors", state.get("failing", False))
    now = utcnow().isoformat()
    state["n"] = state.get("n", 0) + 1
    probe = state["n"] % 5 == 0          # every 5th check, look for 'hidden' sessions

    # 1) read each format separately
    current, errors, failed, hidden = {}, [], set(), []
    for fmt in FORMATS:
        try:
            sessions, hid = get_format(fmt, probe)
        except Exception as e:
            errors.append(f"{FORMATS[fmt][0]}: {e}")
            failed.add(fmt)
            continue
        for it in sessions:
            current[f"{fmt}|{ident(it)}"] = (fmt, it)
        for it in hid:
            hidden.append(f"{str(it.get('examDate', ''))[:10]} {str(it.get('startTime', ''))[:5]} "
                          f"{it.get('venueName', '?')} ({FORMATS[fmt][0]})")

    # 2) double check: a new slot must still be there ~3 seconds later
    new = [k for k in current if k not in seen]
    if new:
        time.sleep(3)
        for fmt in {current[k][0] for k in new}:
            try:
                again = {f"{fmt}|{ident(it)}" for it in get_format(fmt)[0]}
            except Exception:
                again = set()
            for k in [k for k in new if current[k][0] == fmt and k not in again]:
                del current[k]            # not confirmed: no alert now, retried next check
        new = [k for k in new if k in current]

    # 3) alerts for confirmed new slots (and a history entry for the weekly summary)
    for key in new:
        fmt, it = current[key]
        details = describe(it)
        alerts[key] = {"details": details, "msgs": broadcast(alert_text(fmt, details), it)}
        history.append({"key": key, "first": now,
                        "date": str(it.get("examDate", ""))[:10],
                        "start": str(it.get("startTime", ""))[:5],
                        "venue": it.get("venueName", "?"), "fmt": fmt, "gone": None})

    # 4) slots that disappeared -> edit the old alert (only for formats that were read fine)
    for key in list(alerts):
        fmt = int(key.split("|", 1)[0])
        if fmt not in failed and key not in current:
            mark_gone(alerts.pop(key))
            for h in reversed(history):
                if h.get("key") == key and not h.get("gone"):
                    h["gone"] = now
                    break

    # 5) errors
    if errors and not had_errors:
        notify("⚠️ IELTS bot can't read the site:\n" + "\n".join(errors))

    # 6) save state (a failed format keeps its old data until STALE_AFTER failures)
    kept = {k for k in seen if int(k.split("|", 1)[0]) in failed}
    state["seen"] = sorted(kept | set(current))
    state["alerts"] = alerts
    cutoff = (utcnow() - timedelta(days=90)).isoformat()
    state["history"] = [h for h in history if h.get("first", "") >= cutoff][-200:]

    open_by = state.get("open_by_fmt", {})
    fails = state.get("fmt_fail", {})
    for fmt in FORMATS:
        k = str(fmt)
        if fmt in failed:
            fails[k] = fails.get(k, 0) + 1
            if fails[k] >= STALE_AFTER:
                open_by[k] = []
        else:
            fails[k] = 0
            open_by[k] = [compact(f, i) for f, i in current.values() if f == fmt]
    state["open_by_fmt"] = open_by
    state["fmt_fail"] = fails
    all_open = [o for lst in open_by.values() for o in lst]
    state["open"] = sorted(all_open, key=lambda o: (o["date"], o["start"]))
    state["slots"] = len(all_open)

    state["last_run"] = now
    state["had_errors"] = bool(errors)
    state["failing"] = len(failed) == len(FORMATS)    # True only if nothing can be read
    if errors:
        state["last_error"] = "; ".join(errors)[:300]
    else:
        state["last_ok"] = now
        state["last_error"] = ""

    # 7) private note if the API lists sessions that the site's date list hides
    if probe:
        hidden = sorted(set(hidden))
        if hidden and hidden != state.get("hidden"):
            notify("ℹ️ The booking API lists session(s) that the site's date list does not show, "
                   "so I did NOT send an alert:\n" + "\n".join(hidden) +
                   "\n\nPlease compare with the official site.")
        state["hidden"] = hidden

    print("ok" if not errors else f"errors: {errors}", "| open slots:", len(current),
          "| new:", len(new))

# ---------- weekly summary ----------
def fmt_dur(mins):
    mins = int(round(mins))
    if mins < 1:
        return "<1 min"
    if mins < 60:
        return f"≈{mins} min"
    if mins < 1440:
        return f"≈{mins // 60} h {mins % 60} min"
    return f"≈{mins // 1440} d {(mins % 1440) // 60} h"

def summary_text(state):
    cutoff = utcnow() - timedelta(days=7)
    rows = [h for h in state.get("history", [])
            if datetime.fromisoformat(h["first"]) >= cutoff]
    closed = [h for h in rows if h.get("gone")]
    durs = sorted((datetime.fromisoformat(h["gone"]) - datetime.fromisoformat(h["first"])
                   ).total_seconds() / 60 for h in closed)
    lines = ["📊 Weekly summary · Résumé de la semaine · ملخص الأسبوع", ""]
    lines.append(f"🆕 New sessions · Nouvelles sessions · جلسات جديدة: {len(rows)}")
    lines.append(f"✅ Taken or closed · Prises ou fermées · انتهت: {len(closed)}")
    lines.append(f"🟢 Open now · Ouvertes maintenant · متاحة الآن: {state.get('slots', 0)}")
    if durs:
        lines.append(f"⏱ Median time open · Durée médiane · المدة الوسيطة: {fmt_dur(durs[len(durs) // 2])}")
        lines.append(f"⚡ Fastest · Plus rapide · الأسرع: {fmt_dur(durs[0])}")
    if rows:
        lines += ["", "🕒 Releases · Ouvertures · الإصدارات:"]
        for h in sorted(rows, key=lambda x: x["first"])[-6:]:
            t = datetime.fromisoformat(h["first"]).astimezone(ALG)
            d = h.get("date", "")
            lines.append(f"• {t:%a %d/%m %H:%M} → {d[8:10]}/{d[5:7]} {h.get('venue', '')}")
    else:
        lines += ["", "No new sessions this week",
                  "Aucune nouvelle session cette semaine",
                  "لا توجد جلسات جديدة هذا الأسبوع"]
    lines += ["", "ℹ️ Times are approximate · Heures approximatives · الأوقات تقريبية"]
    return "\n".join(lines)

def weekly_summary(state):
    """Every Sunday after 20:00 (Algiers time), once per week."""
    now = utcnow().astimezone(ALG)
    iso = now.isocalendar()
    week_id = f"{iso[0]}-W{iso[1]:02d}"
    if now.weekday() != 6 or now.hour < 20 or state.get("last_summary") == week_id:
        return
    text = summary_text(state)
    sent = [send(text, chat) for chat in (CHAT_ID, CHANNEL_ID) if chat]
    if any(sent):
        state["last_summary"] = week_id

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
    weekly_summary(state)
    update_channel_status(state)
    STATE.write_text(json.dumps(state))

if __name__ == "__main__":
    arg = sys.argv[1] if len(sys.argv) > 1 else ""
    if arg == "test":
        notify("✅ test message from my IELTS bot")
    elif arg == "summary":
        # sends the weekly summary to YOUR private chat only (for testing)
        send(summary_text(load_state()), CHAT_ID)
        print("summary sent")
    elif arg == "demo":
        # sends a sample alert to YOUR private chat only, then marks it as gone after 8 seconds
        sample = {"examDate": "2027-01-16T00:00:00", "startTime": "17:00:00", "endTime": "19:45:00",
                  "venueName": "Jardy Hotel CB",
                  "venueStreetAddress1": "Route Nationale n°05 Bab Ezzouar, Algiers",
                  "fee": 40000.0, "currencyCode": "DZD", "lastSeats": True}
        details = describe(sample)
        mid = send(alert_text(2, details), CHAT_ID, markup=button_for(sample))
        print("sample alert sent, message id:", mid)
        time.sleep(8)
        if mid:
            mark_gone({"details": details, "msgs": [[str(CHAT_ID), mid]]})
            print("marked as gone")
    elif arg == "setup":
        requests.post(f"https://api.telegram.org/bot{TOKEN}/setMyCommands", json={"commands": [
            {"command": "status", "description": "Bot status / État / حالة البوت"},
            {"command": "slots", "description": "Open slots / Places / المواعيد المتاحة"},
            {"command": "remind", "description": "Exam reminder / Rappel / تذكير بالاختبار"},
            {"command": "myexams", "description": "My reminders / Mes rappels / تذكيراتي"},
            {"command": "start", "description": "About this bot / À propos / حول البوت"}]}, timeout=20)
        print("commands set")
    elif arg == "loop":
        while True:
            run_once()
            time.sleep(300)
    else:
        run_once()
