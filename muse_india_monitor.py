"""
Hindi Dub monitor -> ntfy  (har 15 minute chalta hai)  v2

Source:
  - Schedule: anilumi.in/hindi-dub/this-week (SAARE platforms: Muse, Crunchyroll, Netflix...)
  - Muse India YouTube feed (asli upload pakadne ke liye + time ka andaza)

Har episode ke liye:
  1. 1 din pehle, 1 ghanta pehle, 15 minute pehle reminder (REMIND_OFFSETS)
     Har reminder apne waqt se 3 ghante pehle ntfy par schedule ho jata hai,
     is liye GitHub late chale to bhi alert time par aata hai.
  2. Muse India: YouTube par video aate hi "OUT NOW" + link
     Baqi platforms: release time par "OUT NOW"
  3. Muse India: 2 ghante baad bhi video nahi aaya -> "Not uploaded yet"
  4. Roz subah 8 baje (PKT): aaj + agle 6 din ki list

Error kam karne ke liye:
  - Website har 15 min nahi, har 3 ghante mein 1 baar kholte hain. Aakhri sahi list
    muse_india_state.json mein save rehti hai, website block kare (403) to wahi chalti hai.
    hindi_dub_alerts.py bhi yahi saved list use karta hai.
  - YouTube feed fail ho to dobara try, phir doosra feed. Alert sirf 3 ghante lagatar fail par.
"""

import os
import re
import json
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

TOPIC = os.environ.get("NTFY_TOPIC", "").strip()
SERVER = (os.getenv("NTFY_SERVER") or "https://ntfy.sh").rstrip("/")
PKT = ZoneInfo("Asia/Karachi")
IST = ZoneInfo("Asia/Kolkata")

CHANNEL_ID = "UCYYhAzgWuxPauRXdPpLAX3Q"
RSS = f"https://www.youtube.com/feeds/videos.xml?channel_id={CHANNEL_ID}"
RSS_BACKUP = f"https://www.youtube.com/feeds/videos.xml?playlist_id=UU{CHANNEL_ID[2:]}"   # wahi videos, doosra feed
MUSE_VIDEOS = f"https://www.youtube.com/channel/{CHANNEL_ID}/videos"
SCHEDULE = "https://anilumi.in/hindi-dub/this-week"
STATE_FILE = "muse_india_state.json"

DAILY_HOUR = int(os.getenv("DAILY_HOUR") or "8")              # roz subah ki list (PKT)
REMIND_OFFSETS = sorted({int(x) for x in (os.getenv("REMIND_OFFSETS") or "1440,60,15").split(",")
                         if x.strip().isdigit() and int(x) > 0}, reverse=True)
AHEAD_H = float(os.getenv("SCHEDULE_AHEAD_H") or "8")         # alert kitne ghante pehle ntfy par schedule ho
LATE_AFTER_H = int(os.getenv("LATE_AFTER_H") or "2")
RELEASE_GRACE_H = 3                                           # release ke itne ghante baad tak "out" alert
NEW_VIDEO_H = 48
SITE_EVERY_H = 3                                              # website itne ghante mein 1 baar kholo
SITE_RETRY_MIN = 55                                           # fail ho to itne minute baad dobara
SITE_ALERT_H = 36                                             # itne ghante lagatar fail ho tab hi alert
SITE_MAX_AGE_H = 24 * 7                                       # is se purani saved list use nahi hoti
YT_ALERT_H = 3                                                # YouTube itne ghante lagatar fail ho tab hi alert
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"}


# ------------------------- helpers -------------------------
def now():
    return datetime.now(timezone.utc)


def hours_since(iso):
    """ISO time se ab tak kitne ghante. Khali/ghalat ho to None."""
    try:
        return (now() - datetime.fromisoformat(iso)).total_seconds() / 3600
    except (TypeError, ValueError):
        return None


def request_retry(method, url, waits=(5, 15, 30), codes=(429, 500, 502, 503, 504), **kw):
    """Sirf waqti error par dobara try. 403 (mana) par dobara zor nahi lagate."""
    for wait in (*waits, None):
        try:
            r = requests.request(method, url, timeout=30, **kw)
            if r.status_code not in codes or wait is None:
                r.raise_for_status()
                return r
            why = f"HTTP {r.status_code}"
        except requests.ConnectionError as e:
            if wait is None:
                raise
            why = type(e).__name__
        print(f"{why}: {url} | {wait}s baad dobara")
        time.sleep(wait)


def fmt_time(dt):
    return dt.astimezone(PKT).strftime("%I:%M %p").lstrip("0") + " PKT"


def fmt_day(d):
    return f"{d:%a} {d.day} {d:%b}"


def norm(s):
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def dur_text(mins):
    mins = max(1, round(mins))
    if mins < 60:
        return f"{mins} minutes"
    h = round(mins / 60)
    if h >= 24 and h % 24 == 0:
        return "1 day" if h == 24 else f"{h // 24} days"
    return "1 hour" if h == 1 else f"{h} hours"


NTFY = {"sent": 0, "error": ""}                               # is run ka hisab, GitHub ke run page par dikhta hai
NTFY_MAX = 3800                                               # bytes: is se lamba message ntfy file bana deta hai


def split_text(text, limit=NTFY_MAX):
    """Lambi list ko lines par tor kar hisson mein baantta hai."""
    parts, cur = [], ""
    for line in text.split("\n"):
        if cur and len((cur + "\n" + line).encode()) > limit:
            parts.append(cur.strip("\n"))
            cur = line
        else:
            cur = cur + "\n" + line if cur else line
    return parts + [cur.strip("\n")]


def send(title, message, priority=3, tags="tv", click=None, delay=None):
    """delay = datetime: ntfy khud us waqt bhejega. Fail ho to False (taake agli run dobara try kare)."""
    if not TOPIC:
        print("[NTFY_TOPIC nahi mila, message nahi gaya]", title, "\n" + message)
        return False
    payload = {"topic": TOPIC, "title": title, "message": message,
               "priority": priority, "tags": tags.split(",")}
    if click:
        payload["click"] = click
    if delay:
        payload["delay"] = str(int(delay.timestamp()))
    try:
        # ek dafa poori koshish nakam ho jaye to baqi messages par lamba intezar nahi (warna job timeout)
        request_retry("POST", SERVER, waits=() if NTFY["error"] else (5, 15, 30), json=payload)
    except Exception as e:
        resp = getattr(e, "response", None)
        NTFY["error"] = f"{e} {resp.text[:200] if resp is not None else ''}".strip()
        print("ntfy error:", title, "|", NTFY["error"])
        return False
    NTFY["sent"] += 1
    print("Sent:", title, ("| scheduled for " + fmt_time(delay)) if delay else "| now")
    return True


# ------------------------- state -------------------------
def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            raw = json.load(f)
    except Exception:
        raw = {}

    videos = raw.get("videos") or {}
    if isinstance(videos, list):
        videos = {v: {"id": v, "title": "", "published": "", "link": ""} for v in videos}

    return {
        "videos": videos,
        "sent": raw.get("sent") or {},
        "daily": raw.get("daily") or "",
        "problem": raw.get("problem") or "",
        "yt_fail_since": raw.get("yt_fail_since") or "",
        "site": raw.get("site") or {},             # {at, entries, tried, fail_since, alerted}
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
FAQ_RE = re.compile(
    rf"([^;?]+?) episode (\d+) \((.+?), (?:{DAYS}) (\d{{1,2}}) ({'|'.join(MONTHS)})"
    r"(?:, (\d{1,2}):(\d{2}) ?(am|pm) IST)?\)", re.I)
LI_RE = re.compile(r"^(.*?)\s*Episode\s+(\d+)\s*·\s*(.+?)\s*·\s*(.+)$", re.I)
EP_LINE_RE = re.compile(r"^Episode\s+(\d+)\s*·\s*(.+?)\s*·\s*(.+)$", re.I)


def guess_year(day, month, ref):
    best = None
    for y in (ref.year - 1, ref.year, ref.year + 1):
        d = datetime(y, month, day).date()
        if best is None or abs((d - ref).days) < abs((best - ref).days):
            best = d
    return best.year


def _entry(anime, ep, platform, date, hh=None, mm=None, ap=None):
    release = None
    if hh is not None:
        h = (int(hh) % 12) + (12 if ap.lower() == "pm" else 0)
        release = datetime(date.year, date.month, date.day, h, int(mm), tzinfo=IST).astimezone(timezone.utc)
    anime = re.sub(r"\s+", " ", anime).strip(" -–·")
    platform = re.sub(r"\s*FREE$", "", platform.strip(), flags=re.I).strip()
    return {"key": f"{norm(anime)}|E{ep}|{date.isoformat()}", "anime": anime, "episode": int(ep),
            "date": date, "release": release, "source": "site", "platform": platform,
            "muse": "muse" in platform.lower()}


def get_site_schedule():
    """Saare platforms ki Hindi dub entries. 3 tareeqon se parhta hai, jo zyada pakre woh use hota hai.
       Returns (entries, total)."""
    r = requests.get(SCHEDULE, timeout=30, headers=UA)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    today = now().astimezone(IST).date()

    # 1) <li> items
    by_li = {}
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
        e = _entry(m.group(1), m.group(2), m.group(4), date, *(t.groups() if t else (None, None, None)))
        by_li[e["key"]] = e

    # 2) Line by line (title ek line, "Episode N · time · platform" agli line)
    by_lines = {}
    lines = [ln.strip() for ln in soup.get_text("\n").split("\n") if ln.strip()]
    start = lines.index("Day by day") if "Day by day" in lines else 0
    end = next((i for i, l in enumerate(lines) if l.startswith("This week by platform")), len(lines))
    section = lines[start:end]
    cur_date = None
    for i, line in enumerate(section):
        dm = DAY_RE.match(line)
        if dm:
            day, month = int(dm.group(1)), MONTHS.index(dm.group(2)) + 1
            cur_date = datetime(guess_year(day, month, today), month, day).date()
            continue
        m = EP_LINE_RE.match(line)
        if m and cur_date and i > 0:
            t = TIME_RE.search(m.group(2))
            e = _entry(section[i - 1], m.group(1), m.group(3), cur_date, *(t.groups() if t else (None, None, None)))
            by_lines[e["key"]] = e

    # 3) FAQ paragraph (backup)
    by_faq = {}
    flat = re.sub(r"\s+", " ", soup.get_text(" ")).strip()
    for m in FAQ_RE.finditer(flat):
        day, month = int(m.group(4)), MONTHS.index(m.group(5).capitalize()) + 1
        date = datetime(guess_year(day, month, today), month, day).date()
        title = m.group(1).split("?")[-1].split(";")[-1]
        e = _entry(title, m.group(2), m.group(3), date, m.group(6), m.group(7), m.group(8))
        by_faq[e["key"]] = e

    print(f"Website parsers: li={len(by_li)} | lines={len(by_lines)} | faq={len(by_faq)}")
    found = max([by_li, by_lines, by_faq], key=len)
    entries = list(found.values())

    if not entries:
        print("Page title:", soup.title.get_text(strip=True) if soup.title else "(none)")
        print("Page text sample:", re.sub(r"\s+", " ", soup.get_text(" "))[:600])
    plats = {}
    for x in entries:
        plats[x["platform"]] = plats.get(x["platform"], 0) + 1
    print(f"Website: {len(entries)} Hindi episodes | by platform: {plats}")
    return entries, len(entries)


# ------------------------- YouTube history se andaza (sirf Muse) -------------------------
def _mod(dt):
    p = dt.astimezone(PKT)
    return p.hour * 60 + p.minute


def predict_from_uploads(state, days_ahead=7):
    by_anime = {}
    for v in state["videos"].values():
        if not is_hindi(v.get("title", "")) or not v.get("published"):
            continue
        info = parse_video_title(v["title"])
        if info["episode"] is None or not info["anime"]:
            continue
        pub = datetime.fromisoformat(v["published"].replace("Z", "+00:00"))
        by_anime.setdefault(norm(info["anime"]), []).append((pub, info))

    all_ups = [u for ups in by_anime.values() for u in ups]
    cur = now()
    out = []
    for ups in by_anime.values():
        ups.sort(key=lambda x: x[0])
        p2, i2 = ups[-1]

        # Kisi aur anime ne isi time slot par baad mein upload kiya = yeh show khatam
        if any(pub > p2 and not same_anime(info["anime"], i2["anime"]) and abs(_mod(pub) - _mod(p2)) <= 10
               for pub, info in all_ups):
            continue

        step = None
        if len(ups) >= 2:
            p1, i1 = ups[-2]
            gap = p2 - p1
            if i2["episode"] == i1["episode"] + 1:
                if timedelta(hours=20) <= gap <= timedelta(hours=28):
                    step = timedelta(days=1)
                elif timedelta(days=6) <= gap <= timedelta(days=8):
                    step = timedelta(days=7)
        if step is None:
            age = cur - p2
            if timedelta(hours=30) <= age <= timedelta(days=8):
                step = timedelta(days=7)
            else:
                continue
        if cur - p2 > step * 1.2 + timedelta(hours=12):
            continue

        base = p2.replace(second=0, microsecond=0)
        base -= timedelta(minutes=base.minute % 5)
        ep, at, se = i2["episode"], base, i2["season_ep"]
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
                "release": at, "source": "expected", "platform": "Muse India (YouTube)", "muse": True,
            })
    return out


def pack(x):
    return {**x, "date": x["date"].isoformat(), "release": x["release"].isoformat() if x["release"] else None}


def unpack(x):
    return {**x, "date": datetime.fromisoformat(x["date"]).date(),
            "release": datetime.fromisoformat(x["release"]) if x["release"] else None}


def site_schedule(state, fresh=False):
    """Website ki list: 3 ghante tak saved wali, phir nayi. Website mana kare to aakhri saved list.
       Returns (entries, error). error tabhi jab koi istemal ke qabil list na ho."""
    c = state["site"]
    age, tried = hours_since(c.get("at")), hours_since(c.get("tried"))
    due = age is None or age >= SITE_EVERY_H or fresh
    if due and (fresh or tried is None or tried * 60 >= SITE_RETRY_MIN):
        c["tried"] = now().isoformat()
        try:
            entries, total = get_site_schedule()
            if not total:
                raise ValueError("page opened but could not be read (website may have changed)")
            c.update(at=now().isoformat(), entries=[pack(x) for x in entries], fail_since="", error="")
            return entries, ""
        except Exception as e:
            c["error"] = f"{type(e).__name__}: {e}"
            c["fail_since"] = c.get("fail_since") or now().isoformat()
            print("Website error:", c["error"])
    if c.get("entries") and age is not None and age <= SITE_MAX_AGE_H:
        print(f"Saved list use ho rahi hai ({age:.1f} ghante purani, {len(c['entries'])} episodes)")
        return [unpack(x) for x in c["entries"]], ""
    return [], c.get("error") or "not loaded yet"


def build_schedule(state, fresh=False):
    site, site_error = site_schedule(state, fresh)

    merged = list(site)
    for x in predict_from_uploads(state):
        match = next((y for y in site if y["muse"] and same_anime(x["anime"], y["anime"])
                      and y["episode"] in (x["episode"], x.get("season_ep"))), None)
        if match is None:
            merged.append(x)
        elif match["release"] is None:          # website par time nahi: YouTube wala time use karo
            match["release"] = x["release"]
            match["source"] = "expected"

    far = datetime.max.replace(tzinfo=timezone.utc)
    merged.sort(key=lambda x: (x["date"], x["release"] or far))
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
    if not item.get("muse"):
        return None
    for v in state["videos"].values():
        if not is_hindi(v.get("title", "")):
            continue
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


def link_of(x):
    return MUSE_VIDEOS if x.get("muse") else SCHEDULE


# ------------------------- 1) Muse YouTube feed -------------------------
def check_uploads(state):
    """Feed padh kar state mein save karta hai. Naye Hindi videos ki list wapas (alert baad mein)."""
    codes = (404, 429, 500, 502, 503, 504)         # YouTube feed kabhi kabhi 404 bhi waqti deta hai
    try:
        r = request_retry("GET", RSS, codes=codes, headers=UA)
    except Exception as e:
        print("Main feed fail, doosra feed try:", e)
        r = request_retry("GET", RSS_BACKUP, waits=(5,), codes=codes, headers=UA)
    root = ET.fromstring(r.content)
    ns = {"atom": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015"}

    new = []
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
        if now() - pub <= timedelta(hours=NEW_VIDEO_H):
            new.append({"id": vid, "title": title, "pub": pub, "link": link})

    if not state["seeded"]:
        print("Pehli run: purane videos save kiye, un par alert nahi bheja.")
        state["seeded"] = True
    return new


def alert_uploads(new, schedule, state):
    for v in new:
        info = parse_video_title(v["title"])
        sched = next((x for x in schedule if x.get("muse") and same_anime(x["anime"], info["anime"])
                      and x["episode"] in (info["episode"], info["season_ep"])), None)
        late = ""
        if sched and sched["release"] and v["pub"] - sched["release"] > timedelta(minutes=30):
            mins = int((v["pub"] - sched["release"]).total_seconds() // 60)
            late = f"\nNote: uploaded {mins // 60}h {mins % 60}m later than scheduled"
        ok = send(f"{info['anime']} - {ep_text(info) or 'New video'} (Hindi Dub)",
             f"Anime: {info['anime']}\n"
             f"Episode: {ep_text(info).replace('Episode ', '') or 'not in title'}\n"
             f"Type: Hindi Dub\n"
             f"Uploaded: {fmt_day(v['pub'].astimezone(PKT))}, {fmt_time(v['pub'])}\n"
             f"Platform: Muse India (YouTube)\n"
             f"Status: OUT NOW{late}\n\n{v['link']}",
             priority=4, tags="white_check_mark,tv", click=v["link"])
        if not ok:                                  # alert nahi gaya: agli run dobara bheje
            state["videos"].pop(v["id"], None)


# ------------------------- 2) Reminders: 1 din, 1 ghanta, 15 min -------------------------
def check_reminders(schedule, state):
    cur = now()
    ahead = timedelta(hours=AHEAD_H)
    for x in schedule:
        rel = x["release"]
        if not rel or rel <= cur:
            continue
        for m in REMIND_OFFSETS:
            k = f"rem{m}|{x['key']}"
            if k in state["sent"] or (m == 60 and ("rem|" + x["key"]) in state["sent"]):
                continue
            fire = rel - timedelta(minutes=m)
            if fire - cur > ahead:                 # abhi door, agli run schedule karegi
                continue
            if find_upload(x, state):              # pehle hi upload ho gaya
                state["sent"][k] = cur.isoformat()
                continue
            if fire <= cur and any(rel - timedelta(minutes=o) > cur for o in REMIND_OFFSETS if o < m):
                state["sent"][k] = cur.isoformat()  # chhota reminder abhi aage hai, yeh skip
                continue
            delay = fire if fire - cur > timedelta(seconds=30) else None
            left = m if delay else (rel - cur).total_seconds() / 60
            ok = send(f"{x['anime']} - Episode {x['episode']} (Hindi Dub)",
                      f"Anime: {x['anime']}\n"
                      f"Episode: {x['episode']}\n"
                      f"Type: Hindi Dub\n"
                      f"Time: {fmt_day(rel.astimezone(PKT))}, {fmt_time(rel)}\n"
                      f"Platform: {x['platform']}\n"
                      f"Status: Releases in {dur_text(left)}"
                      + ("\n(Time based on its usual upload slot)" if x.get("source") == "expected" else ""),
                      priority=4 if m <= 60 else 3, tags="alarm_clock", click=link_of(x), delay=delay)
            if ok:
                state["sent"][k] = cur.isoformat()


# ------------------------- 3) Baqi platforms: release par OUT NOW -------------------------
def check_other_releases(schedule, state):
    cur = now()
    ahead = timedelta(hours=AHEAD_H)
    for x in schedule:
        rel = x["release"]
        if x.get("muse") or not rel:               # Muse ka OUT NOW asli YouTube upload se aata hai
            continue
        k = "out|" + x["key"]
        if k in state["sent"] or rel - cur > ahead:
            continue
        if cur - rel > timedelta(hours=RELEASE_GRACE_H):
            state["sent"][k] = cur.isoformat()
            continue
        delay = rel if rel - cur > timedelta(seconds=30) else None
        ok = send(f"{x['anime']} - Episode {x['episode']} is out (Hindi Dub)",
                  f"Anime: {x['anime']}\n"
                  f"Episode: {x['episode']}\n"
                  f"Type: Hindi Dub\n"
                  f"Time: {fmt_day(rel.astimezone(PKT))}, {fmt_time(rel)}\n"
                  f"Platform: {x['platform']}\n"
                  f"Status: OUT NOW - it can take a few minutes to show up on {x['platform']}.",
                  priority=4, tags="white_check_mark,tv", click=SCHEDULE, delay=delay)
        if ok:
            state["sent"][k] = cur.isoformat()


# ------------------------- 4) Muse: time guzar gaya, video nahi aaya -------------------------
def check_late(schedule, state):
    cur = now()
    for x in schedule:
        if not x.get("muse") or not x["release"] or x.get("source") == "expected":
            continue
        k = "late|" + x["key"]
        overdue = cur - x["release"]
        if k in state["sent"] or not (timedelta(hours=LATE_AFTER_H) <= overdue <= timedelta(hours=24)):
            continue
        if not find_upload(x, state):
            ok = send(f"Not uploaded yet: {x['anime']} - Episode {x['episode']}",
                 f"Anime: {x['anime']}\n"
                 f"Episode: {x['episode']}\n"
                 f"Scheduled: {fmt_day(x['release'].astimezone(PKT))}, {fmt_time(x['release'])}\n"
                 f"Status: {LATE_AFTER_H}+ hours late, no video found on Muse India yet.\n\n"
                 "It may be delayed. You will get an 'OUT NOW' alert when it is uploaded.",
                 priority=3, tags="hourglass", click=MUSE_VIDEOS)
            if not ok:
                continue
        state["sent"][k] = cur.isoformat()


# ------------------------- 5) Roz subah ki list -------------------------
def daily_report(schedule, state, schedule_error):
    cur = now()
    today = cur.astimezone(PKT).date()
    week_end = today + timedelta(days=6)
    parts = []

    def pk_date(x):
        return x["release"].astimezone(PKT).date() if x["release"] else x["date"]

    def line(x, with_day=False):
        day = f"{fmt_day(pk_date(x))}, " if with_day else ""
        done = " (already uploaded)" if find_upload(x, state) else ""
        return f"- {x['anime']} | Ep {x['episode']} | {day}{when_text(x)} | {x['platform']}{done}"

    todays = [x for x in schedule if pk_date(x) == today]
    rest = [x for x in schedule if today < pk_date(x) <= week_end]

    if schedule_error:
        parts.append(f"Note: schedule website problem ({schedule_error}).\n"
                     "List below is from Muse India's usual upload times only.")
    elif (hours_since(state["site"].get("at")) or 0) > 24:
        parts.append(f"Note: website list is from {round(hours_since(state['site']['at']))} hours ago "
                     "(website not opening). Times may have changed.")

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

    recent = []
    for v in state["videos"].values():
        if not is_hindi(v.get("title", "")) or not v.get("published"):
            continue
        pub = datetime.fromisoformat(v["published"].replace("Z", "+00:00"))
        if cur - pub <= timedelta(hours=24):
            info = parse_video_title(v["title"])
            recent.append((pub, f"- {info['anime']} | {ep_text(info) or 'video'} | {fmt_time(pub)}"))
    parts.append(f"UPLOADED ON MUSE IN LAST 24 HOURS - {len(recent)}")
    parts.append("\n".join(t for _, t in sorted(recent)) if recent else "- No new Hindi dub uploads")

    missing = [x for x in schedule if x.get("muse") and x["release"] and x.get("source") != "expected"
               and timedelta(hours=LATE_AFTER_H) <= cur - x["release"] <= timedelta(days=2)
               and not find_upload(x, state)]
    if missing:
        parts.append(f"SCHEDULED BUT NOT UPLOADED - {len(missing)}")
        parts.append("\n".join(line(x, True) for x in missing))

    names = []
    for x in todays:
        if x["anime"] not in names:
            names.append(x["anime"])
    all_names = {x["anime"] for x in todays + rest}
    shown = ", ".join(names[:2]) + (" ..." if len(names) > 2 else "")
    title = (f"Hindi Dub: Today {len(todays)}" + (f" ({shown})" if names else "") +
             f" | This week {len(todays) + len(rest)} eps, {len(all_names)} anime")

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

    upload_error, new_videos = "", []
    try:
        new_videos = check_uploads(state)
        print("New Hindi uploads:", len(new_videos))
        state["yt_fail_since"] = ""
    except Exception as e:
        upload_error = f"{type(e).__name__}: {e}"
        print("YouTube error:", upload_error)
        state["yt_fail_since"] = state["yt_fail_since"] or now().isoformat()

    schedule, schedule_error = build_schedule(state, fresh=manual)
    print("Schedule entries:", len(schedule), "|", schedule_error or "ok")
    for x in schedule:
        print("  ", x["source"], "|", x["platform"], "|", x["anime"], x["episode"], x["release"] or x["date"])

    alert_uploads(new_videos, schedule, state)
    if schedule:
        check_reminders(schedule, state)
        check_other_releases(schedule, state)
        check_late(schedule, state)

    if manual or (pk_now.hour >= DAILY_HOUR and state["daily"] != today):
        title, body = daily_report(schedule, state, schedule_error)
        if manual:
            title = "Manual check: " + title
            body += f"\n\nSystem OK. Checked at {fmt_time(now())}."
        parts = split_text(body)
        report_ok = True
        for i, part in enumerate(parts, 1):
            name = title if len(parts) == 1 else f"({i}/{len(parts)}) {title}"
            report_ok = send(name, part, priority=3, tags="calendar") and report_ok
        if report_ok and not manual:
            state["daily"] = today

    yt_h = hours_since(state["yt_fail_since"]) or 0
    if upload_error and yt_h >= YT_ALERT_H and state["problem"] != today:
        if send("Hindi Dub Monitor: Problem",
                f"Could not read the Muse India YouTube feed for {round(yt_h)} hours.\nError: {upload_error}\n\n"
                "Muse 'OUT NOW' alerts may be late. It keeps retrying by itself.",
                priority=4, tags="warning"):
            state["problem"] = today

    site = state["site"]
    site_h = hours_since(site.get("fail_since")) or 0
    if site_h >= SITE_ALERT_H and site.get("alerted") != today:
        if send("Hindi Dub Monitor: Schedule website problem",
                f"anilumi.in has not opened for {round(site_h)} hours.\nError: {site.get('error')}\n\n"
                "Alerts are running on the last saved list. New episodes or time changes may be missing.",
                priority=4, tags="warning", click=SCHEDULE):
            site["alerted"] = today

    save_state(state)
    if NTFY["error"]:                               # green tick na aaye jab message gaya hi nahi
        print(f"::error title=ntfy ko message nahi gaya::{NTFY['error']} | gaye: {NTFY['sent']}")
        raise SystemExit(1)
    print(f"::notice title=ntfy::{NTFY['sent']} message ntfy ko chale gaye")
    print("Monitor completed.")


if __name__ == "__main__":
    main()
