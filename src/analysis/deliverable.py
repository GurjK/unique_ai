"""
Analysis.py
For all parts!
"""

#%%
#########################################################################
#               Import necessary libraries
#########################################################################
import polars as pl
import pathlib
import polars.selectors as cs

#########################################################################
#               Read in files
#########################################################################
current_path = pathlib.Path.cwd().resolve()
project_root = next((p for p in [current_path, *current_path.parents]if (p / "pyproject.toml").exists()),None,)
if project_root is None:
    raise FileNotFoundError("Could not locate project root.")

persons_df = pl.read_parquet(project_root / "data" / "processed" / "persons_clean.parquet")
filings_df = pl.read_parquet(project_root / "data" / "processed" / "filings_clean.parquet")

#%%

#########################################################################
#                           Part 1 files!
#########################################################################
ENTITY_TOKENS = [
    # US legal suffixes
    "llc", r"l\.l\.c", "lp", r"l\.p", "llp", "inc", "corp", "corporation",
    "ltd", "limited", "trust", "reit", "pbc",
    # fund / investment words
    "fund", "partners", "partnership", "holdings", "capital", "management",
    "investments", "general partner", "gp",
    # non-US legal suffixes
    "gmbh", "sarl", "sas", "scsp", r"s\.a\.? ?r\.?l", r"s\.a\.",
    "lux", "luxembourg",
    # institutions
    "university", "college", "insurance", "company",
    # titles
    "the ", r"rt\.?", r"hon\.?", "earl", "sir", "dame", "lord",
]

# word-bounded tokens (the \b? allows a trailing dot/punct)
_bounded = r"\b(?:" + "|".join(ENTITY_TOKENS) + r")\b?"

# tokens that start with non-word chars can't use leading \b
_special = r"&\s*co\.?"

ENTITY_PATTERN = _bounded + "|" + _special

def looks_like_entity(col):
    return (
        col.str.to_lowercase()
           .str.strip_chars()
           .str.contains(ENTITY_PATTERN)
           .fill_null(False)
    )

name_cols = [pl.col("first_name"), pl.col("middle_name"), pl.col("last_name")]

persons_df_new = persons_df.with_columns(
    pl.any_horizontal([looks_like_entity(c) for c in name_cols]).alias("is_entity_heuristic"),
)


# number of filings-- this is unique identifier
n_filings = filings_df.unique('accession_number').height

# number of unique cik
n_unique_cik = filings_df.unique('issuer_cik').height

# breakdown by state of registration and entity type
state_breakdown = filings_df.group_by('jurisdiction_of_inc','entity_type'
).agg(
    pl.col('accession_number').n_unique().alias('number_of_files'),
    pl.col('issuer_cik').n_unique().alias('number_of_ciks')
)

state_breakdown_2 = filings_df.group_by('issuer_state','entity_type'
).agg(
    pl.col('accession_number').n_unique().alias('number_of_files'),
    pl.col('issuer_cik').n_unique().alias('number_of_ciks')
)

# Share of filing where you can identify and sources
individuals = persons_df_new.group_by('accession_number','source').agg(
    pl.len()
).pivot(
    on='source',
    index='accession_number',
    values='len'
).rename({
    'signature_block':'total_signatures',
    'related_person': 'total_related_persons'
})

# related persons only
related_persons = persons_df_new.filter(pl.col('source') == 'related_person'
    ).select(cs.by_name(['accession_number', 'first_name', 'middle_name', 'last_name', 'is_entity_heuristic'])).group_by(
        pl.col('accession_number', 'is_entity_heuristic')
    ).agg(
        pl.len()
    ).pivot(
    on='is_entity_heuristic',
    index='accession_number',
    values='len'
    ).fill_null(0).rename(
        {
            'true':'n_entity_related',
            'false':'n_person_related'
        }
    )

final_table = individuals.join(
    related_persons,
    on='accession_number',
    how = 'left',
    validate='1:1'
)


n_related = final_table.filter(pl.col('n_person_related') > 0).height
n_sig_only = final_table.filter((pl.col('n_person_related').fill_null(0) == 0)& (pl.col('total_signatures').fill_null(0) > 0)).height
n_any = final_table.filter((pl.col('n_person_related').fill_null(0) > 0)| (pl.col('total_signatures').fill_null(0) > 0)).height
total = n_filings

#%%
#########################################################################
#   Part 1 — 4. Share where the issuer looks like an operating company
#########################################################################
# Not computed with a separate rule. Part 1 item 4 uses the Part 3
# classifier (rules_classification == "operating") so the write-up quotes
# one number from one rule set. The Part 1 deliverable is printed at the
# end of Part 3 section 5, once the classifier has run.


# %%
#########################################################################
#   Part 3 — Separate operating companies from vehicles
#########################################################################

# ============================================================
# 1. NORMALIZATION
# ============================================================
def norm(expr: pl.Expr) -> pl.Expr:
    return (
        expr.cast(pl.String)
        .fill_null("")
        .str.to_lowercase()
        .str.replace_all(r"[^a-z0-9 ]", " ")
        .str.replace_all(r"\s+", " ")
        .str.strip_chars()
    )


# ============================================================
# 2. BASE FRAME + NORMALIZED COLUMNS
# ============================================================
base = filings_df.with_columns(
    norm(pl.col("issuer_name")).alias("name_normalized"),
    norm(pl.col("use_of_proceeds_clarification")).alias("use_normalized"),
    norm(pl.col("investment_fund_type")).alias("fund_type_normalized"),
    norm(pl.col("industry")).alias("industry_normalized"),
    norm(pl.col("size_range")).alias("size_range_normalized"),
)


# ============================================================
# 3. SIGNAL COLUMNS
# ============================================================
base = base.with_columns(
    # --- fund signals (structured)
    (
        pl.col("is_pooled_fund").fill_null(False)
        | pl.col("is_40_act").fill_null(False)
        | (pl.col("fund_type_normalized") != "")
        | (pl.col("industry_normalized") == "pooled investment fund")
    ).alias("fund_indicator"),

    pl.col("federal_exemptions")
    .list.eval(
        pl.element().cast(pl.String).str.to_uppercase().str.starts_with("3C")
    )
    .list.any().fill_null(False).alias("has_3c"),

    # --- SPV signal (name)
    pl.col("name_normalized").str.contains(r"\b(?:spv|special purpose|syndicate|feeder|co invest|coinvest)\b").alias("explicit_spv_name"),

    # --- fund / manager signal (name)
    pl.col("name_normalized").str.contains(r"\b(?:fund|funds|private equity|venture capital|asset management|investment management)\b").alias("fund_name"),

    # --- holding signal (name)
    pl.col("name_normalized").str.contains(r"\b(?:holdings|holding|holdco)\b").alias("holding_name"),

    # --- operating evidence: Item 10 language
    pl.col("use_normalized")
    .str.contains(
        r"\b(?:working capital|operations|operating expenses|"
        r"payroll|inventory|equipment|product development|"
        r"expansion|research and development|manufacturing)\b"
    )
    .alias("operating_use_signal"),

    ((pl.col("size_range_type") == "revenue")
    & ~pl.col("size_range_normalized").is_in(["", "no revenues", "decline to disclose", "not applicable"]))
    .fill_null(False)
    .alias("revenue_reported"),

    (pl.col("industry_normalized") != "").alias("has_industry"),
)

base = base.with_columns(
    (pl.col("fund_indicator") | pl.col("has_3c")).alias("strong_fund_signal"),
    (pl.col("operating_use_signal") | pl.col("revenue_reported")).alias("operating_evidence"),
)


# ============================================================
# 4. HIERARCHICAL CLASSIFIER (one rule name per row; class derives from it)
# ============================================================
RULE_TO_CLASS = {
    "explicit_spv_or_syndicate_name":               "spv",
    "fund_indicator_and_3c":                        "fund_mgmt",
    "sec_fund_indicator":                           "fund_mgmt",
    "fund_or_manager_name_only":                    "fund_mgmt",
    "holding_name_without_operating_evidence":      "shell_holding",
    "industry_and_operating_evidence":              "operating",
    "industry_only_fallback":                       "operating",
    "insufficient_evidence_defaulted_to_operating": "operating",
}


def classify_issuer():
    return (
        pl.when(pl.col("explicit_spv_name"))
        .then(pl.lit("explicit_spv_or_syndicate_name"))

        .when(pl.col("strong_fund_signal") & pl.col("has_3c"))
        .then(pl.lit("fund_indicator_and_3c"))

        .when(pl.col("strong_fund_signal"))
        .then(pl.lit("sec_fund_indicator"))

        .when(pl.col("fund_name"))
        .then(pl.lit("fund_or_manager_name_only"))

        .when(pl.col("holding_name") & ~pl.col("operating_evidence"))
        .then(pl.lit("holding_name_without_operating_evidence"))

        .when(pl.col("has_industry") & pl.col("operating_evidence"))
        .then(pl.lit("industry_and_operating_evidence"))

        .when(pl.col("has_industry"))
        .then(pl.lit("industry_only_fallback"))

        .otherwise(pl.lit("insufficient_evidence_defaulted_to_operating"))
    )


out = (
    base
    .with_columns(classify_issuer().alias("classification_rule"))
    .with_columns(
        pl.col("classification_rule").replace_strict(RULE_TO_CLASS, return_dtype=pl.String).alias("rules_classification"),
    )
)


# ============================================================
# 5. RESULTS — FOUR BUCKETS ONLY
# ============================================================
FOUR_BUCKETS = {
    "operating":     "Operating company",
    "fund_mgmt":     "Fund or management company",
    "spv":           "SPV or syndicate vehicle",
    "shell_holding": "Shell or holding entity",
}

# Part 1 item 4: operating share taken from the Part 3 classifier
n_operating = out.filter(pl.col("rules_classification") == "operating").height
share_operating = n_operating / out.height

print("#######################################################################")
print("PART 1 Deliverable")
print("#######################################################################")
print(f'Number of Filings:  {n_filings}')
print(f'Number of Unique CIKS:  {n_unique_cik}')

with pl.Config(set_tbl_cols=-1,set_tbl_rows=-1):
    print('Jurisdiction State and Entity Breakdown')
    print(state_breakdown.sort('number_of_files', descending=True))

with pl.Config(set_tbl_cols=-1,set_tbl_rows=-1):
    print('Issuer State and Entity Breakdown')
    print(state_breakdown_2.sort('number_of_files', descending=True))

print(f'Number of filings with at least one named related person: {(n_related / total):.01%}')
print(f'Number of filings with only signatures: {(n_sig_only / total):.01%}')
print(f'Number of filings with either: {(n_any / total):.01%}')
print(f'Share classified as operating company (Part 3 classifier): '
      f'{n_operating}/{out.height} = {share_operating:.1%}')

print("\n" + "=" * 70)
print("FOUR-CATEGORY DISTRIBUTION (Part 3 deliverable)")
print("=" * 70)
for cls, label in FOUR_BUCKETS.items():
    n = out.filter(pl.col("rules_classification") == cls).height
    print(f"  {label:<32} {n:>5}  ({n / out.height * 100:>5.1f}%)")
print("-" * 70)
print(f"  {'Total':<32} {out.height:>5}  (100.0%)")

print("\nClassification rules:")
print(out.group_by("classification_rule").len().sort("len", descending=True))


# ============================================================
# 6. STRATIFIED SAMPLE OF 50 FOR HAND LABELING (created once)
# ============================================================
QUOTA = {"operating": 15, "fund_mgmt": 15, "spv": 10, "shell_holding": 10}

outputs_dir = project_root / "data" / "outputs"
outputs_dir.mkdir(parents=True, exist_ok=True)
labels_path = outputs_dir / "part3_labeled_50.csv"

if labels_path.exists():
    print(f"\n{labels_path} already exists — keeping it, not re-drawing the sample.")
else:
    (
        pl.concat([
            out.filter(pl.col("rules_classification") == cls)
            .sample(n=min(k, out.filter(pl.col("rules_classification") == cls).height), seed=7)
            for cls, k in QUOTA.items()
        ])
        .select(
            "accession_number", "issuer_name", "entity_type", "industry",
            pl.col("federal_exemptions").list.join(";").alias("federal_exemptions"),
            "source_url", "rules_classification", "classification_rule",
        )
        .with_columns(
            pl.lit("").alias("manual_classification"),   # operating, fund_mgmt, spv, shell_holding
            pl.lit("").alias("evidence_url"),
            pl.lit("").alias("rule_applied"),
            pl.lit("").alias("notes"),
        )
        .sort("issuer_name")
        .write_csv(labels_path)
    )
    print(f"\nWrote {labels_path} — fill manual_classification, evidence_url, rule_applied, then re-run.")


# ============================================================
# 7. ADD MANUAL LABELS TO THE CLASSIFIED FILE, THEN EVALUATE
# ============================================================
labels = (
    pl.read_csv(labels_path, infer_schema_length=0)
    .with_columns(pl.col("manual_classification").str.strip_chars().str.to_lowercase())
    .filter(pl.col("manual_classification").is_not_null())
)

# part3_classified.parquet: every filing, rules_classification, and manual_classification where labelled
out = out.join(labels.select("accession_number", "manual_classification"), on="accession_number", how="left")
out.write_parquet(outputs_dir / "part3_classified.parquet")

if labels.height == 0:
    print("\nNo labels yet — fill part3_labeled_50.csv and re-run this block.")
else:
    confusion = (
        labels.group_by("rules_classification", "manual_classification")
        .agg(pl.len().alias("n"))
        .pivot(on="manual_classification", index="rules_classification", values="n")
        .fill_null(0)
    )
    print("\nConfusion matrix (rows = rules, cols = manual):")
    print(confusion)

    print(f"\nPer-class metrics (n labeled = {labels.height}):")
    print(f"{'class':<15} {'precision':>10} {'recall':>8} {'tp':>4} {'fp':>4} {'fn':>4}")
    for cls in FOUR_BUCKETS:
        tp = labels.filter((pl.col("rules_classification") == cls) & (pl.col("manual_classification") == cls)).height
        fp = labels.filter((pl.col("rules_classification") == cls) & (pl.col("manual_classification") != cls)).height
        fn = labels.filter((pl.col("rules_classification") != cls) & (pl.col("manual_classification") == cls)).height
        precision = tp / (tp + fp) if (tp + fp) > 0 else float("nan")
        recall    = tp / (tp + fn) if (tp + fn) > 0 else float("nan")
        print(f"{cls:<15} {precision:>10.2f} {recall:>8.2f} {tp:>4} {fp:>4} {fn:>4}")

    correct = labels.filter(pl.col("rules_classification") == pl.col("manual_classification")).height
    print(f"\nOverall accuracy: {correct}/{labels.height} = {correct / labels.height:.1%}")

    print("\nMispredictions:")
    with pl.Config(set_tbl_cols=-1, set_tbl_rows=20):
        print(
            labels.filter(pl.col("rules_classification") != pl.col("manual_classification"))
            .select("issuer_name", "rules_classification", "manual_classification",
                    "entity_type", "industry")
        )
# %%

#####################################################################
#       Part 4! --Filter for the 30 records and check if filled in
#####################################################################
combined = pl.read_parquet(
    project_root / "data" / "processed" / "all_sources_combined.parquet"
)


part_4_temp = labels.join(
    combined,
    how="left",
    on="accession_number"
)

part_4_temp = part_4_temp.with_columns(
    pl.any_horizontal([looks_like_entity(c) for c in name_cols]).alias("is_entity_heuristic"),
).filter(
    pl.col('is_entity_heuristic') == False
)


# Issuers with a GREF match
complete_set = (
    part_4_temp
    .filter( (pl.col("in_gref") == True) | (pl.col('in_nyc_business') == True) )
    .unique(subset=["issuer_name"])
)

sample_amount = 30 - complete_set.height

# Issuers without a GREF match
incomplete_set = (
    part_4_temp
    .join(
        complete_set.select("issuer_name"),
        on="issuer_name",
        how="anti"
    )
).filter(
    pl.col('source') == 'related_person'
).unique('issuer_name').sample(sample_amount)

#final dataset for part 4
part_4 = pl.concat([complete_set,incomplete_set]).drop(
    ['issuer_previous_names', 'edgar_previous_names','federal_exemptions_right']).with_columns(
    pl.col("roles").list.join(", ")
)
part_4.write_csv(project_root / 'data' / 'processed' / 'part_4.csv')


# %%
