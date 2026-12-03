"""
File that retrieves the raw SEC Form d files
by: GSK 11/30/26
"""

#%%
#########################################################################
#               Import necessary libraries
#########################################################################
import httpx
import importlib
import polars as pl
import io
import os
import pathlib
import asyncio
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

from lxml import etree
from data_validation import schema
import data_retrieval_funcs as drf
importlib.reload(schema)
importlib.reload(drf)
# %%
#########################################################################
#               Define Variables
#########################################################################
UA = os.environ["SEC_USER_AGENT"]
SEC_BASE_URL = "https://www.sec.gov"
quarters = ["2025/QTR1","2025/QTR2", "2025/QTR3", "2025/QTR4", "2026/QTR1", "2026/QTR2", "2026/QTR3", "2026/QTR4"]

WRITE_FILES = False  # variable to run first block of clode to store the urls
WRITE_XML = False    # variable to write the xml files 
FILTERED_DATA = True # Use only the past 18 months of data and not all the way to January 2025
CONCURRENCY = 1      # Keep SEC requests sequential
DELAY = .15          # Minimum wait before each SEC request
MAX_429_RETRIES = 3     # 
SAMPLE_N = 1500
SAMPLE_SEED = 42
WINDOW_START = pl.date(2025, 6, 1)   # must match the filter in data_retrieval

#########################################################################
#               Setup Path for outputs
#########################################################################
current_path = pathlib.Path.cwd().resolve()
project_root = next((p for p in [current_path, *current_path.parents]if (p / "pyproject.toml").exists()),None,)
if project_root is None:
    raise FileNotFoundError("Could not locate project root.")
output_path = project_root / "data" / "raw" / "doc_files.parquet"
output_path.parent.mkdir(parents=True, exist_ok=True)
raw_dir = project_root / "data" / "raw" / "xml"
raw_dir.mkdir(parents=True, exist_ok=True)
docs_df = pl.read_parquet(project_root / "data" / "raw" / "doc_files.parquet")

#%%
#########################################################################
#               Load and Save the raw SEC DFs!
#########################################################################
forms_d_dfs = []
with httpx.Client(headers={"User-Agent": UA},timeout=30.0,) as client:
    if WRITE_FILES:
        for quarter in quarters:
            url = (f"{SEC_BASE_URL}/Archives/edgar/full-index/{quarter}/master.idx")
            time.sleep(DELAY)
            response = client.get(url)
            response.raise_for_status()
            content = response.text  #becomes python string
            lines = content.splitlines()    # turn to a list of lines
            header_idx = next(i for i, line in enumerate(lines) if line.startswith("CIK|") )    #row where header is
            if header_idx is None:
                raise ValueError("SEC index header not found.")

            table_content = "\n".join(lines[header_idx:])   #actual where table lives
            df = pl.read_csv(io.StringIO(table_content),separator="|",infer_schema=False, try_parse_dates=True)
            form_d = df.filter(pl.col("Form Type").is_in(["D", "D/A"])) # retrieval of files
            forms_d_dfs.append(form_d)

if WRITE_FILES:
    docs_df = pl.concat(forms_d_dfs) # Combine all quarters
    docs_df = docs_df.with_columns(
        pl.col("Date Filed").str.to_date("%Y-%m-%d"))
    docs_df = docs_df.rename({
        "Company Name": "Company_Name",
        "Form Type": "Form_Type",
        "Date Filed": "Date_Filed"
    }).rename(str.lower)
    schema.SECDocModel.validate(docs_df)
    docs_df.sort(pl.col('date_filed')).write_parquet(output_path)
# %%
if not WRITE_FILES:
    docs_df = pl.read_parquet(output_path)
    schema.SECDocModel.validate(docs_df)

#%%
#########################################################################
#                           Read the URLs now!
#########################################################################
if FILTERED_DATA:
    sample = docs_df.filter(pl.col("date_filed") >= WINDOW_START).sample(n=SAMPLE_N, seed=SAMPLE_SEED)
else:
    sample = docs_df
results = drf.run_sync(
    drf.run(
        sample,
        raw_dir=raw_dir,
        user_agent=UA,
        base_url=SEC_BASE_URL,
        concurrency=CONCURRENCY,
        delay=DELAY,
        max_429_retries=MAX_429_RETRIES,
        write_xml= WRITE_XML
    )
)

if WRITE_XML:
    records, person_rows, failures = [], [], []
    for row, res in zip(sample.iter_rows(named=True), results):
        if isinstance(res, Exception):
            failures.append((row["filename"], repr(res)))
        elif res is None:
            failures.append((row["filename"], "skipped after repeated HTTP 429"))
        elif res[0] is None:
            failures.append((row["filename"], "parse returned None"))
        else:
            rec, ppl = res
            records.append(rec)
            person_rows.extend(ppl)

    filings_df = pl.DataFrame(records)
    persons_df = (
        pl.DataFrame(person_rows)
        if person_rows
        else pl.DataFrame(schema={"accession_number": pl.Utf8, "source": pl.Utf8})
    )

    print(f"filings: {filings_df.shape}  persons: {persons_df.shape}  failures: {len(failures)}")
    if failures:
        for fn, err in failures[:5]:
            print("  FAIL", fn, "->", err)
    if not records:
        raise RuntimeError(
            "No filings were processed; refusing to write empty parquet files."
        )

    # after build_record / build_persons, before writing raw parquet
    schema.FilingsModel.validate(filings_df, allow_superfluous_columns=True)
    schema.PersonsModel.validate(persons_df, allow_superfluous_columns=True)
    filings_df.write_parquet(project_root / "data" / "raw" / "filings.parquet")
    persons_df.write_parquet(project_root / "data" / "raw" / "persons.parquet")
else:
    filings_df = pl.read_parquet(project_root / "data" / "raw" / "filings.parquet")
    persons_df = pl.read_parquet(project_root / "data" / "raw" / "persons.parquet")
    # after build_record / build_persons, before writing raw parquet
    schema.FilingsModel.validate(filings_df, allow_superfluous_columns=True)
    schema.PersonsModel.validate(persons_df, allow_superfluous_columns=True)
#%%
#########################################################################
#               Clean the SEC DFs and save them
#########################################################################
processed_dir = project_root / "data" / "processed"
processed_dir.mkdir(parents=True, exist_ok=True)

filings_clean_path = processed_dir / "filings_clean.parquet"
persons_clean_path = processed_dir / "persons_clean.parquet"


if filings_clean_path.exists() and persons_clean_path.exists():
    filings_clean_df = pl.read_parquet(filings_clean_path)
    persons_clean_df = pl.read_parquet(persons_clean_path)
else:
    filings_clean_df = filings_df.with_columns(
        pl.col("filing_date").str.to_date(format="%Y-%m-%d"),
        pl.col("retrieval_date").str.to_date(format="%Y-%m-%d"),
        pl.col("year_of_inc").cast(pl.Int32, strict=False),
        pl.col("date_of_first_sale").str.to_date(format="%Y-%m-%d", strict=False),
        pl.col("signer_date").str.to_date(format="%Y-%m-%d", strict=False),     
        pl.col("is_amendment").cast(pl.Boolean),
        pl.col("has_non_accredited").cast(pl.Boolean),
        pl.col("num_investors").cast(pl.Int32, strict=False),
        pl.col("min_investment").cast(pl.Float64, strict=False),
        pl.col("total_offering_num").cast(pl.Float64, strict=False),
        pl.col("total_sold_num").cast(pl.Float64, strict=False),
        pl.col("total_remaining_num").cast(pl.Float64, strict=False),
    )

    persons_clean_df = persons_df.with_columns(
        pl.col("date").str.to_date(format="%Y-%m-%d", strict=False),
    )

    filings_clean_df.write_parquet(filings_clean_path)
    persons_clean_df.write_parquet(persons_clean_path)

#%%