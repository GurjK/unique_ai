# Wealth Graph case study

This repository contains the SEC Form D collection and enrichment workflow, the combined issuer/person dataset, and the Part 1-4 deliverables. Note that the entire envirionment is reproducible by using uv. However, the entire envirionment could also be reproduced by using any environment and the required libararies listed in the pyproject.toml file.

## Run the workflow

If you do not have `uv` installed, install it on Windows using PowerShell:

```powershell
winget install --id=astral-sh.uv -e
```

Restart your terminal if needed, then check the installation with `uv --version`.
For other installation methods and operating systems, see the [official uv installation guide](https://docs.astral.sh/uv/getting-started/installation/).

From the repository root (unique_ai main folder), run:

```powershell
uv run python main.py
```

On the first run, `uv` creates the project environment and installs the required dependencies.

The configured `unique-ai` command also runs the same pipeline:

```powershell
uv run unique-ai
```

The default configuration in `main.py` has all SEC, GLEIF, and NYC downloads and refreshes turned off. The workflow reads the included cached data and will stop with a clear missing-file error instead of reaching the network if a required cache is absent.

## Download controls

Change the corresponding values in `RUN_CONFIG` in `main.py` only when a refresh is intended:

- `sec_download_index`: retrieve the SEC quarterly Form D index files.
- `sec_download_filings`: retrieve and parse the selected SEC Form D XML filings.
- `gleif_download`: allow GLEIF API retrieval if no matching completed local run is available.
- `gleif_refresh`: refresh GLEIF results; requires `gleif_download` to also be `True`.
- `nyc_download`: retrieve both NYC Doing Business datasets.

Set an SEC-compliant user agent before enabling either SEC download:

```powershell
$env:SEC_USER_AGENT = "Your Name you@example.com"
```

The SEC_USER_AGENT is just for identification services and no login is needed staying within the scope of the project.

Downloads may take time and can be rate-limited by the source providers. The SEC stage includes retry handling for HTTP 429 responses; GLEIF retrieval uses local response caches and bounded requests. Do not enable refresh flags just to run the analysis.

## Folder Structure
There are a few key folders for this project
- src: contains 4 folders
  - unique_ai: folder to allow the codebase to be run in one button
  - data_validation: where schema validation lives for the SEC data
  - data_processing: where code lives that downloads the live data and stores it in the data folder
  - analysis: where code lives to produce the final deliverables for the project
- data: Within data lies 3 additonal folders
  - outputs: where final outputs that are deliverables live
  - processed: Where processed data which combines or edits the raw data sources is stored
  - raw: Where raw files from SEC, NYC Open Data, and glief are stored

## Inputs and outputs


The pipeline uses these cached inputs:

- SEC: `data/raw/doc_files.parquet`, `data/raw/filings.parquet`, `data/raw/persons.parquet`
- Clean SEC data: `data/processed/filings_clean.parquet`, `data/processed/persons_clean.parquet`
- GLEIF: `data/raw/gleif_records.parquet` and local run/cache files under `data/raw/gleif`
- NYC: `data/raw/nyc_business.parquet`, `data/raw/nyc_entities.parquet`

The main derived outputs are:

- `data/processed/all_sources_combined.parquet` — combined Form D, GLEIF, and NYC records for a triangular source.
- `data/outputs/part3_labeled_50.csv` — the 50-record hand-labeled evaluation sample.
- `data/outputs/part3_classified.parquet` — classified filings with manual labels attached where available.
- `data/outputs/part_4_scored_reviewed.csv` — the reviewed 30-person Part 4 deliverable. The pipeline preserves this file and does not regenerate or overwrite it.

The Part 1 coverage table and Part 3 classification/evaluation results print to the terminal when the pipeline runs. `Writeup.md` is the final writeup for this project. An additional, writeup highlighting key limitations or modelling decisions exists in  `Decisions.md`

## Common issues

- **Missing cache with downloads disabled:** check the expected path in the error message. Either restore the required project data or deliberately enable the matching download setting in `main.py`.
- **SEC user-agent error:** set `SEC_USER_AGENT` in the same PowerShell session before enabling SEC downloads.
- **GLEIF refresh requested without downloads:** set `gleif_download` to `True` too, or leave both flags off to use cached results.
- **Part 3 label validation error:** `data/outputs/part3_labeled_50.csv` may contain inaccurate labels as time was running out and this needed to be completed. Use help of an agent to get this work done. 
- **Part 4 analysis**: `data/outputs/part_4_scored_reviewed.csv` may not be accurate since time was running out and I needed to use an agent to get this done.
- **API rate limits or source changes:** keep the default offline settings for analysis; when retrieving new data, rerun only with an explicit download setting and inspect the source-stage output.

## Key Deliverable location

In summary, the main deliverables required can be found in the following locations:
- **Part 1 Coverage Table**: Printed when running the code
- **Part 2 repository**: Completed by running the code with a single command as listed earlier in the readme. The combination of the three datasets raw 
- **Part 3, Classifier and 50 records**: The classifer can be found in the `Writeup.md` and a summary of it is printed when running the code, the 50 records are in `data/outputs/part3_labeled_50.csv`, the measured precision and recall are printed when running code, and the pattern I could not solve is in the `Writeup.md`
- **Part 4, CSV with 30 records**: the 30 records are located in `data/outputs/part_4_scored_reviewed.csv` 
- **Writeup**: `Writeup.md` and `Writeup.pdf`
