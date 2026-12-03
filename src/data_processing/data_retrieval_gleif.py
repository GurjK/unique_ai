"""
Retrieve GLEIF LEI records for unique Form D issuer entities.
"""

#%%
#########################################################################
#               Import necessary libraries
#########################################################################
from datetime import datetime, timezone
from pathlib import Path
import importlib
import json

import polars as pl

import data_retrieval_funcs as drf
importlib.reload(drf)

#%%
#########################################################################
#               Define Variables
#########################################################################
CURRENT_PATH = Path.cwd().resolve()
PROJECT_ROOT = next(
    (
        path
        for path in [CURRENT_PATH, *CURRENT_PATH.parents]
        if (path / "pyproject.toml").exists()
    ),
    None,
)
if PROJECT_ROOT is None:
    raise FileNotFoundError("Could not locate project root.")

API_URL = "https://api.gleif.org/api/v1"
INPUT_PATH = PROJECT_ROOT / "data" / "processed" / "filings_clean.parquet"
if not INPUT_PATH.exists():
    INPUT_PATH = PROJECT_ROOT / "data" / "raw" / "filings.parquet"

OUTPUT_DIR = PROJECT_ROOT / "data" / "raw" / "gleif"
RUN_ID = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
RUN_DIR = OUTPUT_DIR / "runs" / RUN_ID
CACHE_DIR = OUTPUT_DIR / "cache"
RECORDS_PATH = PROJECT_ROOT / "data" / "raw" / "gleif_records.parquet"

LIMIT = None  # Set a number to run a small test.
REFRESH = False
BATCH_SIZE = 40
PAGE_SIZE = 200
MAX_PAGES = 50
DELAY = 1.5

#%%
#########################################################################
#               Read filings and create unique issuer list
#########################################################################
if not INPUT_PATH.exists():
    raise FileNotFoundError("Could not find processed or raw filings parquet.")

filings = pl.read_parquet(INPUT_PATH)
entities = drf.build_unique_entities(filings)

if LIMIT is not None:
    entities = entities[:LIMIT]

print(f"Input: {INPUT_PATH}")
print(f"Filings: {filings.height}; unique entities selected: {len(entities)}")

#%%
#########################################################################
#               Reuse completed GLEIF results when available
#########################################################################
completed_run = (
    None if REFRESH else drf.find_completed_run(entities, OUTPUT_DIR)
)
if completed_run is not None:
    all_records = drf.read_full_records(completed_run)
    completed_index = json.loads(
        (completed_run / "entity_match_index.json").read_text(encoding="utf-8")
    )
    drf.save_records_table(all_records, completed_index, RECORDS_PATH)
    print(f"Skipped GLEIF downloads; using completed run {completed_run}")
else:
    drf.run_retrieval(
        entities,
        run_dir=RUN_DIR,
        cache_dir=CACHE_DIR,
        batch_size=BATCH_SIZE,
        api_url=API_URL,
        records_path=RECORDS_PATH,
        input_path=INPUT_PATH,
        delay=DELAY,
        refresh=REFRESH,
        page_size=PAGE_SIZE,
        max_pages=MAX_PAGES,
    )
#%%