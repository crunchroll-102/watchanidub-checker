
import os
import json
import requests
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

CHANNEL_ID = "UCYYhAzgWuxPauRXdPpLAX3Q"
TOPIC = os.environ["NTFY_TOPIC"]
SERVER = os.getenv("NTFY_SERVER", "https://ntfy.sh").rstrip("/")
PKT = ZoneInfo("Asia/Karachi")
STATE_FILE = "muse_india_state.json"

RSS_URL = (
    "https://www.youtube.com/feeds/videos.xml?channel_id="
    + CHANNEL_ID
)

def now_pkt():
    return datetime.now(PKT)

def send(title, message):
    r = requests.post(
        f"{SERVER}/{TOPIC}",
        data=message.encode("utf-8"),
        headers={
            "Title": title,
            "Priority": "high",
            "Tags": "tv,bell"
        },
        timeout=30
    )
    r.raise_for_status()
    print("Notification sent:", title)

def load_state():
    if not os.path.exists(STATE_FILE):
        return {"videos": {}, "weekly_sent": ""}
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"videos": {}, "weekly_sent": ""}

def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)

def is_hindi_dub(title):
    t = title.lower()
    words = ("hindi dub", "hindi dubbed", "[hindi]")
    return any(word in t for word in words)

def get_videos():
    r = requests.get(RSS_URL, timeout=30)
    r.raise_for_status()
    root = ET.fromstring(r.text)

    ns = {
        "atom": "http://www.w3.org/2005/Atom",
        "yt": "http://www.youtube.com/xml/schemas/2015"
    }

    videos = []
    for entry in root.findall("atom:entry", ns):
        title = entry.findtext("atom:title", namespaces=ns) or ""
        video_id = entry.findtext("yt:videoId", namespaces=ns)
        published = entry.findtext("atom:published", namespaces=ns)

        if not video_id or not published or not is_hindi_dub(title):
            continue

        dt = datetime.fromisoformat(published.replace("Z", "+00:00"))
        videos.append({
            "id": video_id,
            "title": title,
            "published": dt.isoformat(),
            "link": f"https://www.youtube.com/watch?v={video_id}"
        })

    return videos

def main():
    state = load_state()
    videos = get_videos()
    known = state.setdefault("videos", {})

    # Manual GitHub Actions run: send a test notification.
    if os.getenv("GITHUB_EVENT_NAME") == "workflow_dispatch":
        send(
            "Muse India Monitor Test",
            "Test successful! Muse India monitor ntfy se connected hai.\n"
            "Pakistan Time: " + now_pkt().strftime("%d-%m-%Y %I:%M %p PKT")
        )

    # Notify only once for each newly detected Hindi-dub video.
    for video in videos:
        if video["id"] in known:
            continue

        published = datetime.fromisoformat(video["published"]).astimezone(PKT)
        send(
            "Muse India: New Hindi Dub Upload",
            video["title"] + "\n"
            + "Pakistan Time: " + published.strftime("%d-%m-%Y, %I:%M %p PKT") + "\n"
            + video["link"]
        )
        known[video["id"]] = video

    # Keep only the latest 100 detected videos.
    ordered = sorted(
        known.items(),
        key=lambda item: item[1]["published"],
        reverse=True
    )
    state["videos"] = dict(ordered[:100])

    # Monday weekly report: videos detected during the last 7 days.
    if os.getenv("WEEKLY_DIGEST", "false").lower() == "true":
        week_key = now_pkt().strftime("%G-W%V")

        if state.get("weekly_sent") != week_key:
            cutoff = now_pkt() - timedelta(days=7)
            recent = []

            for video in state["videos"].values():
                dt = datetime.fromisoformat(video["published"]).astimezone(PKT)
                if dt >= cutoff:
                    recent.append(video)

            if recent:
                lines = [
                    "Muse India Hindi-dub uploads detected in the last 7 days:"
                ]
                for video in recent:
                    lines.append("- " + video["title"] + "\n" + video["link"])
                message = "\n\n".join(lines)
            else:
                message = (
                    "Pichhle 7 din mein RSS par koi matching Hindi-dub "
                    "upload detect nahi hua."
                )

            send("Muse India: Weekly Report", message)
            state["weekly_sent"] = week_key

    save_state(state)
    print("Monitor complete. Matching videos:", len(videos))

if __name__ == "__main__":
    main()
