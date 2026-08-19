import random
import requests
from bs4 import BeautifulSoup


HAS_PREVIEW = True
SOURCE = "BBC News"


def run():
    url = "https://www.bbc.com/news"

    response = requests.get(
        url,
        headers={"User-Agent": "Mozilla/5.0"},
       # timeout=15
    )

    response.raise_for_status()

    soup = BeautifulSoup(
        response.text,
        "html.parser"
    )

    articles = []

    for item in soup.select("main a"):
        title = item.get_text(strip=True)
        link = item.get("href")

        if not title or not link:
            continue

        if link.startswith("/"):
            link = "https://www.bbc.com" + link

        img = item.find("img")
        description = item.find("p")

        articles.append({
            "title": title,
            "link": link,
            "description": (
                description.get_text(" ", strip=True)
                if description
                else ""
            ),
            "image": (
                img.get("src")
                if img
                else "https://i.ibb.co/gM4K34L5/images.png"
            )
        })

    articles = list({
        article["link"]: article
        for article in articles
    }.values())

    selected = random.sample(
        articles,
        min(15, len(articles))
    )

    value = []
    images = []

    for article in selected:
        value.append({
            "title": article["title"],
            "link": article["link"],
            "description": article["description"]
        })

        images.append({
            "link": article["link"],
            "image": article["image"],
            "title": article["title"]
        })

    return {
        "value": {
            "articles": value
        },
        "optional": {
            "preview": HAS_PREVIEW,
            "source": SOURCE,
            "images": images
        }
    }
    
    
'''if __name__ == "__main__":
    print(run())'''