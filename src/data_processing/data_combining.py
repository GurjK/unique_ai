"""
Combine Form D, GLEIF, and NYC records into one dataset.
"""

#%%
#########################################################################
#               Import necessary libraries
#########################################################################
from pathlib import Path
import hashlib
import importlib

import polars as pl

import data_retrieval_funcs as drf
importlib.reload(drf)

#%%
#########################################################################
#               Setup paths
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

PROCESSED_DIR = PROJECT_ROOT / "data" / "processed"
RAW_DIR = PROJECT_ROOT / "data" / "raw"

FILINGS_PATH = PROCESSED_DIR / "filings_clean.parquet"
PERSONS_PATH = PROCESSED_DIR / "persons_clean.parquet"
GLEIF_PATH = RAW_DIR / "gleif_records.parquet"
NYC_BUSINESS_PATH = RAW_DIR / "nyc_business.parquet"
NYC_ENTITIES_PATH = RAW_DIR / "nyc_entities.parquet"

FINAL_PATH = PROCESSED_DIR / "all_sources_combined.parquet"

INPUT_PATHS = (
    FILINGS_PATH,
    PERSONS_PATH,
    GLEIF_PATH,
    NYC_BUSINESS_PATH,
    NYC_ENTITIES_PATH,
)
missing_paths = [path for path in INPUT_PATHS if not path.is_file()]
if missing_paths:
    raise FileNotFoundError(
        "Missing input parquet files: "
        + ", ".join(str(path) for path in missing_paths)
    )

#%%
#########################################################################
#               Load source data
#########################################################################
filings_df = pl.read_parquet(FILINGS_PATH)
persons_df = pl.read_parquet(PERSONS_PATH)
gleif_records_df = pl.read_parquet(GLEIF_PATH)
nyc_business_df = pl.read_parquet(NYC_BUSINESS_PATH)
nyc_entities_df = pl.read_parquet(NYC_ENTITIES_PATH)

#%%
#########################################################################
#               Step 1: Join filings to persons by accession number
#########################################################################
filings_persons_df = filings_df.join(
    persons_df,
    on="accession_number",
    how="left",
)

#%%
#########################################################################
#               Step 2: Left join GLEIF records by entity ID
#########################################################################
entity_ids = [
    hashlib.sha256(
        f"{drf.normalize(name)}|{drf.normalize(jurisdiction)}".encode("utf-8")
    ).hexdigest()[:20]
    for name, jurisdiction in zip(
        filings_persons_df["issuer_name"].to_list(),
        filings_persons_df["jurisdiction_of_inc"].to_list(),
    )
]
filings_persons_df = filings_persons_df.with_columns(
    pl.Series("entity_id", entity_ids)
)

gleif_for_join = gleif_records_df.rename(
    {
        "issuer_name": "gleif_source_issuer_name",
        "jurisdiction_of_inc": "gleif_source_jurisdiction",
    }
).with_columns(pl.lit(True).alias("_in_gref"))
filings_persons_gleif_df = filings_persons_df.join(
    gleif_for_join,
    on="entity_id",
    how="left",
).with_columns(
    pl.col("_in_gref").fill_null(False).alias("in_gref")
).drop("_in_gref")

if (
    filings_persons_gleif_df["accession_number"].n_unique()
    != filings_df["accession_number"].n_unique()
):
    raise RuntimeError("The GLEIF left join unexpectedly dropped Form D filings.")

#%%
#########################################################################
#               Step 3: Keep New York issuer addresses
#########################################################################
ny_filings_df = filings_persons_gleif_df.filter(
    pl.col("issuer_state").str.to_uppercase() == "NY"
)

#%%
#########################################################################
#               Step 4: Join Form D people to NYC business records
#########################################################################
related_person_name = pl.when(
    pl.col("first_name").is_not_null()
    & ~pl.col("first_name").str.to_uppercase().is_in(["-", "N/A", "NA"])
    & pl.col("last_name").is_not_null()
).then(
    pl.concat_str(
        ["first_name", "middle_name", "last_name"],
        separator=" ",
        ignore_nulls=True,
    )
)
signature_person_name = pl.coalesce(
    ["name", "signature_name"]
).str.replace(r"(?i)^/s/\s*", "")

ny_filings_person_keys = ny_filings_df.with_columns(
    pl.when(pl.col("source") == "related_person")
    .then(related_person_name)
    .otherwise(signature_person_name)
    .map_elements(drf.normalize, return_dtype=pl.String)
    .alias("person_match_key")
)

nyc_business_for_join = nyc_business_df.with_columns(
    pl.when(
        pl.col("person_name_first").is_not_null()
        & pl.col("person_name_last").is_not_null()
    )
    .then(
        pl.concat_str(
            [
                "person_name_first",
                "person_name_middle",
                "person_name_last",
                "person_name_suffix",
            ],
            separator=" ",
            ignore_nulls=True,
        )
    )
    .otherwise(None)
    .map_elements(drf.normalize, return_dtype=pl.String)
    .alias("person_match_key"),
    pl.col("organization_name")
    .map_elements(drf.normalize, return_dtype=pl.String)
    .alias("organization_match_key"),
    pl.lit(True).alias("_in_nyc_business"),
)

ny_filings_nyc_business_df = ny_filings_person_keys.join(
    nyc_business_for_join,
    on="person_match_key",
    how="left",
    suffix="_nyc",
).with_columns(
    pl.col("_in_nyc_business").fill_null(False).alias("in_nyc_business")
).drop("_in_nyc_business")

#%%
#########################################################################
#               Step 5: Add NYC entity details by organization name
#########################################################################
nyc_entities_for_join = nyc_entities_df.with_columns(
    pl.col("organization_name")
    .map_elements(drf.normalize, return_dtype=pl.String)
    .alias("organization_match_key"),
    pl.lit(True).alias("_in_nyc_entities"),
).rename(
    {
        "organization_name": "nyc_entity_name",
        "doing_business_start_date": "entity_doing_business_start_date",
    }
)

combined_df = ny_filings_nyc_business_df.join(
    nyc_entities_for_join,
    on="organization_match_key",
    how="left",
    suffix="_entity",
).with_columns(
    pl.col("_in_nyc_entities").fill_null(False).alias("in_nyc_entities")
).drop("_in_nyc_entities")

#%%
#########################################################################
#               Step 6: Combine NYC-enriched NY rows with all other rows
########################################################################
non_ny_filings_df = filings_persons_gleif_df.filter(
    pl.col("issuer_state").is_null()
    | (pl.col("issuer_state").str.to_uppercase() != "NY")
).with_columns(
    pl.lit(False).alias("in_nyc_business"),
    pl.lit(False).alias("in_nyc_entities"),
)

final_df = pl.concat(
    [non_ny_filings_df, combined_df],
    how="diagonal_relaxed",
)

if final_df["accession_number"].n_unique() != filings_df["accession_number"].n_unique():
    raise RuntimeError("The final concatenation unexpectedly dropped Form D filings.")

final_df.write_parquet(FINAL_PATH)

#%%
#########################################################################
#               Summary: Distinct Form D filings
#########################################################################
nyc_business_matches = ny_filings_nyc_business_df.filter(
    pl.col("in_nyc_business")
)
nyc_entity_matches = combined_df.filter(pl.col("in_nyc_entities"))

summary_rows = [
    ("Starting Form D records", filings_df["accession_number"].n_unique()),
    (
        "Records with a GLEIF match",
        filings_persons_gleif_df.filter(pl.col("in_gref"))[
            "accession_number"
        ].n_unique(),
    ),
    ("NY-state records", ny_filings_df["accession_number"].n_unique()),
    (
        "NY records with an NYC business match",
        nyc_business_matches["accession_number"].n_unique(),
    ),
    (
        "NY records with an NYC entity match",
        nyc_entity_matches["accession_number"].n_unique(),
    ),
]

summary_df = pl.DataFrame(
    summary_rows,
    schema=["Metric", "Distinct Form D records"],
    orient="row",
)

print("###########################################################################################")
print("PART 2 SUMMARY FOR COMBINING SEC FORM D, NYC OPEN DATA, AND OPEN GREIF SOURCES")
print("###########################################################################################")
print("Summary (counts are distinct accession numbers)")
for metric, count in summary_df.iter_rows():
    print(f"{metric:<42} {count:>6}") 

#%%