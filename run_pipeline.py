"""
run_pipeline.py

One-command pipeline: collect → download → translate → upload
for 500 articles at a time. Automatically resumes from where it
stopped. Handles API key rotation for uninterrupted translation.

Usage:
    python run_pipeline.py              # first run: collect + download + translate + upload
    python run_pipeline.py              # subsequent runs: picks up where it left off
    python run_pipeline.py --skip-upload # translate only, don't upload yet
"""

import csv
import os
import sys
import getpass
import time
from pathlib import Path

import config


PIPELINE_BATCH_SIZE = 500

BASE_DIR = Path(__file__).resolve().parent
PROGRESS_FILE = BASE_DIR / "data" / "pipeline_progress.txt"


# ============================================================
# PROGRESS TRACKING
# ============================================================

def get_last_uploaded_index():
    """Read the CSV-row index of the last successfully processed article."""
    if PROGRESS_FILE.exists():
        try:
            return int(PROGRESS_FILE.read_text().strip())
        except ValueError:
            pass
    return 0


def save_progress(index):
    PROGRESS_FILE.parent.mkdir(parents=True, exist_ok=True)
    PROGRESS_FILE.write_text(str(index), encoding="utf-8")


# ============================================================
# STEP 1: COLLECT (only if articles.csv doesn't have enough rows)
# ============================================================

def step_collect():
    csv_file = config.ARTICLES_CSV
    if csv_file.exists():
        with open(csv_file, "r", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        # Check if current START_ID range is already covered
        existing_ids = {int(r["article_id"]) for r in rows}
        needed_ids = set(range(config.START_ID, config.START_ID + config.MAX_ARTICLES))
        if needed_ids.issubset(existing_ids):
            print(f"\n✓ articles.csv already covers IDs {config.START_ID}–{config.END_ID}. Skipping collection.")
            return
        print(f"\narticles.csv doesn't cover the current ID range. Collecting new articles...")

    print("\n" + "=" * 70)
    print("STEP 1: COLLECTING ARTICLES FROM WIKIPEDIA")
    print("=" * 70)

    from importlib import import_module
    collector = import_module("01_collect")
    collector.main()


# ============================================================
# STEP 2: DOWNLOAD (skips already downloaded)
# ============================================================

def step_download():
    print("\n" + "=" * 70)
    print("STEP 2: DOWNLOADING RAW ARTICLES")
    print("=" * 70)

    from importlib import import_module
    downloader = import_module("02_download")
    downloader.main()


# ============================================================
# STEP 3: TRANSLATE a batch (with API key rotation)
# ============================================================

def step_translate(start_idx, end_idx, df):
    print("\n" + "=" * 70)
    print(f"STEP 3: TRANSLATING ARTICLES {start_idx}–{end_idx - 1}")
    print("=" * 70)

    # Import translate module fresh so it picks up current keys
    from importlib import import_module
    translate_mod = import_module("03_translate")

    success = 0
    failed = 0

    for i in range(start_idx, min(end_idx, len(df))):
        row = df.iloc[i]
        article_id = int(row["article_id"])
        english_title = str(row["english_title"])

        print(f"\n\nPROCESSING {i - start_idx + 1}/{end_idx - start_idx}")

        try:
            result = translate_mod.translate_article(article_id, english_title)
            if result:
                success += 1
            else:
                failed += 1
        except KeyboardInterrupt:
            print("\n\nStopped by user. Run again to resume.")
            save_progress(i)
            sys.exit(0)
        except Exception as e:
            print(f"\nERROR processing {article_id}: {e}")
            failed += 1

    print(f"\nTranslation: {success} successful, {failed} failed")
    return success, failed


# ============================================================
# STEP 4: UPLOAD a batch
# ============================================================

def step_upload(start_idx, end_idx, rows, password):
    print("\n" + "=" * 70)
    print(f"STEP 4: UPLOADING ARTICLES {start_idx}–{end_idx - 1}")
    print("=" * 70)

    from importlib import import_module
    upload_mod = import_module("04_upload")

    # Login
    if not upload_mod.login(password):
        print("Login failed. Skipping upload.")
        return 0, 0

    csrf_token = upload_mod.get_csrf_token()
    print("CSRF token obtained.")

    from sanitize import sanitize_for_sciwiki
    import requests as _requests

    def _page_exists(title):
        try:
            r = _requests.get(config.SCIWIKI_API_URL, params={
                "action": "query", "titles": title, "format": "json"
            }, timeout=15)
            pages = r.json().get("query", {}).get("pages", {})
            return "-1" not in pages
        except Exception:
            return False

    successful = 0
    failed = 0
    skipped = 0

    for i in range(start_idx, min(end_idx, len(rows))):
        row = rows[i]
        article_id = str(row["article_id"])
        english_title = str(row["english_title"])

        print(f"\n[{i - start_idx + 1}/{end_idx - start_idx}] {article_id} - {english_title}")

        translated_file = config.TRANSLATED_DIR / f"{article_id}.txt"
        if not translated_file.exists():
            print("  Translation file not found — skipping")
            failed += 1
            continue

        bengali_title = upload_mod.get_bengali_title(article_id)
        if bengali_title is None:
            failed += 1
            continue

        if _page_exists(bengali_title):
            print(f"  ⏭ Already on SciWiki — skipping")
            skipped += 1
            continue

        translated_text = translated_file.read_text(encoding="utf-8")
        if not translated_text.strip():
            print("  Empty translation — skipping")
            failed += 1
            continue

        raw_file = config.RAW_DIR / f"{article_id}.txt"
        raw_text = raw_file.read_text(encoding="utf-8") if raw_file.exists() else None

        clean_text = sanitize_for_sciwiki(translated_text, raw_text=raw_text)
        content = upload_mod.build_content(clean_text, english_title)

        print(f"  Title: {bengali_title}")

        try:
            result = upload_mod.upload_article(csrf_token, bengali_title, content, english_title)
            if result:
                print("  ✓ UPLOADED")
                successful += 1
            else:
                print("  ✗ FAILED")
                failed += 1
        except Exception as e:
            print(f"  UPLOAD ERROR: {e}")
            failed += 1

        time.sleep(1)

    print(f"\nUpload: {successful} new, {skipped} already existed, {failed} failed")
    return successful, failed


# ============================================================
# MAIN PIPELINE
# ============================================================

def main():
    skip_upload = "--skip-upload" in sys.argv

    errors = config.validate()
    if errors:
        print("CONFIG ERROR:")
        for e in errors:
            print(f"  - {e}")
        sys.exit(1)

    print("=" * 70)
    print("WIKIPEDIA → BENGALI SCIWIKI PIPELINE")
    print("=" * 70)
    print(f"Topics         : {len(config.TOPICS)} seed pages")
    print(f"ID range       : {config.START_ID}–{config.END_ID}")
    print(f"Total articles : {config.MAX_ARTICLES}")
    print(f"Batch size     : {PIPELINE_BATCH_SIZE}")
    print(f"API keys       : {len(config.GEMINI_API_KEYS)}")

    # --------------------------------------------------------
    # Step 1 & 2: Collect and Download (idempotent)
    # --------------------------------------------------------

    step_collect()
    step_download()

    # --------------------------------------------------------
    # Read full article list
    # --------------------------------------------------------

    import pandas as pd
    full_df = pd.read_csv(config.ARTICLES_CSV)

    # Filter to only the current ID range
    df = full_df[
        (full_df["article_id"] >= config.START_ID) &
        (full_df["article_id"] <= config.END_ID)
    ].reset_index(drop=True)

    with open(config.ARTICLES_CSV, "r", encoding="utf-8", newline="") as f:
        all_rows = list(csv.DictReader(f))
    csv_rows = [
        r for r in all_rows
        if config.START_ID <= int(r["article_id"]) <= config.END_ID
    ]

    total = len(df)

    # --------------------------------------------------------
    # Find where to resume
    # --------------------------------------------------------

    last_done = get_last_uploaded_index()
    start_idx = last_done
    end_idx = min(start_idx + PIPELINE_BATCH_SIZE, total)

    if start_idx >= total:
        print(f"\n✓ All {total} articles have been processed!")
        print("To process more, increase MAX_ARTICLES and END_ID in config.py,")
        print("then delete data/pipeline_progress.txt and run again.")
        return

    print(f"\nResuming from article index {start_idx} (ID {df.iloc[start_idx]['article_id']})")
    print(f"Will process {end_idx - start_idx} articles this run")

    # --------------------------------------------------------
    # Step 3: Translate
    # --------------------------------------------------------

    step_translate(start_idx, end_idx, df)

    # --------------------------------------------------------
    # Step 4: Upload
    # --------------------------------------------------------

    if skip_upload:
        print("\n--skip-upload: Skipping upload step.")
        save_progress(end_idx)
    else:
        password = os.environ.get("SCIWIKI_PASSWORD", "").strip()
        if not password:
            print(f"\nReady to upload {end_idx - start_idx} articles to SciWiki.")
            password = getpass.getpass("SciWiki password (or Enter to skip upload): ")

        if password.strip():
            step_upload(start_idx, end_idx, csv_rows, password)
            save_progress(end_idx)
        else:
            print("Skipped upload. Set SCIWIKI_PASSWORD in .env or enter it next time.")
            save_progress(end_idx)

    # --------------------------------------------------------
    # Summary
    # --------------------------------------------------------

    remaining = total - end_idx
    print("\n" + "=" * 70)
    print("PIPELINE BATCH COMPLETE")
    print("=" * 70)
    print(f"Processed  : {end_idx - start_idx} articles")
    print(f"Total done : {end_idx}/{total}")
    print(f"Remaining  : {remaining}")
    if remaining > 0:
        print(f"\nRun 'python run_pipeline.py' again for the next {min(PIPELINE_BATCH_SIZE, remaining)} articles.")
    else:
        print("\n✓ All articles processed!")


if __name__ == "__main__":
    main()
