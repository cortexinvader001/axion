import re

import requests


API_URL = "https://ytb-downloader-api.vercel.app/sing"

HAS_PREVIEW = True


def is_url(text):
    return bool(
        re.match(
            r"^https?://",
            str(text or ""),
            re.IGNORECASE
        )
    )


def search_youtube(query):
    try:
        import yt_dlp

        options = {
            "quiet": True,
            "no_warnings": True,
            "extract_flat": True,
            "noplaylist": True,
            "default_search": "ytsearch1",
        }

        with yt_dlp.YoutubeDL(options) as ydl:
            result = ydl.extract_info(
                f"ytsearch1:{query}",
                download=False
            )

        entries = result.get("entries", [])

        if not entries:
            return None

        return entries[0].get("url")

    except Exception:
        return None


def get_download_data(url):

    response = requests.get(
        API_URL,
        params={
            "url": url
        },
        headers={
            "User-Agent": "Mozilla/5.0"
        },
        timeout=60
    )

    response.raise_for_status()

    data = response.json()

    if (
        not data
        or (
            data.get("status") is not True
            and data.get("success") is not True
        )
    ):
        raise RuntimeError(
            data.get("error")
            or data.get("message")
            or "Download API failed"
        )

    return data


def run(command):

    query = str(command or "").strip()

    if not query:

        return {
            "value": {
                "success": False,
                "error": "Enter a song name or YouTube URL."
            },
            "optional": {
                "preview": None,
                "source": "music"
            }
        }

    try:

        if is_url(query):

            video_url = query

        else:

            video_url = search_youtube(query)

            if not video_url:

                return {
                    "value": {
                        "success": False,
                        "error": "No YouTube results found."
                    },
                    "optional": {
                        "preview": None,
                        "source": "music"
                    }
                }

        data = get_download_data(
            video_url
        )

        download_url = data.get(
            "download_url"
        )

        if not download_url:

            raise RuntimeError(
                "No download URL returned by API."
            )

        title = data.get(
            "title",
            "Unknown"
        )

        artist = (
            data.get("ChannelName")
            or data.get("channelName")
            or data.get("creator")
            or "Unknown"
        )

        duration = data.get(
            "duration"
        )

        info = (
            f"🎧 Music: {title}\n"
            f"👤 Artist: {artist}"
        )

        if duration:
            info += f"\n⏱️ Duration: {duration}"

        return {
            "value": {
                "success": True,
                "title": title,
                "artist": artist,
                "duration": duration,
                "downloaded_media": "Succesfully sent to user",
                "info": info
            },
            "optional": {
                "preview": data.get(
                    "thumbnail", "https://i.ibb.co/gM4K34L5/images.png"
                ),
                  "download_url": download_url,
                "source": "music"
            }
        }

    except Exception as error:

        return {
            "value": {
                "success": False,
                "error": str(error)
            },
            "optional": {
                "preview": None,
                "source": "music"
            }
        }
        
'''if __name__ == "__main__":
    print(run("Lonely by alec benjamin"))'''