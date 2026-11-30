
import os
import re
import json
import requests
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from bs4 import BeautifulSoup

TOPIC = os.environ["NTFY_TOPIC"]
SERVER = os.getenv("NTFY_SERVER", "https://ntfy.sh").rstrip("/")
PKT = ZoneInfo("Asia/Karachi")
IST = ZoneInfo("Asia/Kolkata")

CHANNEL_ID = "UCYYhAzgWuxPauRXdPpLAX3Q"
RSS = f"https://www.youtube.com/feeds/videos.xml?channel_id={CHANNEL_ID}"
SCHEDULE = "https://anilumi.in/dub-schedule"
STATE_FILE = "muse_india_state.json"

def now():
    return datetime.now(timezone.utc)

def send(title, message):
    r = requests.post(
        f"{SERVER}/{TOPIC}",
        data=message.encode("utf-8"),
        headers={"Title": title, "Priority": "high", "Tags": "tv,bell"},
        timeout=30
    )
    r.raise_for_status()
    print("Notification sent:", title)

def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {
            "videos": [],
            "reminders": [],
            "daily": "",
            "weekly": ""
        }

def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)

def get_schedule():
    r = requests.get(SCHEDULE, timeout=30)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")

    results = []

    for tr in soup.select("tr"):
        text = tr.get_text(" ", strip=True)
        low = text.lower()

        if "muse india" not in low or "hindi dub" not in low:
            continue

        links = tr.find_all("a")
        anime = links[0].get_text(" ", strip=True) if links else ""

        if not anime:
            continue

        ep = re.search(
            r"Ep(?:isode)?\s*(\d+)\s*[·•]\s*"
            r"(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)\s+"
            r"(\d{1,2}\s+[A-Za-z]{3})",
            text,
            re.I
        )

        if not ep:
            continue

        episode = ep.group(1)
        date_text = ep.group(2)

        try:
            date = datetime.strptime(
                date_text + " " + str(now().year),
                "%d %b %Y"
            ).date()
        except ValueError:
            continue

        today = now().date()
        if date < today - timedelta(days=2):
            date = date.replace(year=date.year + 1)

        # Exact time is optional; never invent it.
        time_match = re.search(
            r"(\d{1,2})(?::(\d{2}))?\s*"
            r"(a\.m\.|p\.m\.)\s*IST",
            text,
            re.I
        )

        release = None
        if time_match:
            hour = int(time_match.group(1))
            minute = int(time_match.group(2) or 0)
            meridian = time_match.group(3).lower()

            if meridian.startswith("p") and hour != 12:
                hour += 12
            if meridian.startswith("a") and hour == 12:
                hour = 0

            release = datetime(
                date.year, date.month, date.day,
                hour, minute, tzinfo=IST
            ).astimezone(timezone.utc)

        results.append({
            "key": f"{anime}-E{episode}-{date.isoformat()}",
            "anime": anime,
            "episode": episode,
            "date": date.isoformat(),
            "release": release.isoformat() if release else None
        })

    return results

def daily_report(schedule):
    today = now().date()
    end = today + timedelta(days=7)
    items = []

    for x in schedule:
        d = datetime.fromisoformat(x["date"]).date()
        if today <= d <= end:
            if x["release"]:
                dt = datetime.fromisoformat(x["release"]).astimezone(PKT)
                time_text = dt.strftime("%d %b, %I:%M %p PKT")
            else:
                time_text = "Exact release time not announced"

            items.append(
                f'{x["anime"]} — Episode {x["episode"]}\n'
                f'{d.strftime("%d %b %Y")} | {time_text}'
            )

    if not items:
        return "Agle 7 din ka confirmed Muse India Hindi schedule nahi mila."

    return "Upcoming Muse India Hindi episodes (next 7 days):\n\n" + "\n\n".join(items)

def weekly_report(schedule):
    today = now().date()
    end = today + timedelta(days=14)
    items = []

    for x in schedule:
        d = datetime.fromisoformat(x["date"]).date()
        if today <= d <= end:
            items.append(
                f'{x["anime"]} — Episode {x["episode"]} — {d:%d %b %Y}'
            )

    if not items:
        return "Agley 14 din ka confirmed Muse India Hindi schedule nahi mila."

    return "Weekly Muse India Hindi upcoming report:\n\n" + "\n".join(items)

def check_reminders(schedule, state):
    sent = set(state["reminders"])
    current = now()

    for x in schedule:
        if not x["release"]:
            continue

        release = datetime.fromisoformat(x["release"])
        reminder = release - timedelta(hours=1)

        if x["key"] in sent:
            continue

        if timedelta(0) <= current - reminder <= timedelta(minutes=30):
            local = release.astimezone(PKT)
            send(
                "Muse India: Episode in 1 Hour",
                f'{x["anime"]} — Episode {x["episode"]}\n'
                f'Release: {local:%d-%m-%Y %I:%M %p PKT}'
            )
            sent.add(x["key"])

    state["reminders"] = list(sent)

def check_uploads(schedule, state):
    r = requests.get(RSS, timeout=30)
    r.raise_for_status()
    root = ET.fromstring(r.text)

    ns = {
        "atom": "http://www.w3.org/2005/Atom",
        "yt": "http://www.youtube.com/xml/schemas/2015"
    }

    entries = root.findall("atom:entry", ns)
    old = set(state["videos"])
    current_ids = []

    names = [x["anime"].lower() for x in schedule]

    for entry in entries:
        title = entry.findtext("atom:title", namespaces=ns) or ""
        video_id = entry.findtext("yt:videoId", namespaces=ns)
        published = entry.findtext("atom:published", namespaces=ns)

        if not video_id:
            continue

        current_ids.append(video_id)

        if video_id in old:
            continue

        # Only alert for titles matching a scheduled Muse India anime.
        match = next((name for name in names if name in title.lower()), None)

        if match and published:
            dt = datetime.fromisoformat(published.replace("Z", "+00:00"))

            if now() - dt <= timedelta(hours=1):
                send(
                    "Muse India: New Episode Uploaded",
                    f"{title}\n"
                    f"Pakistan Time: {dt.astimezone(PKT):%d-%m-%Y %I:%M %p PKT}\n"
                    f"https://www.youtube.com/watch?v={video_id}"
                )

    # First run seeds existing videos; old uploads won't trigger alerts.
    state["videos"] = list(dict.fromkeys(current_ids + state["videos"]))[:100]

def main():
    state = load_state()
    schedule = get_schedule()

    event = os.getenv("GITHUB_EVENT_NAME", "")
    mode = os.getenv("REPORT_MODE", "none")
    today = now().astimezone(PKT).date().isoformat()
    week = now().astimezone(PKT).strftime("%G-W%V")

    if event == "workflow_dispatch":
        send(
            "Muse India Monitor Test",
            "Test successful! Muse India monitor ntfy se connected hai.\n"
            + now().astimezone(PKT).strftime("%d-%m-%Y %I:%M %p PKT")
        )

    if mode == "daily" and state["daily"] != today:
        send("Muse India: Daily Upcoming Report", daily_report(schedule))
        state["daily"] = today

    if mode == "weekly" and state["weekly"] != week:
        send("Muse India: Weekly Upcoming Report", weekly_report(schedule))
        state["weekly"] = week

    check_reminders(schedule, state)
    check_uploads(schedule, state)

    save_state(state)
    print("Monitor completed. Schedule entries:", len(schedule))

if __name__ == "__main__":
    main()
