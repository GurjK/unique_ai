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
API_URL = "https://api.gleif.org/api/v1"
BATCH_SIZE = 40
PAGE_SIZE = 200
MAX_PAGES = 50
DELAY = 1.5


def _find_project_root(project_root=None):
    if project_root is not None:
        return Path(project_root).resolve()
    current_path = Path.cwd().resolve()
    project_root = next(
        (
            path
            for path in [current_path, *current_path.parents]
            if (path / "pyproject.toml").exists()
        ),
        None,
    )
    if project_root is None:
        raise FileNotFoundError("Could not locate project root.")
    return project_root


def run(download=False, refresh=False, limit=None, project_root=None):
    """Use cached GLEIF records unless an API download is explicitly enabled."""
    project_root = _find_project_root(project_root)
    input_path = project_root / "data" / "processed" / "filings_clean.parquet"
    if not input_path.is_file():
        input_path = project_root / "data" / "raw" / "filings.parquet"
    if not input_path.is_file():
        raise FileNotFoundError(
            "Could not find processed or raw SEC filings needed for GLEIF."
        )

    output_dir = project_root / "data" / "raw" / "gleif"
    cache_dir = output_dir / "cache"
    records_path = project_root / "data" / "raw" / "gleif_records.parquet"
    filings = pl.read_parquet(input_path)
    entities = drf.build_unique_entities(filings)
    if limit is not None:
        entities = entities[:limit]
    print(f"GLEIF input: {input_path}")
    print(f"Filings: {filings.height}; unique entities selected: {len(entities)}")

    if refresh and not download:
        raise ValueError("GLEIF refresh requires download=True.")

    if not download and records_path.is_file():
        records = pl.read_parquet(records_path)
        print(f"Using cached GLEIF records {records_path}")
        return records

    completed_run = (
        None if refresh else drf.find_completed_run(entities, output_dir)
    )
    if completed_run is not None:
        all_records = drf.read_full_records(completed_run)
        index_path = completed_run / "entity_match_index.json"
        completed_index = json.loads(index_path.read_text(encoding="utf-8"))
        drf.save_records_table(all_records, completed_index, records_path)
        print(f"Using completed local GLEIF run {completed_run}")
        return pl.read_parquet(records_path)

    if not download:
        raise FileNotFoundError(
            "GLEIF records are missing and downloads are disabled. "
            f"Expected {records_path} or a matching completed run under {output_dir}."
        )

    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_dir = output_dir / "runs" / run_id
    drf.run_retrieval(
        entities,
        run_dir=run_dir,
        cache_dir=cache_dir,
        batch_size=BATCH_SIZE,
        api_url=API_URL,
        records_path=records_path,
        input_path=input_path,
        delay=DELAY,
        refresh=refresh,
        page_size=PAGE_SIZE,
        max_pages=MAX_PAGES,
    )
    return pl.read_parquet(records_path)


if __name__ == "__main__":
    run()
