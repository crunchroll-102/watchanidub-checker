
import os
import requests
import xml.etree.ElementTree as ET
from datetime import datetime
from zoneinfo import ZoneInfo

CHANNEL_ID = "UCYYhAzgWuxPauRXdPpLAX3Q"
NTFY_TOPIC = os.environ["NTFY_TOPIC"]
NTFY_SERVER = os.getenv(
    "NTFY_SERVER", "https://ntfy.sh"
).rstrip("/")

PKT = ZoneInfo("Asia/Karachi")

RSS_URL = (
    "https://www.youtube.com/feeds/videos.xml?channel_id="
    + CHANNEL_ID
)

def notify(title, message):
    response = requests.post(
        f"{NTFY_SERVER}/{NTFY_TOPIC}",
        data=message.encode("utf-8"),
        headers={
            "Title": title,
            "Priority": "high",
            "Tags": "tv,bell"
        },
        timeout=30
    )
    response.raise_for_status()

def pakistan_time(published):
    dt = datetime.fromisoformat(
        published.replace("Z", "+00:00")
    )
    return dt.astimezone(PKT).strftime(
        "%d-%m-%Y, %I:%M %p PKT"
    )

def main():
    response = requests.get(RSS_URL, timeout=30)
    response.raise_for_status()

    root = ET.fromstring(response.text)

    ns = {
        "atom": "http://www.w3.org/2005/Atom",
        "yt": "http://www.youtube.com/xml/schemas/2015"
    }

    entries = root.findall("atom:entry", ns)
    sent = 0

    for entry in entries:
        title = entry.findtext(
            "atom:title", namespaces=ns
        ) or ""

        # Sirf Hindi Dub uploads
        if "[Hindi Dub]" not in title.lower():
            continue

        video_id = entry.findtext(
            "yt:videoId", namespaces=ns
        )
        published = entry.findtext(
            "atom:published", namespaces=ns
        )

        if not video_id or not published:
            continue

        link = f"https://www.youtube.com/watch?v={video_id}"
        local_time = pakistan_time(published)

        notify(
            "Muse India: New Hindi Dub Upload",
            f"{title}\n"
            f"Pakistan Time: {local_time}\n"
            f"Watch: {link}"
        )

        sent += 1

    print(f"Hindi Dub uploads found: {sent}")

if __name__ == "__main__":
    main()
