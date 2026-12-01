"""Translate and upload the ~187 articles that were missed in earlier batches."""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(__file__))
import config

def main():
    # Find all missing translations
    missing = []
    for i in range(10101, 15101):
        raw = config.RAW_DIR / f"{i}.txt"
        trans = config.TRANSLATED_DIR / f"{i}.txt"
        if raw.exists() and not trans.exists():
            missing.append(i)

    print(f"Found {len(missing)} articles to translate")
    if not missing:
        print("Nothing to do!")
        return

    # Import translator
    from importlib import import_module
    translate_mod = import_module("03_translate")

    # Read CSV for titles
    import csv
    with open(config.ARTICLES_CSV, "r", encoding="utf-8") as f:
        rows = {str(r["article_id"]): r["english_title"] for r in csv.DictReader(f)}

    # Translate missing articles
    success = 0
    failed = 0
    for idx, article_id in enumerate(missing):
        english_title = rows.get(str(article_id), "")
        if not english_title:
            print(f"[{idx+1}/{len(missing)}] {article_id} - No title found, skipping")
            failed += 1
            continue

        print(f"\n[{idx+1}/{len(missing)}] {article_id} - {english_title}")
        try:
            result = translate_mod.translate_article(article_id, english_title)
            if result:
                success += 1
            else:
                failed += 1
        except KeyboardInterrupt:
            print("\nStopped by user.")
            break
        except Exception as e:
            print(f"  ERROR: {e}")
            failed += 1

    print(f"\n{'='*60}")
    print(f"Translation: {success} successful, {failed} failed")

    # Now upload the newly translated ones
    if success == 0:
        return

    print(f"\nUploading {success} newly translated articles...")

    upload_mod = import_module("04_upload")
    from sanitize import sanitize_for_sciwiki
    import requests

    password = os.environ.get("SCIWIKI_PASSWORD", "").strip()
    if not password:
        import getpass
        password = getpass.getpass("SciWiki password: ")

    if not upload_mod.login(password):
        print("Login failed.")
        return

    csrf_token = upload_mod.get_csrf_token()
    uploaded = 0

    def page_exists(title):
        try:
            r = requests.get(config.SCIWIKI_API_URL, params={
                "action": "query", "titles": title, "format": "json"
            }, timeout=15)
            pages = r.json().get("query", {}).get("pages", {})
            return "-1" not in pages
        except Exception:
            return False

    for article_id in missing:
        trans_file = config.TRANSLATED_DIR / f"{article_id}.txt"
        if not trans_file.exists():
            continue

        bengali_title = upload_mod.get_bengali_title(str(article_id))
        if not bengali_title:
            continue

        if page_exists(bengali_title):
            continue

        translated_text = trans_file.read_text(encoding="utf-8")
        if not translated_text.strip():
            continue

        raw_file = config.RAW_DIR / f"{article_id}.txt"
        raw_text = raw_file.read_text(encoding="utf-8") if raw_file.exists() else None

        clean_text = sanitize_for_sciwiki(translated_text, raw_text=raw_text)
        english_title = rows.get(str(article_id), "")
        content = upload_mod.build_content(clean_text, english_title)

        try:
            result = upload_mod.upload_article(csrf_token, bengali_title, content, english_title)
            if result:
                print(f"  ✓ {article_id} - {bengali_title}")
                uploaded += 1
        except Exception as e:
            print(f"  ✗ {article_id} - {e}")

        time.sleep(1)

    print(f"\nUploaded: {uploaded} articles")


if __name__ == "__main__":
    main()
