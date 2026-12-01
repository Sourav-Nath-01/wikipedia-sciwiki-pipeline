# Wikipedia to SciWiki Translation Pipeline

An automated pipeline that collects scientific articles from English Wikipedia, translates them into a target language using Google Gemini API, and uploads them to [LTRC SciWiki](https://ltrc.sciwiki.in).

Built as part of the Independent Study course at IIIT Hyderabad under Prof. Radhika Mamidi.

---

## Table of Contents

- [Overview](#overview)
- [Architecture](#architecture)
- [Prerequisites](#prerequisites)
- [Setup](#setup)
- [Configuration](#configuration)
- [Running the Pipeline](#running-the-pipeline)
- [Pipeline Modules](#pipeline-modules)
- [Multi-Batch Processing](#multi-batch-processing)
- [Troubleshooting](#troubleshooting)
- [Project Structure](#project-structure)

---

## Overview

This pipeline automates the entire workflow of:

1. **Collecting** scientific article titles from Wikipedia using BFS crawling
2. **Downloading** raw wikitext content of each article
3. **Translating** articles into a target language (default: Bengali) using Google Gemini
4. **Sanitizing** Wikipedia-specific templates into SciWiki-compatible markup
5. **Uploading** translated articles to LTRC SciWiki via the MediaWiki API

The pipeline supports:
- **Automatic resumption** — safely stop and restart without losing progress
- **API key rotation** — use multiple Gemini API keys to avoid daily quota limits
- **Duplicate detection** — skips articles already uploaded to SciWiki
- **Batch processing** — process articles in manageable batches (default: 500 per run)

---

## Architecture

```
┌──────────────────┐    ┌──────────────────┐    ┌──────────────────┐    ┌──────────────────┐
│  01_collect.py   │───>│  02_download.py  │───>│  03_translate.py │───>│  04_upload.py    │
│                  │    │                  │    │                  │    │                  │
│ BFS crawl of     │    │ Download raw     │    │ Translate via    │    │ Sanitize +       │
│ Wikipedia "List  │    │ wikitext from    │    │ Gemini API with  │    │ upload to        │
│ of..." pages     │    │ Wikipedia API    │    │ key rotation     │    │ SciWiki API      │
└──────────────────┘    └──────────────────┘    └──────────────────┘    └──────────────────┘
         │                       │                       │                       │
         v                       v                       v                       v
   articles.csv           data/raw/*.txt         data/translated/*.txt     SciWiki pages
                                                 data/translated/*_title.txt
```

**Unified runner:** `run_pipeline.py` orchestrates all four stages with progress tracking.

---

## Prerequisites

- **Python 3.9+**
- **Google Gemini API key(s)** — Get one free at [Google AI Studio](https://aistudio.google.com/apikey)
- **SciWiki account** — Register at [ltrc.sciwiki.in](https://ltrc.sciwiki.in)

---

## Setup

### 1. Clone the repository

```bash
git clone https://github.com/YOUR_USERNAME/wikipedia-sciwiki-pipeline.git
cd wikipedia-sciwiki-pipeline
```

### 2. Create a virtual environment (recommended)

```bash
python -m venv venv
source venv/bin/activate   # Linux/Mac
# or: venv\Scripts\activate  # Windows
```

### 3. Install dependencies

```bash
pip install -r requirements.txt
```

### 4. Set up your credentials

```bash
cp .env.example .env
```

Edit `.env` and fill in your keys:

```ini
# Your Gemini API key (required)
GEMINI_API_KEY=AIzaSy...your-key-here

# Optional: multiple keys for uninterrupted translation
# The pipeline automatically rotates to the next key when one
# hits its daily quota. More keys = fewer interruptions.
GEMINI_API_KEYS=key1,key2,key3

# Optional: SciWiki password (if not set, you'll be prompted)
SCIWIKI_PASSWORD=your-password
```

> **Tip:** The free tier of Gemini API allows ~1500 requests/day per key. With 5 keys, you can translate ~7500 articles per day without interruption.

### 5. Create the data directory

```bash
mkdir -p data/raw data/translated
```

---

## Configuration

Edit `config.py` to customize the pipeline for your use case:

### Topics (What to collect)

```python
TOPICS = [
    "Lists of astronomical objects",
    "Lists of chemical compounds",
    "Lists of biology topics",
    # Add your Wikipedia "List of..." pages here
]
```

The collector uses BFS to crawl these pages and discover individual articles. Choose broad topic categories — the collector will follow sub-lists automatically.

### Target Language

```python
TARGET_LANGUAGE = "Bengali"  # Change to: Hindi, Tamil, Telugu, Marathi, etc.
```

### Article ID Range

Each team member should use a non-overlapping ID range:

```python
START_ID = 10001   # Your starting article ID
END_ID   = 11000   # Your ending article ID (inclusive)
MAX_ARTICLES = 1000  # How many articles to collect
```

| Team Member | START_ID | END_ID | Range |
|-------------|----------|--------|-------|
| Member 1    | 10001    | 11000  | 1000  |
| Member 2    | 11001    | 12000  | 1000  |
| Member 3    | 12001    | 13000  | 1000  |
| ...         | ...      | ...    | ...   |

### SciWiki Credentials

```python
SCIWIKI_API_URL  = "https://ltrc.sciwiki.in/api.php"
SCIWIKI_USERNAME = "YourUsername"
```

### Attribution Template

Translate this template into your target language. It is appended to every uploaded article:

```python
ATTRIBUTION_TEMPLATE = """----
''Source:'' Translated from the English Wikipedia article "{english_title}".
''Original article:'' {english_title_url}
''This translation was automatically prepared.''"""
```

---

## Running the Pipeline

### Option A: One command (recommended)

```bash
python run_pipeline.py
```

This runs all four stages in sequence:
1. Collects article titles (skips if already collected)
2. Downloads raw wikitext (skips already downloaded)
3. Translates articles (skips already translated)
4. Uploads to SciWiki (skips already uploaded)

**Run it again** to process the next batch of 500 articles. The pipeline automatically resumes from where it stopped.

### Option B: Translate only (skip upload)

```bash
python run_pipeline.py --skip-upload
```

Useful when you want to translate first and upload later.

### Option C: Run stages individually

```bash
python 01_collect.py      # Step 1: Collect article titles
python 02_download.py     # Step 2: Download raw wikitext
python 03_translate.py    # Step 3: Translate articles
python 04_upload.py       # Step 4: Upload to SciWiki
```

### Stopping and Resuming

- **Safe to stop anytime** — press `Ctrl+C`. Progress is saved automatically.
- **Resume** — just run `python run_pipeline.py` again. It picks up exactly where it left off.
- **Progress file** — stored in `data/pipeline_progress.txt`. Delete it to restart from the beginning.

---

## Pipeline Modules

### 01_collect.py — Article Collection

- Crawls Wikipedia "List of..." pages using Breadth-First Search
- Discovers individual scientific articles linked from list pages
- Filters out stubs (articles with <150 characters)
- Saves results to `data/articles.csv`
- Persists visited pages in `data/visited_pages.txt` to avoid re-crawling

### 02_download.py — Article Download

- Downloads raw MediaWiki wikitext for each article in the CSV
- Saves each article as `data/raw/{article_id}.txt`
- Automatically skips already-downloaded articles

### 03_translate.py — Translation

- Translates articles from English to the target language using Google Gemini API
- Splits large articles into chunks to stay within API token limits
- Rotates through multiple API keys when one hits its daily quota
- Generates a Bengali title alongside each article translation
- Saves translations to `data/translated/{article_id}.txt`
- Saves translated titles to `data/translated/{article_id}_title.txt`

### sanitize.py — Wikitext Sanitization

- Converts Wikipedia-specific templates to plain MediaWiki markup
- SciWiki doesn't have Wikipedia's template library, so this module resolves:
  - Citation templates (`{{cite web}}`, `{{cite journal}}`, etc.)
  - Infoboxes, sidebars, navboxes (removed — they render incorrectly)
  - Coordinate templates, birth/death date templates
  - 30+ other template types
- Repairs broken `<ref>` tags from translation artifacts
- Strips categories and external links sections
- Preserves images (SciWiki uses InstantCommons for Wikipedia images)

### 04_upload.py — Upload to SciWiki

- Logs into SciWiki via the MediaWiki API
- Checks if each page already exists (skips duplicates)
- Uploads sanitized articles with proper attribution
- Retries on connection timeouts (up to 5 attempts)
- Supports `--resume N` to skip first N articles

### run_pipeline.py — Unified Runner

- Orchestrates all stages in sequence
- Tracks progress in `data/pipeline_progress.txt`
- Processes 500 articles per run (configurable)
- Automatically loads password from `.env`

### fill_gaps.py — Gap Filler (Utility)

- Finds articles that were downloaded but not translated (e.g., due to API quota exhaustion)
- Translates and uploads them in one pass

---

## Multi-Batch Processing

To process more than 1000 articles (e.g., 5000), run in batches:

### Batch 1 (Articles 10001-11000)

```python
# In config.py:
START_ID = 10001
END_ID   = 11000
TOPICS = [
    "Lists of astronomical objects",
    "Lists of chemical compounds",
    # ... your first set of topics
]
```

```bash
# Run until all 1000 are done:
python run_pipeline.py   # processes 500
python run_pipeline.py   # processes next 500
```

### Batch 2 (Articles 11001-12000)

```python
# Update config.py:
START_ID = 11001
END_ID   = 12000
TOPICS = [
    "Lists of physics topics",    # Use NEW topics
    "Lists of geology topics",
    # ... different topics to get different articles
]
```

```bash
# Delete progress file to start fresh for new batch:
rm data/pipeline_progress.txt

python run_pipeline.py
python run_pipeline.py
```

> **Important:** Use different TOPICS for each batch to avoid collecting the same articles twice. The collector tracks visited pages across runs, so previously explored topics are automatically skipped.

---

## Troubleshooting

### "API quota exhausted"

The Gemini API has a daily quota per key. Solutions:
- **Add more API keys** to `GEMINI_API_KEYS` in `.env` (from different Google accounts)
- **Wait 24 hours** for the quota to reset
- **Run again** — the pipeline automatically resumes from where it stopped

### "Login failed" on upload

- Check your `SCIWIKI_USERNAME` in `config.py`
- Check your `SCIWIKI_PASSWORD` in `.env`
- Make sure your SciWiki account exists at [ltrc.sciwiki.in](https://ltrc.sciwiki.in)

### "Translation file not found"

Some articles may have failed translation (too large, API error). Run `fill_gaps.py` to retry:

```bash
python fill_gaps.py
```

### Pipeline stuck / not making progress

- Check `data/pipeline_progress.txt` — it shows how many articles have been processed
- Delete it to restart: `rm data/pipeline_progress.txt`
- Check if Gemini API keys are valid

### Articles with broken formatting on SciWiki

The `sanitize.py` module handles most Wikipedia templates, but some complex templates may not resolve correctly. These are typically rare edge cases.

---

## Project Structure

```
wikipedia-sciwiki-pipeline/
├── config.py              # Central configuration (edit this first)
├── 01_collect.py          # Stage 1: Collect article titles from Wikipedia
├── 02_download.py         # Stage 2: Download raw wikitext
├── 03_translate.py        # Stage 3: Translate via Gemini API
├── 04_upload.py           # Stage 4: Upload to SciWiki
├── sanitize.py            # Wikitext sanitization engine
├── run_pipeline.py        # Unified pipeline runner
├── fill_gaps.py           # Utility: retry failed translations
├── requirements.txt       # Python dependencies
├── .env.example           # Template for secrets (copy to .env)
├── .gitignore             # Ignores .env, data/, venv/
└── data/                  # Created at runtime (gitignored)
    ├── articles.csv           # Collected article metadata
    ├── pipeline_progress.txt  # Resume checkpoint
    ├── visited_pages.txt      # BFS crawl history
    ├── raw/                   # Raw English wikitext
    │   ├── 10001.txt
    │   └── ...
    └── translated/            # Translated articles + titles
        ├── 10001.txt
        ├── 10001_title.txt
        └── ...
```

---

## Quick Start (TL;DR)

```bash
# 1. Clone and install
git clone https://github.com/YOUR_USERNAME/wikipedia-sciwiki-pipeline.git
cd wikipedia-sciwiki-pipeline
pip install -r requirements.txt

# 2. Configure
cp .env.example .env
# Edit .env → add your Gemini API key(s) and SciWiki password
# Edit config.py → set your TOPICS, TARGET_LANGUAGE, START_ID, END_ID, SCIWIKI_USERNAME

# 3. Create data directories
mkdir -p data/raw data/translated

# 4. Run!
python run_pipeline.py
```

---

## License

This project is open source and available for academic use. If you use this pipeline, please credit the original authors.

---

## Authors

- **Team:** Sourav Nath, Ameya Purohit, Aditya Narayan Dwivedi, Diganta Sen, Sri Abhinaya
- **Guide:** Prof. Radhika Mamidi, IIIT Hyderabad
- **Coordinator:** Krupal Kasyap
