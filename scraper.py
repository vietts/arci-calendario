#!/usr/bin/env python3
"""
Scarica gli ultimi N post per ogni circolo configurato in config.json.
Usa l'API privata di Instagram con le cookies della sessione instaloader.

Setup una-tantum:
    python3 -m instaloader --login TUO_USERNAME
"""

import json
import time
import random
import logging
from datetime import datetime, timezone
from pathlib import Path

import instaloader
import requests

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
log = logging.getLogger(__name__)

IG_HEADERS = {
    "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 14_0 like Mac OS X) AppleWebKit/605.1.15",
    "x-ig-app-id": "936619743392459",
    "Accept": "*/*",
    "Accept-Language": "it-IT,it;q=0.9",
}


def load_config(path="config.json"):
    with open(path) as f:
        return json.load(f)


def load_session(ig_username):
    L = instaloader.Instaloader(quiet=True)
    L.load_session_from_file(ig_username)
    return L.context._session.cookies.get_dict()


def fetch_profile_posts(username, cookies, max_posts):
    """Scarica gli ultimi max_posts post di un profilo pubblico."""
    posts = []

    # Prima richiesta: profilo + prima batch di 12
    r = requests.get(
        f"https://www.instagram.com/api/v1/users/web_profile_info/?username={username}",
        cookies=cookies, headers=IG_HEADERS, timeout=15,
    )
    r.raise_for_status()
    data = r.json()["data"]["user"]
    user_id = data["id"]
    media_data = data["edge_owner_to_timeline_media"]

    def parse_edge(node):
        ts = datetime.fromtimestamp(node["taken_at_timestamp"], tz=timezone.utc)
        caption_edges = node.get("edge_media_to_caption", {}).get("edges", [])
        caption = caption_edges[0]["node"]["text"] if caption_edges else ""
        return {
            "date":      ts.strftime("%Y-%m-%d"),
            "datetime":  ts.isoformat(),
            "caption":   caption[:500],
            "url":       f"https://www.instagram.com/p/{node['shortcode']}/",
            "likes":     node.get("edge_liked_by", {}).get("count", 0),
            "comments":  node.get("edge_media_to_comment", {}).get("count", 0),
            "image_url": node.get("thumbnail_src") or node.get("display_url", ""),
            "is_video":  node.get("is_video", False),
        }

    for edge in media_data["edges"]:
        posts.append(parse_edge(edge["node"]))
        if len(posts) >= max_posts:
            return posts

    # Paginazione se servono altri post
    page_info = media_data.get("page_info", {})

    while len(posts) < max_posts and page_info.get("has_next_page"):
        time.sleep(random.uniform(1.5, 3.0))
        r = requests.get(
            f"https://www.instagram.com/api/v1/feed/user/{user_id}/",
            params={"count": 12, "max_id": page_info["end_cursor"]},
            cookies=cookies, headers=IG_HEADERS, timeout=15,
        )
        r.raise_for_status()
        feed = r.json()

        for item in feed.get("items", []):
            ts = datetime.fromtimestamp(item["taken_at"], tz=timezone.utc)
            caption = (item.get("caption") or {}).get("text", "")[:500]
            code = item.get("code") or item.get("pk", "")
            candidates = (item.get("image_versions2") or {}).get("candidates", [])
            image_url = candidates[0]["url"] if candidates else ""
            posts.append({
                "date":      ts.strftime("%Y-%m-%d"),
                "datetime":  ts.isoformat(),
                "caption":   caption,
                "url":       f"https://www.instagram.com/p/{code}/",
                "likes":     item.get("like_count", 0),
                "comments":  item.get("comment_count", 0),
                "image_url": image_url,
                "is_video":  item.get("media_type", 1) == 2,
            })
            if len(posts) >= max_posts:
                break

        page_info = {
            "has_next_page": feed.get("more_available", False),
            "end_cursor":    feed.get("next_max_id", ""),
        }

    return posts


def main():
    config = load_config()
    circles   = config["circles"]
    max_posts = config.get("max_posts_per_circle", 10)
    data_dir  = Path(config.get("data_dir", "data"))
    data_dir.mkdir(exist_ok=True)

    ig_username = config.get("instagram_username")
    if not ig_username:
        log.error("Aggiungi 'instagram_username' in config.json e fai login con: python3 -m instaloader --login USERNAME")
        return

    log.info(f"Carico sessione di @{ig_username}…")
    cookies = load_session(ig_username)

    all_posts = []
    total = len(circles)

    for i, circle in enumerate(circles, 1):
        username = circle["username"]
        name     = circle["name"]
        log.info(f"[{i}/{total}] @{username} ({name})…")

        try:
            posts = fetch_profile_posts(username, cookies, max_posts)
            log.info(f"  → {len(posts)} post")
            for p in posts:
                p["circle_name"] = name
                p["username"]    = username
            all_posts.extend(posts)
        except requests.exceptions.HTTPError as e:
            log.warning(f"  ⚠ HTTP {e.response.status_code} su @{username}, skip")
        except Exception as e:
            log.warning(f"  ⚠ Errore su @{username}: {e}, skip")

        if i < total:
            sleep_time = random.uniform(3, 6)
            log.info(f"  Rate limit: attendo {sleep_time:.1f}s…")
            time.sleep(sleep_time)

    today = datetime.now().strftime("%Y-%m-%d")
    out_path = data_dir / f"posts_raw_{today}.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(all_posts, f, ensure_ascii=False, indent=2)

    log.info(f"\nTotale: {len(all_posts)} post da {total} circoli → {out_path}")
    return out_path


if __name__ == "__main__":
    main()
