import csv
import os
import sys
import time
import requests
from collections import deque

import config


# ============================================================
# CONFIG
# ============================================================

API_URL = "https://en.wikipedia.org/w/api.php"

ROOT_TITLES = config.TOPICS

START_ID = config.START_ID
TARGET_ARTICLES = config.MAX_ARTICLES

OUTPUT_DIR = str(config.DATA_DIR)
OUTPUT_FILE = str(config.ARTICLES_CSV)

WIKI_BASE = "https://en.wikipedia.org"

HEADERS = {
    "User-Agent": (
        "WikipediaToSciWikiCollector/1.0 "
        "(IIIT Hyderabad student project)"
    )
}


# ============================================================
# SESSION
# ============================================================

session = requests.Session()
session.headers.update(HEADERS)


# ============================================================
# API REQUEST WITH RETRY
# ============================================================

def api_request(params):

    for attempt in range(5):

        try:

            response = session.get(
                API_URL,
                params=params,
                timeout=30
            )

            # Wikipedia rate limit
            if response.status_code == 429:

                wait_time = 5 * (attempt + 1)

                print(
                    f"    Rate limited. "
                    f"Waiting {wait_time} seconds..."
                )

                time.sleep(wait_time)

                continue

            response.raise_for_status()

            return response.json()

        except requests.RequestException as e:

            print(
                f"    Request failed: {e}"
            )

            if attempt < 4:

                wait_time = 3 * (attempt + 1)

                print(
                    f"    Retrying in "
                    f"{wait_time} seconds..."
                )

                time.sleep(wait_time)

            else:

                print(
                    "    Giving up on this request."
                )

    return None


# ============================================================
# GET LINKS FROM A WIKIPEDIA PAGE
# ============================================================

def get_links(page_title):

    params = {
        "action": "parse",
        "page": page_title,
        "prop": "links",
        "format": "json",
        "formatversion": "2"
    }

    data = api_request(params)

    if data is None:
        return []

    if "error" in data:

        print(
            "    API error:",
            data["error"]
        )

        return []

    return data.get(
        "parse",
        {}
    ).get(
        "links",
        []
    )


# ============================================================
# GET ARTICLE TEXT
# ============================================================

def get_page_info(page_title):

    params = {
        "action": "query",
        "prop": "extracts",
        "exintro": "1",
        "explaintext": "1",
        "titles": page_title,
        "format": "json",
        "formatversion": "2"
    }

    data = api_request(params)

    if data is None:
        return None

    pages = data.get(
        "query",
        {}
    ).get(
        "pages",
        []
    )

    if not pages:
        return None

    return pages[0]


# ============================================================
# CHECK IF PAGE IS A REAL ARTICLE
# ============================================================

def is_good_article(page_title):

    # Pages we definitely don't want
    ignored_pages = {"Main Page"} | set(ROOT_TITLES)

    if page_title in ignored_pages:
        return False

    page = get_page_info(page_title)

    if page is None:
        return False

    # Page does not exist
    if page.get("missing"):
        return False

    text = page.get(
        "extract",
        ""
    ).strip()

    # Require meaningful textual content
    if len(text) < 150:
        return False

    return True


# ============================================================
# CREATE WIKIPEDIA URL
# ============================================================

def make_wikipedia_url(title):

    return (
        WIKI_BASE
        + "/wiki/"
        + title.replace(" ", "_")
    )


# ============================================================
# LOAD EXISTING ARTICLES (to avoid duplicates across runs)
# ============================================================

VISITED_FILE = os.path.join(OUTPUT_DIR, "visited_pages.txt")


def load_existing_titles():
    """Read titles already in articles.csv so we never collect them again."""
    existing = set()
    if os.path.exists(OUTPUT_FILE):
        with open(OUTPUT_FILE, "r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                existing.add(row["english_title"])
    print(f"Already collected: {len(existing)} articles")
    return existing


def load_visited_pages():
    """Load previously visited BFS pages so we don't re-explore them."""
    visited = set()
    if os.path.exists(VISITED_FILE):
        with open(VISITED_FILE, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    visited.add(line)
    if visited:
        print(f"Resuming BFS: {len(visited)} pages already explored")
    return visited


def save_visited_pages(visited):
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    with open(VISITED_FILE, "w", encoding="utf-8") as f:
        for page in sorted(visited):
            f.write(page + "\n")


# ============================================================
# SAVE CSV
# ============================================================

def save_articles(articles):

    os.makedirs(
        OUTPUT_DIR,
        exist_ok=True
    )

    # Read existing rows to preserve them
    existing_rows = []
    if os.path.exists(OUTPUT_FILE):
        with open(OUTPUT_FILE, "r", encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            existing_rows = list(reader)

    # Remove any rows whose IDs fall in the current range
    # (they'll be replaced by the new collection)
    current_range = set(
        range(START_ID, START_ID + len(articles))
    )
    kept_rows = [
        r for r in existing_rows
        if int(r["article_id"]) not in current_range
    ]

    with open(
        OUTPUT_FILE,
        "w",
        newline="",
        encoding="utf-8"
    ) as file:

        writer = csv.writer(file)

        writer.writerow([
            "article_id",
            "english_title",
            "wikipedia_url",
            "translation_status",
            "upload_status"
        ])

        # Write back old articles
        for row in kept_rows:
            writer.writerow([
                row["article_id"],
                row["english_title"],
                row["wikipedia_url"],
                row.get("translation_status", "pending"),
                row.get("upload_status", "pending")
            ])

        # Append new articles
        for index, title in enumerate(articles):

            article_id = START_ID + index

            writer.writerow([
                article_id,
                title,
                make_wikipedia_url(title),
                "pending",
                "pending"
            ])


# ============================================================
# COLLECT ARTICLES
# ============================================================

def collect_articles():

    print("=" * 60)
    print("WIKIPEDIA SCIENTIFIC ARTICLE COLLECTOR")
    print("=" * 60)

    already_collected = load_existing_titles()

    visited_pages = load_visited_pages()

    # Only queue topics that haven't been fully explored yet
    queue = deque(t for t in ROOT_TITLES if t not in visited_pages)

    selected_articles = []
    selected_set = set(already_collected)

    # Pages that are clearly list/index pages.
    # We can explore them but don't count them
    # as final articles.
    list_words = (
        "list of ",
        "lists of ",
        "outline of "
    )

    while queue and len(selected_articles) < TARGET_ARTICLES:

        current_page = queue.popleft()

        if current_page in visited_pages:
            continue

        visited_pages.add(current_page)

        print()
        print("-" * 60)
        print(
            f"Exploring: {current_page}"
        )

        links = get_links(current_page)

        print(
            f"Found {len(links)} links"
        )

        for link in links:

            title = link.get("title")

            if not title:
                continue

            # Only main namespace pages
            if link.get("ns", 0) != 0:
                continue

            if title in visited_pages:
                continue

            if title in selected_set:
                continue

            # ------------------------------------------------
            # Do not count obvious list/index pages.
            # But explore them because they may contain
            # individual scientific articles.
            # ------------------------------------------------

            lower_title = title.lower()

            if lower_title.startswith(list_words):

                queue.append(title)

                continue

            # ------------------------------------------------
            # Check whether this is an actual article
            # ------------------------------------------------

            print(
                f"Checking: {title}"
            )

            if is_good_article(title):

                selected_articles.append(title)
                selected_set.add(title)

                print(
                    f"  ✓ ARTICLE "
                    f"{len(selected_articles)}/"
                    f"{TARGET_ARTICLES}: "
                    f"{title}"
                )

                # Small delay to avoid rate limiting
                time.sleep(1)

                if len(selected_articles) >= TARGET_ARTICLES:
                    break

            else:

                print(
                    "  ✗ Not enough article content"
                )

                # Small delay
                time.sleep(0.5)

    save_visited_pages(visited_pages)
    return list(selected_articles)


# ============================================================
# MAIN
# ============================================================

def main():

    errors = config.validate()

    if errors:

        print("CONFIG ERROR:")

        for e in errors:
            print(f"  - {e}")

        sys.exit(1)

    print(f"Topics         : {len(ROOT_TITLES)} seed pages")
    print(f"ID range       : {START_ID}-{config.END_ID}")
    print(f"Articles wanted: {TARGET_ARTICLES}")
    print()

    articles = collect_articles()

    print()
    print("=" * 60)

    print(
        f"TOTAL ARTICLES COLLECTED: "
        f"{len(articles)}"
    )

    if len(articles) < TARGET_ARTICLES:

        print()
        print(
            f"WARNING: Fewer than {TARGET_ARTICLES} articles "
            "were found."
        )

    save_articles(articles)

    print()
    print(
        f"✓ CSV saved to:"
    )

    print(
        f"  {OUTPUT_FILE}"
    )

    print()
    print("Collected articles:")

    for index, title in enumerate(articles):

        article_id = START_ID + index

        print(
            f"{article_id} | {title}"
        )

    print()
    print("=" * 60)
    print("COLLECTION FINISHED")
    print("=" * 60)


# ============================================================
# RUN
# ============================================================

if __name__ == "__main__":
    main()