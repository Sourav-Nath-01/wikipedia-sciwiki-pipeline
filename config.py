"""
config.py

Central configuration for the Wikipedia -> regional-language SciWiki
translation pipeline. Edit the values below before running the pipeline:

    01_collect.py -> 02_download.py -> 03_translate.py -> 04_upload.py

Secrets (Gemini API key, SciWiki password) are NOT set in this file.
They are read from a ".env" file (see .env.example) or environment
variables.
"""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


# ============================================================
# 1. TOPICS
# ============================================================
# Wikipedia "List of ..." pages to start exploring from. The collector
# seeds its BFS queue with ALL of these and crawls sub-lists inside
# each one, so pick broad technical categories.
#
# CUSTOMIZE THIS LIST for your domain of interest.
# Example topics for scientific articles:
TOPICS = [
    "Lists of astronomical objects",
    "Lists of constellations",
    "Lists of stars",
    "Lists of galaxies",
    "Lists of chemical compounds",
    "Lists of minerals",
    "Lists of biology topics",
    "Lists of physics topics",
    "Lists of chemistry topics",
    "Lists of mathematics topics",
    "Lists of engineering topics",
    "Lists of computer science topics",
    "Lists of geology topics",
    "Lists of rivers",
    "Lists of mountains",
    "Lists of volcanoes",
    "Lists of earthquakes",
    "Lists of marine animals",
    "Lists of insects",
    "Lists of dinosaurs",
    "Lists of spacecraft",
]

# Legacy single-topic alias used by older parts of the codebase
TOPIC = TOPICS[0]


# ============================================================
# 2. TARGET LANGUAGE
# ============================================================
# Human-readable language name, used directly in the Gemini translation
# prompt, e.g. "Bengali", "Hindi", "Tamil", "Telugu", "Marathi", "Kannada".
TARGET_LANGUAGE = "Bengali"


# ============================================================
# 3. ARTICLE ID RANGE
# ============================================================
# Each team member is assigned a non-overlapping range so uploads never
# collide with each other. Change START_ID and END_ID to your assigned
# range.
#
# Example: If you are assigned IDs 10101-11100, set:
#   START_ID = 10101
#   END_ID   = 11100
START_ID = 10001
END_ID = 11000  # inclusive (1000 slots: 10001-11000)

# Total articles to collect across all topics.
MAX_ARTICLES = 1000

# ============================================================
# 4. BATCH PROCESSING
# ============================================================
# Translate and upload in smaller batches to avoid long-running sessions.
BATCH_SIZE = 1000
CURRENT_BATCH = 1


# ============================================================
# 5. SCIWIKI
# ============================================================
SCIWIKI_API_URL = "https://ltrc.sciwiki.in/api.php"
SCIWIKI_USERNAME = "YourSciWikiUsername"


# ============================================================
# 6. ATTRIBUTION TEMPLATE
# ============================================================
# Appended to the bottom of every uploaded page. Translate these three
# lines into TARGET_LANGUAGE once when you set this file up, then leave
# it alone -- {english_title} and {english_title_url} are filled in per
# article automatically.
#
# Below is the Bengali version. Replace with your target language:
ATTRIBUTION_TEMPLATE = """----
''Source:'' Translated from the English Wikipedia article "{english_title}".
''Original article:'' {english_title_url}
''This translation was automatically prepared.''"""


# ============================================================
# 7. GEMINI MODEL
# ============================================================
GEMINI_MODEL_NAME = "gemini-3.1-flash-lite"


# ============================================================
# PATHS (no need to change)
# ============================================================
DATA_DIR = BASE_DIR / "data"
ARTICLES_CSV = DATA_DIR / "articles.csv"
RAW_DIR = DATA_DIR / "raw"
TRANSLATED_DIR = DATA_DIR / "translated"


# ============================================================
# SECRETS -- loaded from .env, never hardcoded here
# ============================================================

def _load_dotenv(path):
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv(BASE_DIR / ".env")

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")

# Multiple API keys for uninterrupted translation.
# Add keys from different Google accounts here. The pipeline rotates
# to the next key when the current one hits its quota limit.
GEMINI_API_KEYS = [
    k.strip() for k in
    os.environ.get("GEMINI_API_KEYS", "").split(",")
    if k.strip()
]
if GEMINI_API_KEY and GEMINI_API_KEY not in GEMINI_API_KEYS:
    GEMINI_API_KEYS.insert(0, GEMINI_API_KEY)
if GEMINI_API_KEYS:
    GEMINI_API_KEY = GEMINI_API_KEYS[0]


# ============================================================
# VALIDATION
# ============================================================

def validate():
    errors = []
    if END_ID < START_ID:
        errors.append("END_ID must be >= START_ID.")
    range_size = END_ID - START_ID + 1
    if MAX_ARTICLES > range_size:
        errors.append(
            f"MAX_ARTICLES ({MAX_ARTICLES}) exceeds your assigned ID range "
            f"size ({range_size}). Lower MAX_ARTICLES or check your "
            f"START_ID/END_ID."
        )
    if not TOPICS:
        errors.append("TOPICS list is empty.")
    if not TARGET_LANGUAGE.strip():
        errors.append("TARGET_LANGUAGE is empty.")
    total_batches = -(-MAX_ARTICLES // BATCH_SIZE)  # ceiling division
    if CURRENT_BATCH < 1 or CURRENT_BATCH > total_batches:
        errors.append(
            f"CURRENT_BATCH ({CURRENT_BATCH}) must be between 1 and "
            f"{total_batches} (for {MAX_ARTICLES} articles in batches "
            f"of {BATCH_SIZE})."
        )
    return errors


def get_batch_slice():
    """Return (start_index, end_index) into the CSV for the current batch."""
    start = (CURRENT_BATCH - 1) * BATCH_SIZE
    end = min(start + BATCH_SIZE, MAX_ARTICLES)
    return start, end
