"""
Load or retrieve the NYC Department of Small Business Services datasets.
"""

#%%
#########################################################################
#               Import necessary libraries
#########################################################################
from pathlib import Path
import importlib

import polars as pl

import data_retrieval_funcs as drf

importlib.reload(drf)

#%%
#########################################################################
#               Define Variables
#########################################################################
PAGE = 50_000
DATASETS = {
    "people": {
        "dsid": "2sps-j9st",
        "raw_name": "doing_business_people.csv",
        "parquet_name": "nyc_business.parquet",
    },
    "entities": {
        "dsid": "72mk-a8z7",
        "raw_name": "doing_business_entities.csv",
        "parquet_name": "nyc_entities.parquet",
    },
}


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


def run(download=False, project_root=None):
    """Load existing NYC data, optionally downloading it when requested."""
    project_root = _find_project_root(project_root)
    raw_dir = project_root / "data" / "raw" / "nyc"
    parquet_dir = project_root / "data" / "raw"
    datasets = {}

    for name, config in DATASETS.items():
        raw_path = raw_dir / config["raw_name"]
        parquet_path = parquet_dir / config["parquet_name"]

        if not download and parquet_path.is_file():
            datasets[name] = pl.read_parquet(parquet_path)
            print(f"Using cached NYC {name}: {parquet_path}")
            continue

        if not download and raw_path.is_file():
            frame = pl.read_csv(raw_path, infer_schema_length=None)
            parquet_dir.mkdir(parents=True, exist_ok=True)
            frame.write_parquet(parquet_path)
            datasets[name] = frame
            print(f"Converted cached NYC CSV to {parquet_path}")
            continue

        if not download:
            raise FileNotFoundError(
                f"NYC {name} data is missing while downloads are disabled. "
                f"Expected {parquet_path} or {raw_path}."
            )

        print(f"Downloading NYC {name} ...")
        rows = drf.download(config["dsid"], PAGE=PAGE)
        frame = pl.DataFrame(rows, infer_schema_length=None)
        raw_dir.mkdir(parents=True, exist_ok=True)
        parquet_dir.mkdir(parents=True, exist_ok=True)
        frame.write_csv(raw_path)
        frame.write_parquet(parquet_path)
        print(
            f"Saved NYC {name}: {frame.height} rows, {frame.width} columns "
            f"({parquet_path})"
        )
        datasets[name] = frame

    return datasets["people"], datasets["entities"]


if __name__ == "__main__":
    run()
