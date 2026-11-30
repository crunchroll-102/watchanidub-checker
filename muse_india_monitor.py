
import os
import requests
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

CHANNEL_ID = "UCYYhAzgWuxPauRXdPpLAX3Q"
NTFY_TOPIC = os.environ["NTFY_TOPIC"]
NTFY_SERVER = os.getenv("NTFY_SERVER", "https://ntfy.sh").rstrip("/")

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

def main():
    response = requests.get(RSS_URL, timeout=30)
    response.raise_for_status()

    root = ET.fromstring(response.text)
    ns = {
        "atom": "http://www.w3.org/2005/Atom",
        "yt": "http://www.youtube.com/xml/schemas/2015"
    }

    entries = root.findall("atom:entry", ns)

    if not entries:
        notify("Muse India Monitor", "Feed mein abhi koi nayi video nahi.")
        return

    for entry in entries:
        title = entry.findtext("atom:title", namespaces=ns)
        video_id = entry.findtext("yt:videoId", namespaces=ns)
        published = entry.findtext("atom:published", namespaces=ns)

        link = f"https://www.youtube.com/watch?v={video_id}"

        notify(
            "Muse India: New upload",
            f"{title}\nPublished: {published}\n{link}"
        )

if __name__ == "__main__":
    main()
