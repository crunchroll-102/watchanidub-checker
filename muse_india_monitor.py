"""
Muse India Hindi Dub monitor -> ntfy  (har 15 minute chalta hai)

Kya karta hai:
  1. Roz subah 8 baje (PKT): "This week" list -> aaj kya aa raha hai, agle 6 din,
     kal kya upload hua, aur kya schedule ke baad bhi upload NAHI hua.
  2. Har episode se 1 ghanta pehle reminder (agar website par time diya ho).
  3. Muse India YouTube par har naya [Hindi Dub] episode aate hi "Out now" alert + link.
  4. Schedule ka time guzar gaya aur 2 ghante baad bhi video nahi aaya -> "Not uploaded yet" alert.

Kuch miss na ho:
  - Har naya Hindi video alert hota hai (sirf schedule wali anime nahi).
  - GitHub late chale to bhi: video 48 ghante tak "naya" mana jata hai, reminder 15 min late tak bhi jata hai.
  - Website na khule to bhi YouTube alerts chalte rehte hain, aur aap ko din mein ek dafa "Problem" message aata hai.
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
SCHEDULE = "https://anilumi.in/dub-schedule"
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
def get_schedule():
    r = requests.get(SCHEDULE, timeout=30, headers=UA)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
    results, today = [], now().astimezone(IST).date()

    for tr in soup.select("tr"):
        text = tr.get_text(" ", strip=True)
        low = text.lower()
        if "muse india" not in low or "hindi" not in low:
            continue
        links = tr.find_all("a")
        anime = links[0].get_text(" ", strip=True) if links else ""
        if not anime:
            continue

        ep = re.search(r"Ep(?:isode)?\s*(\d+)\s*[·•|]\s*(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)\w*\s+"
                       r"(\d{1,2}\s+[A-Za-z]{3})", text, re.I)
        if not ep:
            continue
        try:
            date = datetime.strptime(f"{ep.group(2)} {today.year}", "%d %b %Y").date()
        except ValueError:
            continue
        if date < today - timedelta(days=60):          # December -> January
            date = date.replace(year=date.year + 1)

        release = None                                  # time ho to hi; kabhi andaza nahi
        tm = re.search(r"(\d{1,2})(?::(\d{2}))?\s*(a\.?m\.?|p\.?m\.?)\s*IST", text, re.I)
        if tm:
            h, mi, ap = int(tm.group(1)), int(tm.group(2) or 0), tm.group(3).lower()
            h = (h % 12) + (12 if ap.startswith("p") else 0)
            release = datetime(date.year, date.month, date.day, h, mi, tzinfo=IST).astimezone(timezone.utc)

        results.append({
            "key": f"{norm(anime)}|E{ep.group(1)}|{date.isoformat()}",
            "anime": anime,
            "episode": int(ep.group(1)),
            "date": date,
            "release": release,
        })

    # same entry do dafa na ho
    uniq = {x["key"]: x for x in results}
    return sorted(uniq.values(), key=lambda x: (x["date"], x["release"] or datetime.max.replace(tzinfo=timezone.utc)))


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
        if same_anime(item["anime"], info["anime"]) and item["episode"] in (info["episode"], info["season_ep"]):
            return v
    return None


def when_text(x):
    if x["release"]:
        return fmt_time(x["release"])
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
                 f"Status: Releases in {mins} minutes",
                 priority=4, tags="alarm_clock",
                 click=f"https://www.youtube.com/channel/{CHANNEL_ID}/videos")
            state["sent"][k] = cur.isoformat()


# ------------------------- 3) time guzar gaya, video nahi aaya -------------------------
def check_late(schedule, state):
    cur = now()
    for x in schedule:
        if not x["release"]:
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
        parts.append(f"WARNING: Could not read the schedule website.\n({schedule_error})\n"
                     "YouTube upload alerts are still working.")
    else:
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
    missing = [x for x in schedule if x["release"]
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
    if schedule_error:
        title = "Muse India This Week: schedule problem"
    elif todays:
        title = f"Muse India Today ({len(todays)}): " + ", ".join(names[:3]) + (" ..." if len(names) > 3 else "")
    else:
        title = f"Muse India This Week: {total} episode{'s' if total != 1 else ''} (none today)"

    body = "\n\n".join(parts) + "\n\nAll times are Pakistan time (PKT)."
    return title, body


# ------------------------- main -------------------------
def main():
    if not TOPIC:
        raise SystemExit("NTFY_TOPIC (secret NTFY_TOPIC_MUSE_INDIA) set nahi hai")

    state = load_state()
    manual = os.getenv("GITHUB_EVENT_NAME", "") == "workflow_dispatch"
    pk_now = now().astimezone(PKT)
    today = pk_now.date().isoformat()

    schedule, schedule_error = [], ""
    try:
        schedule = get_schedule()
        if not schedule:
            schedule_error = "the page opened but no Muse India entries were found (website may have changed)"
    except Exception as e:
        schedule_error = f"{type(e).__name__}: {e}"
    print("Schedule entries:", len(schedule), "|", schedule_error or "ok")

    upload_error = ""
    try:
        n = check_uploads(state, schedule)
        print("New upload alerts:", n)
    except Exception as e:
        upload_error = f"{type(e).__name__}: {e}"
        print("YouTube error:", upload_error)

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
