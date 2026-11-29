"""
Hindi dub anime alerts -> ntfy
Source: https://anilumi.in/hindi-dub/this-week  (no AI, no Google News)

Roz 1 baar chalta hai:
  1. Aaj + agle 24 ghante ke Hindi episodes ki list (digest) bhejta hai
  2. Har episode ka alert uske time pe schedule kar deta hai (ntfy "delay")
Agar page se kuch nahi mila to "script broke" ka alert bhejta hai (silent fail nahi).
"""

import os
import re
import sys
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

URL = "https://anilumi.in/hindi-dub/this-week"
NTFY_SERVER = os.environ.get("NTFY_SERVER", "https://ntfy.sh").rstrip("/")
NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "").strip()
# Comma separated keywords, e.g. "re:zero,apothecary,naruto". Khali = sab shows
SHOWS = [s.strip().lower() for s in os.environ.get("SHOWS", "").split(",") if s.strip()]
# Episode se kitne minute pehle alert chahiye
REMIND_BEFORE_MIN = int(os.environ.get("REMIND_BEFORE_MIN", "0"))

IST = ZoneInfo("Asia/Kolkata")
PKT = ZoneInfo("Asia/Karachi")

DAYS = "Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday"
MONTHS = ["January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December"]
DAY_RE = re.compile(rf"^({DAYS})\s+(\d{{1,2}})\s+({'|'.join(MONTHS)})$")
EP_RE = re.compile(r"^Episode\s+(\d+)\s*·\s*(.+?)\s*·\s*(.+)$")
TIME_RE = re.compile(r"(\d{1,2}):(\d{2})\s*(am|pm)", re.I)


def fetch_page():
    r = requests.get(URL, timeout=30, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
        "Accept-Language": "en-US,en;q=0.9",
    })
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    lines = [ln.strip() for ln in soup.get_text("\n").split("\n") if ln.strip()]
    flat = re.sub(r"\s+", " ", soup.get_text(" ")).strip()
    title = soup.title.get_text(strip=True) if soup.title else "(no title)"
    print(f"HTTP {r.status_code} | {len(r.text)} bytes | page title: {title}")
    print("Text sample:", flat[:400])
    return lines, flat, title


FAQ_RE = re.compile(
    rf"([^;?]+?) episode (\d+) \((.+?), ({DAYS}) (\d{{1,2}}) ({'|'.join(MONTHS)})"
    r"(?:, (\d{1,2}):(\d{2}) ?(am|pm) IST)?\)",
    re.I,
)


def parse_faq(flat, now):
    """Backup parser: page ke FAQ wale paragraph se episodes nikalta hai."""
    out = []
    for m in FAQ_RE.finditer(flat):
        day, month = int(m.group(5)), MONTHS.index(m.group(6).capitalize()) + 1
        year = guess_year(day, month, now)
        when = None
        if m.group(7):
            h = (int(m.group(7)) % 12) + (12 if m.group(9).lower() == "pm" else 0)
            when = datetime(year, month, day, h, int(m.group(8)), tzinfo=IST)
        out.append({
            "title": m.group(1).strip(),
            "ep": int(m.group(2)),
            "platform": m.group(3).strip(),
            "when": when,
            "date": datetime(year, month, day, tzinfo=IST).date(),
        })
    return out


def guess_year(day, month_idx, now):
    # Dec -> Jan rollover handle karta hai
    best = None
    for y in (now.year - 1, now.year, now.year + 1):
        d = datetime(y, month_idx, day, tzinfo=IST)
        if best is None or abs((d - now).days) < abs((best - now).days):
            best = d
    return best.year


def parse(lines, now):
    try:
        start = lines.index("Day by day")
    except ValueError:
        start = 0
    end = next((i for i, l in enumerate(lines) if l.startswith("This week by platform")), len(lines))
    section = lines[start:end]

    episodes, cur_date = [], None
    for i, line in enumerate(section):
        m = DAY_RE.match(line)
        if m:
            day, month = int(m.group(2)), MONTHS.index(m.group(3)) + 1
            cur_date = (guess_year(day, month, now), month, day)
            continue
        e = EP_RE.match(line)
        if e and cur_date and i > 0:
            title = section[i - 1]
            platform = re.sub(r"\s*FREE$", "", e.group(3)).strip()
            t = TIME_RE.search(e.group(2))
            when = None
            if t:
                h, mnt, ap = int(t.group(1)), int(t.group(2)), t.group(3).lower()
                h = (h % 12) + (12 if ap == "pm" else 0)
                when = datetime(*cur_date, h, mnt, tzinfo=IST)
            episodes.append({
                "title": title,
                "ep": int(e.group(1)),
                "platform": platform,
                "when": when,  # None = time not given
                "date": datetime(*cur_date, tzinfo=IST).date(),
            })
    return episodes


def wanted(ep):
    return not SHOWS or any(k in ep["title"].lower() for k in SHOWS)


def pkt_str(dt):
    return dt.astimezone(PKT).strftime("%a %d %b, %I:%M %p PKT").replace(" 0", " ")


def send(title, message, delay_ts=None, tags=None, click=URL):
    payload = {"topic": NTFY_TOPIC, "title": title, "message": message, "click": click}
    if tags:
        payload["tags"] = tags
    if delay_ts:
        payload["delay"] = str(int(delay_ts))
    r = requests.post(NTFY_SERVER, json=payload, timeout=30)
    r.raise_for_status()


def main():
    if not NTFY_TOPIC:
        sys.exit("NTFY_TOPIC set nahi hai")

    now = datetime.now(IST)
    try:
        lines, flat, page_title = fetch_page()
    except Exception as ex:
        send("Hindi dub alerts: error", f"Page fetch fail hua: {ex}", tags=["warning"])
        raise

    episodes = parse(lines, now)
    print("Day-by-day parser:", len(episodes))
    if not episodes:
        episodes = parse_faq(flat, now)
        print("FAQ parser:", len(episodes))

    if not episodes:
        send("Hindi dub alerts: kuch nahi mila",
             f"0 episodes parse hue. Page title: {page_title}\n"
             "Actions log ka screenshot bhejein.",
             tags=["warning"])
        sys.exit(1)

    window_end = now + timedelta(hours=24)
    today = [e for e in episodes if wanted(e) and (
        (e["when"] and now <= e["when"] < window_end) or
        (not e["when"] and e["date"] == now.date())
    )]
    today.sort(key=lambda e: e["when"] or datetime.combine(e["date"], datetime.max.time(), IST))

    print(f"Parsed {len(episodes)} episodes, {len(today)} in next 24h")

    # 1) Digest
    if today:
        lines = []
        for e in today:
            t = pkt_str(e["when"]) if e["when"] else "time nahi diya"
            lines.append(f"• {e['title']} Ep {e['ep']}\n  {t} · {e['platform']}")
        send(f"Aaj ke Hindi dub episodes ({len(today)})", "\n".join(lines), tags=["tv"])
    else:
        send("Aaj koi Hindi dub episode nahi", "Agle 24 ghante mein aap ki list ka koi episode nahi.",
             tags=["zzz"])

    # 2) Har episode ka scheduled alert
    for e in today:
        if not e["when"]:
            continue
        fire = e["when"] - timedelta(minutes=REMIND_BEFORE_MIN)
        if fire <= now + timedelta(seconds=30):
            continue
        send(f"{e['title']} Ep {e['ep']} (Hindi)",
             f"{pkt_str(e['when'])} pe {e['platform']} pe aa raha hai",
             delay_ts=fire.timestamp(), tags=["bell"])
        print("Scheduled:", e["title"], e["ep"], pkt_str(fire))


if __name__ == "__main__":
    main()
