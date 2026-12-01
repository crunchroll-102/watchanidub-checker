"""
Muse India Hindi Dub monitor -> ntfy  (har 15 minute chalta hai)

Kya karta hai:
  1. Roz subah 8 baje (PKT): "This week" list -> aaj kya aa raha hai, agle 6 din,
     kal kya upload hua, aur kya schedule ke baad bhi upload NAHI hua.
  2. Har episode se 1 ghanta pehle reminder (agar time pata ho).
  3. Muse India YouTube par har naya [Hindi Dub] episode aate hi "Out now" alert + link.
  4. Schedule ka time guzar gaya aur 2 ghante baad bhi video nahi aaya -> "Not uploaded yet" alert.

Kuch miss na ho:
  - Har naya Hindi video alert hota hai (sirf schedule wali anime nahi).
  - Website ke ilawa YouTube ki pichli uploads se bhi roz/hafte wali anime ka andaza lagata hai.
  - Website do tareeqon se parhi jati hai (design badle to bhi ek chal jaye).
  - Purani state file (purana format) khud theek ho jati hai.
"""

import os
import re
import json
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

TOPIC = os.environ.get("NTFY_TOPIC", "").strip()
SERVER = os.getenv("NTFY_SERVER", "https://ntfy.sh").rstrip("/")
PKT = ZoneInfo("Asia/Karachi")
IST = ZoneInfo("Asia/Kolkata")

CHANNEL_ID = "UCYYhAzgWuxPauRXdPpLAX3Q"
RSS = f"https://www.youtube.com/feeds/videos.xml?channel_id={CHANNEL_ID}"
SCHEDULE = "https://anilumi.in/hindi-dub/this-week"   # Hindi dub ka hafta-war schedule
STATE_FILE = "muse_india_state.json"

DAILY_HOUR = int(os.getenv("DAILY_HOUR", "8"))          # roz subah ki list (PKT)
REMIND_MIN = int(os.getenv("REMIND_MIN", "60"))         # kitne minute pehle reminder
LATE_AFTER_H = int(os.getenv("LATE_AFTER_H", "2"))      # itne ghante baad bhi video na aaye = "not uploaded yet"
NEW_VIDEO_H = 48                                        # isse purana video "naya" nahi mana jata
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"}


# ------------------------- helpers -------------------------
def now():
    return datetime.now(timezone.utc)


def fmt_time(dt):
    return dt.astimezone(PKT).strftime("%I:%M %p").lstrip("0") + " PKT"


def fmt_day(d):
    return f"{d:%a} {d.day} {d:%b}"


def norm(s):
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def send(title, message, priority=3, tags="tv", click=None):
    if not TOPIC:
        print("[NTFY_TOPIC nahi mila, message nahi gaya]", title, "\n" + message)
        return False
    payload = {"topic": TOPIC, "title": title, "message": message,
               "priority": priority, "tags": tags.split(",")}
    if click:
        payload["click"] = click
    r = requests.post(SERVER, json=payload, timeout=30)   # JSON = Hindi/special letters bhi theek
    r.raise_for_status()
    print("Notification sent:", title)
    return True


# ------------------------- state -------------------------
def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            raw = json.load(f)
    except Exception:
        raw = {}

    videos = raw.get("videos") or {}
    if isinstance(videos, list):                      # purana format: sirf IDs ki list
        videos = {v: {"id": v, "title": "", "published": "", "link": ""} for v in videos}

    return {
        "videos": videos,
        "sent": raw.get("sent") or {},
        "daily": raw.get("daily") or "",
        "problem": raw.get("problem") or "",
        # Pehle se videos hain = pehle bhi chal chuka hai, purane videos par alert nahi
        "seeded": raw.get("seeded", bool(videos)),
    }


def save_state(state):
    vids = sorted(state["videos"].values(), key=lambda v: v.get("published") or "", reverse=True)[:300]
    state["videos"] = {v["id"]: v for v in vids}
    cutoff = (now() - timedelta(days=30)).isoformat()
    state["sent"] = {k: v for k, v in state["sent"].items() if v >= cutoff}
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


# ------------------------- YouTube title -------------------------
def parse_video_title(title):
    """'[Hindi Dub] Re:ZERO -Starting Life in Another World- | Episode 74 (S4E08) | Muse IN'
       -> anime, episode, season, season_ep"""
    t = re.sub(r"\[\s*hindi\s*dub\s*\]", "", title, flags=re.I)
    t = re.sub(r"\|\s*muse\s*(in|india)\s*$", "", t.strip(), flags=re.I).strip()
    m = re.search(r"(.*?)[\s|\-–]*\bEp(?:isode)?\.?\s*(\d+)\s*(?:\(\s*S(\d+)\s*E(\d+)\s*\))?", t, re.I)
    if not m:
        return {"anime": t.strip(" -|–"), "episode": None, "season": None, "season_ep": None}
    return {
        "anime": m.group(1).strip(" -|–"),
        "episode": int(m.group(2)),
        "season": int(m.group(3)) if m.group(3) else None,
        "season_ep": int(m.group(4)) if m.group(4) else None,
    }


def is_hindi(title):
    return "hindi" in title.lower()


def ep_text(info):
    if info.get("episode") is None:
        return ""
    s = f"Episode {info['episode']}"
    if info.get("season"):
        s += f" (Season {info['season']}, Ep {info['season_ep']})"
    return s


# ------------------------- schedule website -------------------------
DAYS = "Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday"
MONTHS = ["January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December"]
DAY_RE = re.compile(rf"^(?:{DAYS})\s+(\d{{1,2}})\s+({'|'.join(MONTHS)})$")
TIME_RE = re.compile(r"(\d{1,2}):(\d{2})\s*(am|pm)", re.I)


def guess_year(day, month, ref):
    best = None
    for y in (ref.year - 1, ref.year, ref.year + 1):
        d = datetime(y, month, day).date()
        if best is None or abs((d - ref).days) < abs((best - ref).days):
            best = d
    return best.year


FAQ_RE = re.compile(
    rf"([^;?]+?) episode (\d+) \((.+?), (?:{DAYS}) (\d{{1,2}}) ({'|'.join(MONTHS)})"
    r"(?:, (\d{1,2}):(\d{2}) ?(am|pm) IST)?\)", re.I)
LI_RE = re.compile(r"^(.*?)\s*Episode\s+(\d+)\s*·\s*(.+?)\s*·\s*(.+)$", re.I)


def _entry(anime, ep, platform, date, hh=None, mm=None, ap=None):
    release = None
    if hh is not None:
        h = (int(hh) % 12) + (12 if ap.lower() == "pm" else 0)
        release = datetime(date.year, date.month, date.day, h, int(mm), tzinfo=IST).astimezone(timezone.utc)
    anime = re.sub(r"\s+", " ", anime).strip(" -–·")
    return {"key": f"{norm(anime)}|E{ep}|{date.isoformat()}", "anime": anime, "episode": int(ep),
            "date": date, "release": release, "source": "site", "platform": platform}


def get_site_schedule():
    """anilumi.in/hindi-dub/this-week -> sirf Muse India wali entries.
       Do tareeqon se padhta hai (page ka design badle to bhi ek chal jaye):
         1) 'Day by day' list ke har item se
         2) neeche FAQ wale paragraph se
       Returns (muse_entries, total_parsed). total_parsed = 0 matlab page padha nahi gaya."""
    r = requests.get(SCHEDULE, timeout=30, headers=UA)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    today = now().astimezone(IST).date()
    found = {}

    # 1) Day by day list
    for li in soup.find_all("li"):
        txt = re.sub(r"\s+", " ", li.get_text(" ", strip=True))
        m = LI_RE.match(txt)
        if not m or not m.group(1):
            continue
        head = li.find_previous(["h3", "h2", "h4"])
        dm = DAY_RE.match(re.sub(r"\s+", " ", head.get_text(" ", strip=True))) if head else None
        if not dm:
            continue
        day, month = int(dm.group(1)), MONTHS.index(dm.group(2)) + 1
        date = datetime(guess_year(day, month, today), month, day).date()
        t = TIME_RE.search(m.group(3))
        e = _entry(m.group(1), m.group(2), m.group(4), date,
                   *(t.groups() if t else (None, None, None)))
        found[e["key"]] = e

    # 2) FAQ paragraph (backup)
    if not found:
        flat = re.sub(r"\s+", " ", soup.get_text(" ")).strip()
        for m in FAQ_RE.finditer(flat):
            day, month = int(m.group(4)), MONTHS.index(m.group(5).capitalize()) + 1
            date = datetime(guess_year(day, month, today), month, day).date()
            title = m.group(1).split("?")[-1].split(";")[-1]
            e = _entry(title, m.group(2), m.group(3), date, m.group(6), m.group(7), m.group(8))
            found[e["key"]] = e

    total = len(found)
    if not total:   # GitHub log mein dikhe ke page par kya aaya (masla dhoondne ke liye)
        print("Page title:", soup.title.get_text(strip=True) if soup.title else "(none)")
        print("Page text sample:", re.sub(r"\s+", " ", soup.get_text(" "))[:600])
    muse = [x for x in found.values() if "muse" in x["platform"].lower()]
    print(f"Website: {total} Hindi episodes read, {len(muse)} on Muse India")
    return muse, total


# ------------------------- YouTube history se andaza -------------------------
def predict_from_uploads(state, days_ahead=7):
    """Muse India har anime ek fixed waqt par upload karta hai (roz ya har hafte).
       Pichli uploads dekh kar agli episodes ka andaza lagata hai."""
    by_anime = {}
    for v in state["videos"].values():
        if not is_hindi(v.get("title", "")) or not v.get("published"):
            continue
        info = parse_video_title(v["title"])
        if info["episode"] is None or not info["anime"]:
            continue
        pub = datetime.fromisoformat(v["published"].replace("Z", "+00:00"))
        by_anime.setdefault(norm(info["anime"]), []).append((pub, info))

    cur = now()
    out = []
    for ups in by_anime.values():
        ups.sort(key=lambda x: x[0])
        p2, i2 = ups[-1]
        step = None
        if len(ups) >= 2:
            p1, i1 = ups[-2]
            gap = p2 - p1
            if i2["episode"] == i1["episode"] + 1:      # lagataar episodes
                if timedelta(hours=20) <= gap <= timedelta(hours=28):
                    step = timedelta(days=1)
                elif timedelta(days=6) <= gap <= timedelta(days=8):
                    step = timedelta(days=7)
        if step is None:
            # Sirf 1 episode pata hai (YouTube feed mein purane videos nahi hote).
            # 30 ghante tak agla episode nahi aaya = roz wali nahi, to hafte wali (weekly) maan lo.
            age = cur - p2
            if timedelta(hours=30) <= age <= timedelta(days=8):
                step = timedelta(days=7)
            else:
                continue
        # Ek upload miss hua = series khatam ya ruk gayi, andaza band (ghalat alerts se bachne ke liye)
        if cur - p2 > step * 1.2 + timedelta(hours=12):
            continue
        # time ko 5 minute par round karo (8:00:09 PM -> 8:00 PM)
        base = p2.replace(second=0, microsecond=0)
        base -= timedelta(minutes=base.minute % 5)
        ep, at = i2["episode"], base
        se = i2["season_ep"]
        while True:
            at += step
            ep += 1
            se = se + 1 if se else None
            if at - cur > timedelta(days=days_ahead):
                break
            if at < cur - timedelta(hours=24):
                continue
            d = at.astimezone(PKT).date()
            out.append({
                "key": f"{norm(i2['anime'])}|E{ep}|{d.isoformat()}",
                "anime": i2["anime"], "episode": ep, "season_ep": se, "date": d,
                "release": at, "source": "expected",
            })
    return out


def build_schedule(state):
    """Website + YouTube andaza ko jodta hai. Returns (schedule, site_error)."""
    site, site_error = [], ""
    try:
        site, total = get_site_schedule()
        if total == 0:
            site_error = "schedule page opened but could not be read (website may have changed)"
    except Exception as e:
        site_error = f"{type(e).__name__}: {e}"

    merged = list(site)
    for x in predict_from_uploads(state):
        dup = any(same_anime(x["anime"], y["anime"]) and y["episode"] in (x["episode"], x.get("season_ep"))
                  for y in site)
        if not dup:
            merged.append(x)
    merged.sort(key=lambda x: (x["date"], x["release"] or datetime.max.replace(tzinfo=timezone.utc)))
    return merged, site_error


# ------------------------- matching -------------------------
def same_anime(a, b):
    a, b = norm(a), norm(b)
    if not a or not b:
        return False
    if a in b or b in a:
        return True
    wa, wb = a.split(), b.split()
    return len(wa) >= 2 and len(wb) >= 2 and wa[:2] == wb[:2]


def find_upload(item, state):
    for v in state["videos"].values():
        info = parse_video_title(v.get("title", ""))
        if same_anime(item["anime"], info["anime"]) and (
                item["episode"] in (info["episode"], info["season_ep"])
                or (item.get("season_ep") and item["season_ep"] == info["season_ep"])):
            return v
    return None


def when_text(x):
    if x["release"]:
        t = fmt_time(x["release"])
        return t + " (expected)" if x.get("source") == "expected" else t
    return "time not announced"


# ------------------------- 1) naye YouTube uploads -------------------------
def check_uploads(state, schedule):
    r = requests.get(RSS, timeout=30, headers=UA)
    r.raise_for_status()
    root = ET.fromstring(r.content)
    ns = {"atom": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015"}

    new_count = 0
    for entry in root.findall("atom:entry", ns):
        vid = entry.findtext("yt:videoId", namespaces=ns)
        title = entry.findtext("atom:title", namespaces=ns) or ""
        published = entry.findtext("atom:published", namespaces=ns) or ""
        if not vid or vid in state["videos"]:
            continue

        link = f"https://www.youtube.com/watch?v={vid}"
        state["videos"][vid] = {"id": vid, "title": title, "published": published, "link": link}

        if not state["seeded"] or not is_hindi(title) or not published:
            continue
        pub = datetime.fromisoformat(published.replace("Z", "+00:00"))
        if now() - pub > timedelta(hours=NEW_VIDEO_H):
            continue

        info = parse_video_title(title)
        sched = next((x for x in schedule if same_anime(x["anime"], info["anime"])
                      and x["episode"] in (info["episode"], info["season_ep"])), None)
        late = ""
        if sched and sched["release"] and pub - sched["release"] > timedelta(minutes=30):
            mins = int((pub - sched["release"]).total_seconds() // 60)
            late = f"\nNote: uploaded {mins // 60}h {mins % 60}m later than scheduled"

        send(f"{info['anime']} - {ep_text(info) or 'New video'} (Hindi Dub)",
             f"Anime: {info['anime']}\n"
             f"Episode: {ep_text(info).replace('Episode ', '') or 'not in title'}\n"
             f"Type: Hindi Dub\n"
             f"Uploaded: {fmt_day(pub.astimezone(PKT))}, {fmt_time(pub)}\n"
             f"Platform: Muse India (YouTube)\n"
             f"Status: OUT NOW{late}\n\n{link}",
             priority=4, tags="white_check_mark,tv", click=link)
        new_count += 1

    if not state["seeded"]:
        print("Pehli run: purane videos save kiye, un par alert nahi bheja.")
        state["seeded"] = True
    return new_count


# ------------------------- 2) 1 ghanta pehle reminder -------------------------
def check_reminders(schedule, state):
    cur = now()
    for x in schedule:
        if not x["release"]:
            continue
        k = "rem|" + x["key"]
        if k in state["sent"]:
            continue
        before = x["release"] - cur
        # reminder ka waqt aa gaya (GitHub late ho to bhi, release se pehle tak bhej do)
        if timedelta(0) < before <= timedelta(minutes=REMIND_MIN + 5):
            if find_upload(x, state):            # pehle hi aa gaya
                state["sent"][k] = cur.isoformat()
                continue
            mins = max(1, int(before.total_seconds() // 60))
            send(f"{x['anime']} - Episode {x['episode']} (Hindi Dub)",
                 f"Anime: {x['anime']}\n"
                 f"Episode: {x['episode']}\n"
                 f"Type: Hindi Dub\n"
                 f"Time: {fmt_day(x['release'].astimezone(PKT))}, {fmt_time(x['release'])}\n"
                 f"Platform: Muse India (YouTube)\n"
                 f"Status: Releases in {mins} minutes"
                 + ("\n(Time based on its usual upload slot)" if x.get("source") == "expected" else ""),
                 priority=4, tags="alarm_clock",
                 click=f"https://www.youtube.com/channel/{CHANNEL_ID}/videos")
            state["sent"][k] = cur.isoformat()


# ------------------------- 3) time guzar gaya, video nahi aaya -------------------------
def check_late(schedule, state):
    cur = now()
    for x in schedule:
        if not x["release"] or x.get("source") == "expected":   # andaze par "late" alert nahi
            continue
        k = "late|" + x["key"]
        overdue = cur - x["release"]
        if k in state["sent"] or not (timedelta(hours=LATE_AFTER_H) <= overdue <= timedelta(hours=24)):
            continue
        if not find_upload(x, state):
            send(f"Not uploaded yet: {x['anime']} - Episode {x['episode']}",
                 f"Anime: {x['anime']}\n"
                 f"Episode: {x['episode']}\n"
                 f"Scheduled: {fmt_day(x['release'].astimezone(PKT))}, {fmt_time(x['release'])}\n"
                 f"Status: {LATE_AFTER_H}+ hours late, no video found on Muse India yet.\n\n"
                 "It may be delayed. You will get an 'OUT NOW' alert when it is uploaded.",
                 priority=3, tags="hourglass",
                 click=f"https://www.youtube.com/channel/{CHANNEL_ID}/videos")
        state["sent"][k] = cur.isoformat()


# ------------------------- 4) roz subah ki "this week" list -------------------------
def daily_report(schedule, state, schedule_error):
    cur = now()
    today = cur.astimezone(PKT).date()
    week_end = today + timedelta(days=6)
    parts = []

    def line(x, with_day=False):
        d = (x["release"].astimezone(PKT).date() if x["release"] else x["date"])
        day = f"{fmt_day(d)}, " if with_day else ""
        done = " (already uploaded)" if find_upload(x, state) else ""
        return f"- {x['anime']} | Ep {x['episode']} | {day}{when_text(x)}{done}"

    def pk_date(x):
        return x["release"].astimezone(PKT).date() if x["release"] else x["date"]

    todays = [x for x in schedule if pk_date(x) == today]
    rest = [x for x in schedule if today < pk_date(x) <= week_end]

    if schedule_error:
        parts.append(f"Note: schedule website problem ({schedule_error}).\n"
                     "List below is from Muse India's usual upload times.")

    parts.append(f"TODAY ({fmt_day(today)}) - {len(todays)} episode{'s' if len(todays) != 1 else ''}")
    parts.append("\n".join(line(x) for x in todays) if todays else "- Nothing scheduled today")

    parts.append(f"NEXT 6 DAYS - {len(rest)} episode{'s' if len(rest) != 1 else ''}")
    if rest:
        by_day = {}
        for x in rest:
            by_day.setdefault(pk_date(x), []).append(x)
        parts.append("\n\n".join(fmt_day(d) + "\n" + "\n".join(line(x) for x in xs)
                                 for d, xs in sorted(by_day.items())))
    else:
        parts.append("- Nothing scheduled")

    # kal (pichle 24 ghante) kya upload hua
    recent = []
    for v in state["videos"].values():
        if not is_hindi(v.get("title", "")) or not v.get("published"):
            continue
        pub = datetime.fromisoformat(v["published"].replace("Z", "+00:00"))
        if cur - pub <= timedelta(hours=24):
            info = parse_video_title(v["title"])
            recent.append((pub, f"- {info['anime']} | {ep_text(info) or 'video'} | {fmt_time(pub)}"))
    parts.append(f"UPLOADED IN LAST 24 HOURS - {len(recent)}")
    parts.append("\n".join(t for _, t in sorted(recent)) if recent else "- No new Hindi dub uploads")

    # jo schedule tha lekin nahi aaya (pichle 2 din)
    missing = [x for x in schedule if x["release"] and x.get("source") != "expected"
               and timedelta(hours=LATE_AFTER_H) <= cur - x["release"] <= timedelta(days=2)
               and not find_upload(x, state)]
    if missing:
        parts.append(f"SCHEDULED BUT NOT UPLOADED - {len(missing)}")
        parts.append("\n".join(line(x, True) for x in missing))

    total = len(todays) + len(rest)
    names = []
    for x in todays:
        if x["anime"] not in names:
            names.append(x["anime"])
    week_names = []
    for x in rest:
        if x["anime"] not in week_names and x["anime"] not in names:
            week_names.append(x["anime"])
    shown = ", ".join(names[:2]) + (" ..." if len(names) > 2 else "")
    title = (f"Muse India: Today {len(todays)}" + (f" ({shown})" if names else "") +
             f" | This week {total} eps, {len(set(names) | set(week_names))} anime")

    body = "\n\n".join(parts) + "\n\nAll times are Pakistan time (PKT). \"(expected)\" = based on its usual upload time."
    return title, body


# ------------------------- main -------------------------
def main():
    if not TOPIC:
        raise SystemExit("NTFY_TOPIC (secret NTFY_TOPIC_MUSE_INDIA) set nahi hai")

    state = load_state()
    manual = os.getenv("GITHUB_EVENT_NAME", "") == "workflow_dispatch"
    pk_now = now().astimezone(PKT)
    today = pk_now.date().isoformat()

    # Pehle YouTube padho (taake andaze ke liye taaza history ho), phir schedule banao
    upload_error = ""
    try:
        n = check_uploads(state, [])
        print("New upload alerts:", n)
    except Exception as e:
        upload_error = f"{type(e).__name__}: {e}"
        print("YouTube error:", upload_error)

    schedule, schedule_error = build_schedule(state)
    print("Schedule entries:", len(schedule), "|", schedule_error or "ok")
    for x in schedule:
        print("  ", x["source"], x["anime"], x["episode"], x["release"] or x["date"])

    if schedule:
        check_reminders(schedule, state)
        check_late(schedule, state)

    if manual or (pk_now.hour >= DAILY_HOUR and state["daily"] != today):
        title, body = daily_report(schedule, state, schedule_error)
        if manual:
            title = "Manual check: " + title
            body += f"\n\nSystem OK. Checked at {fmt_time(now())}."
        send(title, body, priority=3, tags="calendar")
        if not manual:
            state["daily"] = today

    # Koi bhi hissa fail ho to din mein sirf ek "Problem" message
    if upload_error and state["problem"] != today:
        send("Muse India Monitor: Problem",
             f"Could not read the Muse India YouTube feed.\nError: {upload_error}\n\n"
             "New episode alerts may be late. It will retry every 15 minutes.",
             priority=4, tags="warning")
        state["problem"] = today

    save_state(state)
    print("Monitor completed.")


if __name__ == "__main__":
    main()
