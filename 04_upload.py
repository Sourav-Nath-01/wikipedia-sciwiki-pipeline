import requests
import getpass
import csv
import time
import sys
from pathlib import Path

import config
from sanitize import sanitize_for_sciwiki


# ============================================================
# CONFIG
# ============================================================

API_URL = config.SCIWIKI_API_URL

USERNAME = config.SCIWIKI_USERNAME

# IMPORTANT:
# Keep True for the first run.
# Change to False only after checking the dry-run output.
DRY_RUN = False

ARTICLES_CSV = config.ARTICLES_CSV
TRANSLATED_DIR = config.TRANSLATED_DIR
RAW_DIR = config.RAW_DIR

MAX_ARTICLES = config.MAX_ARTICLES

# TEST_MODE restricts processing to only the article IDs listed in
# TEST_ARTICLES, regardless of MAX_ARTICLES. Use this to safely verify the
# sanitizer on a few representative pages (re-uploading updates the existing
# page in place, it does not create duplicates) before running the full batch.
TEST_MODE = False
TEST_ARTICLES = ["10001", "10002", "10003"]


# ============================================================
# SESSION
# ============================================================

session = requests.Session()

session.headers.update({
    "User-Agent": "WikipediaToSciWikiUploader/1.0"
})


# ============================================================
# LOGIN
# ============================================================

def get_login_token():

    response = session.get(
        API_URL,
        params={
            "action": "query",
            "meta": "tokens",
            "type": "login",
            "format": "json"
        }
    )

    response.raise_for_status()

    data = response.json()

    return data["query"]["tokens"]["logintoken"]


def login(password):

    login_token = get_login_token()

    response = session.post(
        API_URL,
        data={
            "action": "clientlogin",
            "username": USERNAME,
            "password": password,
            "loginreturnurl": "https://ltrc.sciwiki.in/",
            "logintoken": login_token,
            "format": "json"
        }
    )

    response.raise_for_status()

    data = response.json()

    if data.get("clientlogin", {}).get("status") != "PASS":

        print("\nLOGIN FAILED")
        print(data)

        return False

    print("\nLOGIN SUCCESSFUL")

    return True


# ============================================================
# CSRF TOKEN
# ============================================================

def get_csrf_token():

    response = session.get(
        API_URL,
        params={
            "action": "query",
            "meta": "tokens",
            "format": "json"
        }
    )

    response.raise_for_status()

    data = response.json()

    return data["query"]["tokens"]["csrftoken"]


# ============================================================
# READ BENGALI TITLE
# ============================================================

def get_bengali_title(article_id):

    title_file = (
        TRANSLATED_DIR /
        f"{article_id}_title.txt"
    )

    if not title_file.exists():

        print(
            f"ERROR: Translated title file not found:"
        )

        print(title_file)

        return None

    title = title_file.read_text(
        encoding="utf-8"
    ).strip()

    if not title:

        print(
            f"ERROR: Translated title file is empty:"
        )

        print(title_file)

        return None

    return title


# ============================================================
# BUILD SCIWIKI CONTENT
# ============================================================

def build_content(
    translated_text,
    english_title
):

    attribution = config.ATTRIBUTION_TEMPLATE.format(
        english_title=english_title,
        english_title_url=(
            "https://en.wikipedia.org/wiki/"
            + english_title.replace(" ", "_")
        )
    )

    return (
        translated_text.rstrip()
        + "\n\n"
        + attribution.strip()
    )


# ============================================================
# UPLOAD ONE ARTICLE
# ============================================================

def upload_article(
    csrf_token,
    bengali_title,
    content,
    english_title
):

    for attempt in range(5):
        try:
            summary = (
                "ইংরেজি"
                " উইকিপিডিয়ার"
                " “" + english_title + "”"
                " নিবন্ধের"
                " বাংলা"
                " অনুবাদ"
            )
            response = session.post(
                API_URL,
                data={
                    "action": "edit",
                    "title": bengali_title,
                    "text": content,
                    "summary": summary,
                    "token": csrf_token,
                    "format": "json",
                },
                timeout=60,
            )

            response.raise_for_status()
            data = response.json()

            if "error" in data:
                print(f"\nUPLOAD ERROR: {data}")
                return False

            if data.get("edit", {}).get("result") == "Success":
                return True

            print(f"\nUNKNOWN RESPONSE: {data}")
            return False

        except (requests.Timeout, requests.ConnectionError) as e:
            wait = 5 * (attempt + 1)
            print(f"  Connection issue: {e}")
            print(f"  Retrying in {wait}s... (attempt {attempt + 1}/5)")
            time.sleep(wait)

    print("  Failed after 5 retries")
    return False


# ============================================================
# MAIN
# ============================================================

def main():

    errors = config.validate()

    if errors:

        print("CONFIG ERROR:")

        for e in errors:
            print(f"  - {e}")

        return

    print("=" * 70)
    print("SCIWIKI UPLOADER")
    print("=" * 70)

    print(f"\nTarget language : {config.TARGET_LANGUAGE}")
    print(f"SciWiki user    : {USERNAME}")
    print(f"DRY_RUN         = {DRY_RUN}")

    if DRY_RUN:

        print(
            "No articles will be uploaded."
        )

    else:

        print(
            "WARNING: Articles WILL be uploaded."
        )


    # ========================================================
    # READ CSV
    # ========================================================

    if not ARTICLES_CSV.exists():

        print(
            f"\nERROR: CSV not found:"
        )

        print(
            ARTICLES_CSV
        )

        return


    with open(
        ARTICLES_CSV,
        "r",
        encoding="utf-8",
        newline=""
    ) as f:

        rows = list(
            csv.DictReader(f)
        )


    # ========================================================
    # LIMIT TO TEST ARTICLES OR FIRST N
    # ========================================================

    if TEST_MODE:

        wanted = set(TEST_ARTICLES)

        rows = [
            row for row in rows
            if str(row["article_id"]) in wanted
        ]

        print(
            f"\nTEST_MODE enabled — restricting to: {TEST_ARTICLES}"
        )

    else:

        rows = [
            r for r in rows
            if config.START_ID <= int(r["article_id"]) <= config.END_ID
        ]

        print(
            f"\nFiltered to ID range: "
            f"{config.START_ID}–{config.END_ID}"
        )

    # --resume N: skip first N articles (already uploaded)
    skip = 0
    for i, arg in enumerate(sys.argv):
        if arg == "--resume" and i + 1 < len(sys.argv):
            skip = int(sys.argv[i + 1])
    if skip > 0:
        rows = rows[skip:]
        print(f"\nResuming: skipped first {skip} articles")

    print(
        f"Articles to process: {len(rows)}"
    )


    # ========================================================
    # LOGIN
    # ========================================================

    if not DRY_RUN:

        import os
        password = os.environ.get("SCIWIKI_PASSWORD", "").strip()
        if not password:
            password = getpass.getpass(
                "SciWiki password: "
            )

        if not login(password):

            return

        csrf_token = get_csrf_token()

        print(
            "CSRF token obtained."
        )

    else:

        csrf_token = None


    # ========================================================
    # PROCESS ARTICLES
    # ========================================================

    successful = 0
    failed = 0

    for index, row in enumerate(
        rows,
        start=1
    ):

        article_id = str(
            row["article_id"]
        )

        english_title = str(
            row["english_title"]
        )


        print(
            "\n" + "=" * 70
        )

        print(
            f"[{index}/{len(rows)}] "
            f"{article_id} - {english_title}"
        )


        # ====================================================
        # CHECK TRANSLATED ARTICLE
        # ====================================================

        translated_file = (
            TRANSLATED_DIR /
            f"{article_id}.txt"
        )

        if not translated_file.exists():

            print(
                "ERROR: Translation file not found:"
            )

            print(
                translated_file
            )

            failed += 1

            continue


        # ====================================================
        # CHECK BENGALI TITLE
        # ====================================================

        bengali_title = get_bengali_title(
            article_id
        )

        if bengali_title is None:

            failed += 1

            continue


        print(
            f"English title : {english_title}"
        )

        print(
            f"Translated title : {bengali_title}"
        )

        print(
            f"SCIWIKI PAGE  : {bengali_title}"
        )


        # ====================================================
        # READ TRANSLATED ARTICLE
        # ====================================================

        try:

            translated_text = (
                translated_file.read_text(
                    encoding="utf-8"
                )
            )

        except Exception as e:

            print(
                f"ERROR reading article: {e}"
            )

            failed += 1

            continue


        if not translated_text.strip():

            print(
                "ERROR: Translated article is empty."
            )

            failed += 1

            continue


        # ====================================================
        # SANITIZE + BUILD CONTENT
        # ====================================================

        raw_file = (
            RAW_DIR /
            f"{article_id}.txt"
        )

        raw_text = (
            raw_file.read_text(encoding="utf-8")
            if raw_file.exists()
            else None
        )

        clean_text = sanitize_for_sciwiki(
            translated_text,
            raw_text=raw_text
        )

        content = build_content(
            clean_text,
            english_title
        )


        # ====================================================
        # DRY RUN
        # ====================================================

        if DRY_RUN:

            print(
                "ACTION        : "
                "DRY RUN - NOT UPLOADED"
            )

            successful += 1

            continue


        # ====================================================
        # ACTUAL UPLOAD
        # ====================================================

        try:

            result = upload_article(
                csrf_token,
                bengali_title,
                content,
                english_title
            )

            if result:

                print(
                    "ACTION        : UPLOADED"
                )

                successful += 1

            else:

                print(
                    "ACTION        : FAILED"
                )

                failed += 1

        except Exception as e:

            print(
                f"UPLOAD EXCEPTION: {e}"
            )

            failed += 1


        # ====================================================
        # SMALL DELAY
        # ====================================================

        time.sleep(1)


    # ========================================================
    # SUMMARY
    # ========================================================

    print(
        "\n" + "=" * 70
    )

    print(
        "PROCESS FINISHED"
    )

    print(
        f"Successful : {successful}"
    )

    print(
        f"Failed     : {failed}"
    )

    print(
        "=" * 70
    )


# ============================================================
# RUN
# ============================================================

if __name__ == "__main__":

    main()