#%%
#########################################################################
#               Import necessary libraries
#########################################################################
from pathlib import Path
import pathlib
import requests
import polars as pl
import time
import importlib

import data_retrieval_funcs as drf
importlib.reload(drf)

#########################################################################
#               Define Variables
#########################################################################
DOWNLOAD_RAW = False   # True = always re-download, even if files already exist
PAGE = 50_000


#########################################################################
#               Setup Path for outputs
#########################################################################

CURRENT_PATH = pathlib.Path.cwd().resolve()
PROJECT_ROOT = next((p for p in [CURRENT_PATH, *CURRENT_PATH.parents]if (p / "pyproject.toml").exists()),None,)
if PROJECT_ROOT is None:
    raise FileNotFoundError("Could not locate project root.")
RAW_DIR      = PROJECT_ROOT / "data" / "raw" / "nyc"
PARQUET_DIR  = PROJECT_ROOT / "data" / "raw"

RAW_DIR.mkdir(parents=True, exist_ok=True)
PARQUET_DIR.mkdir(parents=True, exist_ok=True)

#########################################################################
#               Download data
#########################################################################

DATASETS = {
    "people": {
        "dsid":         "2sps-j9st",
        "raw_name":     "doing_business_people.csv",
        "parquet_name": "nyc_business.parquet",
    },
    "entities": {
        "dsid":         "72mk-a8z7",
        "raw_name":     "doing_business_entities.csv",
        "parquet_name": "nyc_entities.parquet",
    },
}


for name, cfg in DATASETS.items():
    raw_path = RAW_DIR / cfg["raw_name"]
    pq_path  = PARQUET_DIR / cfg["parquet_name"]

    if not DOWNLOAD_RAW and raw_path.exists() and pq_path.exists():
        print(f"\nSkipping {name}: {raw_path.name} and {pq_path.name} already exist")
        continue

    print(f"\nDownloading {name} ...")
    rows = drf.download(cfg["dsid"],PAGE=PAGE)
    df = pl.DataFrame(rows, infer_schema_length=None)

    df.write_csv(raw_path)
    print(f"  saved raw CSV → {raw_path}")

    df.write_parquet(pq_path)
    print(f"  saved parquet → {pq_path}  ({df.height} rows, {df.width} cols)")
# %%
