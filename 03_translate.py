import re
import sys
import time
import json
from pathlib import Path

import pandas as pd
from google import genai
from google.genai import types

import config


# ============================================================
# CONFIG
# ============================================================

if not config.GEMINI_API_KEYS:
    print("ERROR: No GEMINI API keys found.")
    print("Create a .env file (see .env.example) with your own key, or")
    print("export GEMINI_API_KEY=... before running this script.")
    print("For multiple keys: GEMINI_API_KEYS=key1,key2,key3")
    sys.exit(1)

TARGET_LANGUAGE = config.TARGET_LANGUAGE
MODEL_NAME = config.GEMINI_MODEL_NAME

MAX_CHARS = 30000
MAX_RETRIES = 3
DELAY_BETWEEN_CHUNKS = 1

BASE_DIR = Path(__file__).resolve().parent

CSV_FILE = config.ARTICLES_CSV
RAW_DIR = config.RAW_DIR
TRANSLATED_DIR = config.TRANSLATED_DIR

TRANSLATED_DIR.mkdir(parents=True, exist_ok=True)


# ============================================================
# API KEY ROTATION
# ============================================================

_api_keys = list(config.GEMINI_API_KEYS)
_current_key_index = 0
client = genai.Client(api_key=_api_keys[0])


def _rotate_api_key():
    """Switch to the next API key. Returns True if a new key was
    available, False if all keys are exhausted."""
    global _current_key_index, client
    _current_key_index += 1
    if _current_key_index >= len(_api_keys):
        return False
    new_key = _api_keys[_current_key_index]
    client = genai.Client(api_key=new_key)
    print(f"\n>>> Switched to API key {_current_key_index + 1}/{len(_api_keys)}")
    return True


def _is_quota_error(e):
    """Check if an exception is a quota/rate-limit error."""
    msg = str(e).lower()
    return any(w in msg for w in ("quota", "rate limit", "resource exhausted", "429", "resource_exhausted"))


# ============================================================
# TRANSLATION PROMPTS
# ============================================================

SYSTEM_PROMPT = f"""
You are a professional {TARGET_LANGUAGE} scientific translator.

Translate ONLY the provided Wikipedia article text into natural,
professional {TARGET_LANGUAGE}.

Rules:

1. Do NOT summarize.
2. Do NOT shorten the content.
3. Do NOT add new information.
4. Preserve all names, numbers, dates, equations and scientific facts.
5. Preserve scientific terminology accurately.
6. Keep important scientific acronyms such as NASA, HST, ESA, etc.
7. Preserve headings and paragraph structure as much as possible.
8. Preserve Wikipedia markup, templates, references, links and formatting.
9. Do not write an introduction or conclusion.
10. Output ONLY the {TARGET_LANGUAGE} translation.
11. Do not mention that the text is a chunk.
12. Do not repeat content from previous chunks.
"""


# ============================================================
# FIRST CHUNK PROMPT
# ============================================================

FIRST_CHUNK_PROMPT = f"""
You are translating a Wikipedia scientific article into {TARGET_LANGUAGE}.

In addition to translating the article, identify the MAIN ARTICLE TITLE.

The title must be the actual title of the article, NOT:
- a section heading
- a subsection heading
- a caption
- a person's name appearing inside the article
- a random bold phrase
- an infobox field that is not the article title
- an HTML comment (text between <!-- and -->)

Return the result EXACTLY in this format:

TITLE:
<{TARGET_LANGUAGE} article title>

ARTICLE:
<{TARGET_LANGUAGE} translated article>

Rules for the title:

1. Translate the English article title naturally into {TARGET_LANGUAGE}.
2. Preserve proper names, scientific names, abbreviations and catalogue names where appropriate.
3. For astronomical catalogue/object names, preserve the scientific identifier.
4. Do not include explanations in the title.
5. Do not put quotation marks around the title.

Rules for the article:

- Translate the complete provided text.
- Do NOT summarize.
- Do NOT shorten.
- Do NOT add information.
- Preserve numbers, names, dates, equations and scientific facts.
- Preserve Wikipedia markup, templates, references, links and formatting.
- Output only the requested TITLE and ARTICLE sections.
"""


# ============================================================
# SPLIT ARTICLE INTO PARAGRAPH-AWARE CHUNKS
# ============================================================

def split_into_chunks(text, max_chars=MAX_CHARS):

    paragraphs = text.split("\n\n")

    chunks = []
    current = ""

    for paragraph in paragraphs:

        # ----------------------------------------------------
        # Very large paragraph
        # ----------------------------------------------------

        if len(paragraph) > max_chars:

            if current:
                chunks.append(current)
                current = ""

            start = 0

            while start < len(paragraph):

                end = start + max_chars

                chunks.append(
                    paragraph[start:end]
                )

                start = end

            continue

        # ----------------------------------------------------
        # Add paragraph to current chunk
        # ----------------------------------------------------

        if len(current) + len(paragraph) + 2 <= max_chars:

            if current:
                current += "\n\n" + paragraph

            else:
                current = paragraph

        else:

            if current:
                chunks.append(current)

            current = paragraph

    if current:
        chunks.append(current)

    return chunks


# ============================================================
# CLEAN TITLE
# ============================================================

def clean_title(title):

    if not title:
        return ""

    title = title.strip()

    # Remove accidental markdown/wikilink formatting
    title = title.replace("'''", "")
    title = title.replace("''", "")

    # [[English|Bengali]]
    if "[[" in title and "]]" in title:

        match = re.search(
            r"\[\[[^|\]]+\|([^\]]+)\]\]",
            title
        )

        if match:
            title = match.group(1)

    # [[Bengali]]
    title = title.replace("[[", "")
    title = title.replace("]]", "")

    # Remove accidental quotation marks
    title = title.strip("\"'“”‘’ ")

    return title.strip()


# ============================================================
# PARSE FIRST CHUNK RESPONSE
# ============================================================

def parse_first_chunk_response(response_text):

    if not response_text:
        return None, None

    text = response_text.strip()

    # --------------------------------------------------------
    # Find TITLE:
    # --------------------------------------------------------

    title_marker = "TITLE:"

    article_marker = "ARTICLE:"

    title_pos = text.find(title_marker)
    article_pos = text.find(article_marker)

    if title_pos == -1 or article_pos == -1:
        print("Could not find TITLE/ARTICLE sections.")
        return None, None

    title = text[
        title_pos + len(title_marker):
        article_pos
    ].strip()

    article = text[
        article_pos + len(article_marker):
    ].strip()

    title = clean_title(title)

    if not title:
        print("Empty title received.")
        return None, None

    if not article:
        print("Empty translated article received.")
        return None, None

    return title, article


# ============================================================
# TRANSLATE FIRST CHUNK
# ============================================================

def translate_first_chunk(
    text,
    chunk_number,
    total_chunks,
    english_title
):

    prompt = FIRST_CHUNK_PROMPT + f"""

The original English article title is:

{english_title}

This is chunk {chunk_number} of {total_chunks}.

Do not mention the chunk number in your output.

ARTICLE TEXT:
{text}
"""

    for attempt in range(1, MAX_RETRIES + 1):

        try:

            response = client.models.generate_content(
                model=MODEL_NAME,
                contents=prompt,
                config=types.GenerateContentConfig(
                    temperature=0.2
                )
            )

            result = response.text

            if result and result.strip():

                title, article = parse_first_chunk_response(
                    result
                )

                if title and article:
                    return title, article

                print(
                    "Could not parse Gemini response."
                )

            else:

                print(
                    "Empty response received."
                )

        except Exception as e:

            print(
                f"Attempt {attempt}/{MAX_RETRIES} failed:"
            )

            print(e)

            if _is_quota_error(e):
                if _rotate_api_key():
                    continue
                print("All API keys exhausted.")
                return None, None

            if attempt < MAX_RETRIES:

                wait_time = attempt * 5

                print(
                    f"Retrying in {wait_time} seconds..."
                )

                time.sleep(wait_time)

    return None, None


# ============================================================
# TRANSLATE NORMAL CHUNK
# ============================================================

def translate_chunk(
    text,
    chunk_number,
    total_chunks
):

    prompt = SYSTEM_PROMPT + f"""

Translate the following article text.

This is chunk {chunk_number} of {total_chunks}.

Do not mention the chunk number in your output.

ARTICLE TEXT:
{text}
"""

    for attempt in range(1, MAX_RETRIES + 1):

        try:

            response = client.models.generate_content(
                model=MODEL_NAME,
                contents=prompt,
                config=types.GenerateContentConfig(
                    temperature=0.2
                )
            )

            result = response.text

            if result and result.strip():

                return result.strip()

            print(
                "Empty response received."
            )

        except Exception as e:

            print(
                f"Attempt {attempt}/{MAX_RETRIES} failed:"
            )

            print(e)

            if _is_quota_error(e):
                if _rotate_api_key():
                    continue
                print("All API keys exhausted.")
                return None

            if attempt < MAX_RETRIES:

                wait_time = attempt * 5

                print(
                    f"Retrying in {wait_time} seconds..."
                )

                time.sleep(wait_time)

    return None


# ============================================================
# SAVE TITLE
# ============================================================

def save_bengali_title(
    article_id,
    bengali_title
):

    title_file = (
        TRANSLATED_DIR /
        f"{article_id}_title.txt"
    )

    title_file.write_text(
        bengali_title,
        encoding="utf-8"
    )

    print(
        f"Title saved: {bengali_title}"
    )


# ============================================================
# TRANSLATE ONE ARTICLE
# ============================================================

def translate_article(
    article_id,
    english_title
):

    raw_file = RAW_DIR / f"{article_id}.txt"

    article_dir = (
        TRANSLATED_DIR /
        f"{article_id}_chunks"
    )

    article_dir.mkdir(
        parents=True,
        exist_ok=True
    )

    final_file = (
        TRANSLATED_DIR /
        f"{article_id}.txt"
    )

    title_file = (
        TRANSLATED_DIR /
        f"{article_id}_title.txt"
    )

    # --------------------------------------------------------
    # Already completely translated
    # --------------------------------------------------------

    if final_file.exists() and title_file.exists():

        print(
            f"\n[{article_id}] "
            f"Already translated. Skipping..."
        )

        return True

    # --------------------------------------------------------
    # Check raw article
    # --------------------------------------------------------

    if not raw_file.exists():

        print(
            f"\n[{article_id}] "
            f"RAW FILE NOT FOUND"
        )

        return False

    text = raw_file.read_text(
        encoding="utf-8"
    )

    if not text.strip():

        print(
            f"\n[{article_id}] "
            f"Empty article"
        )

        return False

    print("\n" + "=" * 70)

    print(
        f"Article ID : {article_id}"
    )

    print(
        f"English    : {english_title}"
    )

    print(
        f"Length     : {len(text):,} characters"
    )

    # --------------------------------------------------------
    # Split article
    # --------------------------------------------------------

    chunks = split_into_chunks(text)

    total_chunks = len(chunks)

    print(
        f"Chunks     : {total_chunks}"
    )

    translated_chunks = []

    bengali_title = None

    # --------------------------------------------------------
    # Translate chunks
    # --------------------------------------------------------

    for i, chunk in enumerate(
        chunks,
        start=1
    ):

        chunk_file = (
            article_dir /
            f"{i:04d}.txt"
        )

        # ====================================================
        # FIRST CHUNK
        # ====================================================

        if i == 1:

            # ------------------------------------------------
            # Existing first chunk
            # ------------------------------------------------

            if chunk_file.exists():

                print(
                    f"[{i}/{total_chunks}] "
                    f"First chunk already exists."
                )

                translated = (
                    chunk_file.read_text(
                        encoding="utf-8"
                    )
                )

                # --------------------------------------------
                # Try to recover title from separate file
                # --------------------------------------------

                if title_file.exists():

                    bengali_title = (
                        title_file.read_text(
                            encoding="utf-8"
                        ).strip()
                    )

                else:

                    print(
                        "WARNING: First chunk exists "
                        "but title file is missing."
                    )

                    print(
                        "Re-translating first chunk "
                        "to generate title."
                    )

                    chunk_file.unlink()

                if (
                    bengali_title
                    and translated
                ):

                    translated_chunks.append(
                        translated
                    )

                    continue

            # ------------------------------------------------
            # Translate first chunk
            # ------------------------------------------------

            print(
                f"[{i}/{total_chunks}] "
                f"Translating + extracting title..."
            )

            print(
                f"Chunk size: "
                f"{len(chunk):,} characters"
            )

            bengali_title, translated = (
                translate_first_chunk(
                    chunk,
                    i,
                    total_chunks,
                    english_title
                )
            )

            if (
                bengali_title is None
                or translated is None
            ):

                print(
                    f"FAILED: Article "
                    f"{article_id}, "
                    f"chunk {i}"
                )

                return False

            # ------------------------------------------------
            # Save first chunk
            # ------------------------------------------------

            chunk_file.write_text(
                translated,
                encoding="utf-8"
            )

            save_bengali_title(
                article_id,
                bengali_title
            )

            print(
                f"Saved: {chunk_file.name}"
            )

            translated_chunks.append(
                translated
            )

            time.sleep(
                DELAY_BETWEEN_CHUNKS
            )

            continue

        # ====================================================
        # NORMAL CHUNKS
        # ====================================================

        if chunk_file.exists():

            print(
                f"[{i}/{total_chunks}] "
                f"Already translated. Skipping..."
            )

            translated = (
                chunk_file.read_text(
                    encoding="utf-8"
                )
            )

            translated_chunks.append(
                translated
            )

            continue

        print(
            f"[{i}/{total_chunks}] "
            f"Translating..."
        )

        print(
            f"Chunk size: "
            f"{len(chunk):,} characters"
        )

        translated = translate_chunk(
            chunk,
            i,
            total_chunks
        )

        if translated is None:

            print(
                f"FAILED: Article "
                f"{article_id}, "
                f"chunk {i}"
            )

            return False

        # ----------------------------------------------------
        # Save immediately
        # ----------------------------------------------------

        chunk_file.write_text(
            translated,
            encoding="utf-8"
        )

        print(
            f"Saved: {chunk_file.name}"
        )

        translated_chunks.append(
            translated
        )

        time.sleep(
            DELAY_BETWEEN_CHUNKS
        )

    # --------------------------------------------------------
    # Make sure title exists
    # --------------------------------------------------------

    if not bengali_title:

        if title_file.exists():

            bengali_title = (
                title_file.read_text(
                    encoding="utf-8"
                ).strip()
            )

        else:

            print(
                "ERROR: Title was not generated."
            )

            return False

    # --------------------------------------------------------
    # Combine chunks
    # --------------------------------------------------------

    final_text = "\n\n".join(
        translated_chunks
    )

    final_file.write_text(
        final_text,
        encoding="utf-8"
    )

    print(
        f"\nCOMPLETED: {article_id}"
    )

    print(
        f"Title: {bengali_title}"
    )

    print(
        f"Article saved: {final_file}"
    )

    return True


# ============================================================
# MAIN
# ============================================================

def main():

    print("=" * 70)
    print(f"{TARGET_LANGUAGE.upper()} WIKIPEDIA TRANSLATION")
    print("=" * 70)
    print(f"Model: {MODEL_NAME}")

    # --------------------------------------------------------
    # Read article list
    # --------------------------------------------------------

    df = pd.read_csv(
        CSV_FILE
    )

    batch_start, batch_end = config.get_batch_slice()
    df = df.iloc[batch_start:batch_end]

    print(
        f"Batch {config.CURRENT_BATCH}: "
        f"articles {batch_start}–{batch_end - 1} "
        f"({len(df)} articles)"
    )

    success = 0
    failed = 0

    # --------------------------------------------------------
    # Process batch articles
    # --------------------------------------------------------

    for index, row in df.iterrows():

        article_id = int(
            row["article_id"]
        )

        english_title = str(
            row["english_title"]
        )

        print(
            f"\n\nPROCESSING "
            f"{index + 1}/{len(df)}"
        )

        try:

            result = translate_article(
                article_id,
                english_title
            )

            if result:

                success += 1

            else:

                failed += 1

        except KeyboardInterrupt:

            print(
                "\n\nStopped by user."
            )

            print(
                "You can run the script "
                "again to resume."
            )

            break

        except Exception as e:

            print(
                f"\nERROR processing "
                f"{article_id}:"
            )

            print(e)

            failed += 1

    # --------------------------------------------------------
    # Final summary
    # --------------------------------------------------------

    print("\n")

    print("=" * 70)
    print("TRANSLATION FINISHED")
    print("=" * 70)

    print(
        f"Successful : {success}"
    )

    print(
        f"Failed     : {failed}"
    )

    print(
        f"Output     : {TRANSLATED_DIR}"
    )

    print("=" * 70)


# ============================================================
# RUN
# ============================================================

if __name__ == "__main__":
    main()