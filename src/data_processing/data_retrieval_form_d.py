"""
Retrieve and clean SEC Form D data.
"""

#%%
#########################################################################
#               Import necessary libraries
#########################################################################
import importlib
import io
import os
import pathlib
import time

import httpx
import polars as pl

from data_validation import schema
import data_retrieval_funcs as drf

importlib.reload(schema)
importlib.reload(drf)

#%%
#########################################################################
#               Define Variables
#########################################################################
SEC_BASE_URL = "https://www.sec.gov"
QUARTERS = [
    "2025/QTR1",
    "2025/QTR2",
    "2025/QTR3",
    "2025/QTR4",
    "2026/QTR1",
    "2026/QTR2",
    "2026/QTR3",
    "2026/QTR4",
]
FILTERED_DATA = True
CONCURRENCY = 1
DELAY = 0.15
MAX_429_RETRIES = 3
SAMPLE_N = 1500
SAMPLE_SEED = 42
WINDOW_START = pl.date(2025, 6, 1)


def _find_project_root(project_root=None):
    if project_root is not None:
        return pathlib.Path(project_root).resolve()
    current_path = pathlib.Path.cwd().resolve()
    project_root = next(
        (path for path in [current_path, *current_path.parents] if (path / "pyproject.toml").exists()),
        None,
    )
    if project_root is None:
        raise FileNotFoundError("Could not locate project root.")
    return project_root


def _get_user_agent(required):
    user_agent = os.environ.get("SEC_USER_AGENT")
    if required and not user_agent:
        raise RuntimeError(
            "SEC_USER_AGENT must be set before enabling SEC downloads. "
            "For example: $env:SEC_USER_AGENT = 'Your Name you@example.com'"
        )
    return user_agent or "offline-cache-only"


def _load_doc_files(project_root, download_index, user_agent):
    output_path = project_root / "data" / "raw" / "doc_files.parquet"
    if not download_index:
        if not output_path.is_file():
            raise FileNotFoundError(
                f"SEC index cache is missing while downloads are disabled: {output_path}"
            )
        docs_df = pl.read_parquet(output_path)
        schema.SECDocModel.validate(docs_df)
        return docs_df

    forms_d_dfs = []
    with httpx.Client(headers={"User-Agent": user_agent}, timeout=30.0) as client:
        for quarter in QUARTERS:
            url = f"{SEC_BASE_URL}/Archives/edgar/full-index/{quarter}/master.idx"
            time.sleep(DELAY)
            response = client.get(url)
            response.raise_for_status()
            lines = response.text.splitlines()
            header_idx = next(
                (index for index, line in enumerate(lines) if line.startswith("CIK|")),
                None,
            )
            if header_idx is None:
                raise ValueError(f"SEC index header not found in {url}")

            table_content = "\n".join(lines[header_idx:])
            df = pl.read_csv(
                io.StringIO(table_content),
                separator="|",
                infer_schema=False,
                try_parse_dates=True,
            )
            forms_d_dfs.append(
                df.filter(pl.col("Form Type").is_in(["D", "D/A"]))
            )

    if not forms_d_dfs:
        raise RuntimeError("SEC index retrieval returned no Form D rows.")

    docs_df = (
        pl.concat(forms_d_dfs)
        .with_columns(pl.col("Date Filed").str.to_date("%Y-%m-%d"))
        .rename(
            {
                "Company Name": "Company_Name",
                "Form Type": "Form_Type",
                "Date Filed": "Date_Filed",
            }
        )
        .rename(str.lower)
        .sort("date_filed")
    )
    schema.SECDocModel.validate(docs_df)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    docs_df.write_parquet(output_path)
    return docs_df


def _load_filing_records(project_root, sample, download_filings, user_agent):
    raw_dir = project_root / "data" / "raw"
    filings_path = raw_dir / "filings.parquet"
    persons_path = raw_dir / "persons.parquet"

    if not download_filings:
        missing_paths = [
            path for path in (filings_path, persons_path) if not path.is_file()
        ]
        if missing_paths:
            raise FileNotFoundError(
                "SEC filing caches are missing while downloads are disabled: "
                + ", ".join(str(path) for path in missing_paths)
            )
        filings_df = pl.read_parquet(filings_path)
        persons_df = pl.read_parquet(persons_path)
    else:
        raw_xml_dir = raw_dir / "xml"
        raw_xml_dir.mkdir(parents=True, exist_ok=True)
        results = drf.run_sync(
            drf.run(
                sample,
                raw_dir=raw_xml_dir,
                user_agent=user_agent,
                base_url=SEC_BASE_URL,
                concurrency=CONCURRENCY,
                delay=DELAY,
                max_429_retries=MAX_429_RETRIES,
                write_xml=True,
            )
        )

        records, person_rows, failures = [], [], []
        for row, result in zip(sample.iter_rows(named=True), results):
            if isinstance(result, Exception):
                failures.append((row["filename"], repr(result)))
            elif result is None:
                failures.append((row["filename"], "skipped after repeated HTTP 429"))
            elif result[0] is None:
                failures.append((row["filename"], "parse returned None"))
            else:
                record, people = result
                records.append(record)
                person_rows.extend(people)

        if not records:
            raise RuntimeError(
                "No filings were processed; refusing to write empty parquet files."
            )

        filings_df = pl.DataFrame(records)
        persons_df = (
            pl.DataFrame(person_rows)
            if person_rows
            else pl.DataFrame(
                schema={"accession_number": pl.String, "source": pl.String}
            )
        )
        if failures:
            print(f"SEC records with failures: {len(failures)}")
            for filename, error in failures[:5]:
                print(f"  FAIL {filename} -> {error}")

        schema.FilingsModel.validate(
            filings_df, allow_superfluous_columns=True
        )
        schema.PersonsModel.validate(
            persons_df, allow_superfluous_columns=True
        )
        filings_df.write_parquet(filings_path)
        persons_df.write_parquet(persons_path)

    schema.FilingsModel.validate(filings_df, allow_superfluous_columns=True)
    schema.PersonsModel.validate(persons_df, allow_superfluous_columns=True)
    return filings_df, persons_df


def _clean_and_save(project_root, filings_df, persons_df):
    processed_dir = project_root / "data" / "processed"
    processed_dir.mkdir(parents=True, exist_ok=True)
    filings_clean_path = processed_dir / "filings_clean.parquet"
    persons_clean_path = processed_dir / "persons_clean.parquet"

    if filings_clean_path.is_file() and persons_clean_path.is_file():
        return pl.read_parquet(filings_clean_path), pl.read_parquet(persons_clean_path)

    filings_clean_df = filings_df.with_columns(
        pl.col("filing_date").cast(pl.String).str.to_date("%Y-%m-%d"),
        pl.col("retrieval_date").cast(pl.String).str.to_date("%Y-%m-%d"),
        pl.col("year_of_inc").cast(pl.Int32, strict=False),
        pl.col("date_of_first_sale")
        .cast(pl.String)
        .str.to_date("%Y-%m-%d", strict=False),
        pl.col("signer_date").cast(pl.String).str.to_date("%Y-%m-%d", strict=False),
        pl.col("is_amendment").cast(pl.Boolean),
        pl.col("has_non_accredited").cast(pl.Boolean),
        pl.col("num_investors").cast(pl.Int32, strict=False),
        pl.col("min_investment").cast(pl.Float64, strict=False),
        pl.col("total_offering_num").cast(pl.Float64, strict=False),
        pl.col("total_sold_num").cast(pl.Float64, strict=False),
        pl.col("total_remaining_num").cast(pl.Float64, strict=False),
    )
    persons_clean_df = persons_df.with_columns(
        pl.col("date").cast(pl.String).str.to_date("%Y-%m-%d", strict=False)
    )
    filings_clean_df.write_parquet(filings_clean_path)
    persons_clean_df.write_parquet(persons_clean_path)
    return filings_clean_df, persons_clean_df


def run(download_index=False, download_filings=False, project_root=None):
    """Load cached SEC records, or retrieve them when explicitly enabled."""
    project_root = _find_project_root(project_root)
    user_agent = _get_user_agent(download_index or download_filings)
    docs_df = _load_doc_files(project_root, download_index, user_agent)

    if FILTERED_DATA:
        eligible = docs_df.filter(pl.col("date_filed") >= WINDOW_START)
        if eligible.height < SAMPLE_N:
            raise RuntimeError(
                f"Expected at least {SAMPLE_N} SEC filings after "
                f"{WINDOW_START}, found {eligible.height}."
            )
        sample = eligible.sample(n=SAMPLE_N, seed=SAMPLE_SEED)
    else:
        sample = docs_df

    filings_df, persons_df = _load_filing_records(
        project_root, sample, download_filings, user_agent
    )
    filings_clean_df, persons_clean_df = _clean_and_save(
        project_root, filings_df, persons_df
    )
    print(
        f"SEC data ready: {filings_clean_df.height} filings, "
        f"{persons_clean_df.height} person/source rows "
        f"(downloads enabled: {download_index or download_filings})"
    )
    return filings_clean_df, persons_clean_df


if __name__ == "__main__":
    run()
