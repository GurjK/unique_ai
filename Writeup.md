<style>
@media print {
  @page { size: letter; margin: 0.48in; }
  body { font: 9pt/1.18 "Segoe UI", Arial, sans-serif; color: #202124; max-width: none; padding: 0; margin: 0; }
  h1 { font-size: 14pt; font-weight: 700; color: #111; margin: 0 0 5pt; padding: 0 0 3pt; border-bottom: 1pt solid #555; }
  h2, h3 { font-size: 10.5pt; font-weight: 700; color: #111; margin: 8pt 0 4pt; padding: 0 0 2pt; border-bottom: 0.5pt solid #bbb; break-after: avoid; }
  p { margin: 3pt 0; }
  ul, ol { margin: 3pt 0; padding-left: 16pt; }
  li { margin: 1pt 0; }
  body :not(pre):not(.hljs) > code { color: #202124; background: transparent; font: 8pt/1.18 Consolas, monospace; }
  table { border-collapse: collapse; width: 100%; font-size: 7.5pt; margin: 3pt 0; }
  table > thead > tr > th, table > tbody > tr > td { border: 0.5pt solid #aaa; padding: 2pt 3pt; }
  table > thead > tr > th { font-weight: 700; background: #f0f1f2; }
  tr { break-inside: avoid; }
}
</style>

# Wealth Graph Case Study by Gurjivan Kalkat

### **Part 1: Measure the Coverage Gap**

We randomly sampled 1,500 Form D filings from June 1, 2025 through November 30, 2026 using a fixed seed: approximately 1.6% of the 93,160 eligible index records. The denominator is filings, not issuers: the sample includes 1,489 distinct CIKs and 565 amendments. Raw filing data is saved locally. For simplicity, the decision was made to use whatever the sample function produced in Python since that was the most realistic case scenario to what is encountered in real life.

**Part 1 coverage table** (denominator: 1,500 filings)

| Coverage measure | Filings | Percent | Method |
|---|---:|---:|---|
| Analyzed sample | 1,500 | 100.0% | Distinct accession numbers |
| Named related person | 1,318 | 87.87% | Related-person names after entity heuristic |
| Signature-only person evidence | 182 | 12.13% | Signature, without a named related person |
| Either person evidence source | 1,500 | 100.0% | Union of related persons and signatures |
| Rule-classified operating company | 404 | 26.9% | Part 3 classifier |



In the table above, the method column explains how each number was generated. Signatures and the name-based entity heuristic are imperfect evidence of a person. In some cases, the first_name, middle_name, or last_name fields contain terms such as LLC or Corporation, suggesting that the name is not a real person. The operating share uses the Part 3 classifier, which considers fund and exemption indicators, issuer names, industry and operating evidence.


**Top five by incorporation jurisdiction and issuer state** (LP = limited partnership; LLC = limited liability company)

| Jurisdiction | Entity | Filings | Issuer state | Entity | Filings |
|---|---|---:|---|---|---:|
| Delaware | LP | 483 | New York | LP | 126 |
| Delaware | LLC | 375 | Delaware | LLC | 93 |
| Delaware | Corporation | 171 | California | LP | 86 |
| Cayman Islands | Other | 77 | Washington | LP | 66 |
| Cayman Islands | LP | 35 | New York | LLC | 60 |

### Part 2: Build the Collection Pipeline

For the triangulation of three different sources, we use SEC Form D as the base dataset. Given the large number of records based in New York, we decided to use NYC Open Data datasets for NYC Doing Business people and entities. This was a difficult task because we relied on joins based on names and entities, so perfect matches were not always possible. The third data source was the GLEIF legal-entity records. Due to time constraints, we were only able to use the API to determine candidate matches for entity records existing in the system, not parent-child companies. However, the API did show value in determining if a company was active as this is a field that comes across in the API call. In the current data setup, downloads are disabled and should only be turned on if needed. The table below summarizes the matches found in each dataset.

| Metric | Distinct Form D records |
|---|---:|
| Starting Form D records | 1,500 |
| Records with a GLEIF match | 194 |
| NY-state records | 226 |
| NY records with an NYC business match | 29 |
| NY records with an NYC entity match | 29 |

To further clarify, 29 entity matches come through matched people’s organizations, not direct issuer-name matches. While these sources do not give us exactly who is behind each issuer directly, they do help us to gain a more complete understanding of the company and how it is run. From here, we would be able to use more state registries and SEC forms to determine who is behind a lot of these companies. In addition, due to time constraints these were two of the easier API calls that could be made since building the pipeline where the code retrieves the data was part of the task.

### Part 3: Separate operating companies from vehicles

The rules-based classifier assigns the 1,500 filings to operating (26.9%), fund/manager (64.5%), SPV (6.9%) or shell/holding (1.7%). We selected 50 filings for hand labeling: 15 predicted operating, 15 fund/manager, 10 SPV and 10 shell/holding.

**Classification logic.** The name, industry, fund type, size range and use-of-proceeds text are lowercased, non-alphanumeric characters replaced by spaces, and missing values treated as empty strings. Name terms use word boundaries. The first matching rule wins:

1. **SPV:** `issuer_name` contains the whole-word terms `spv`, `special purpose`, `syndicate`, `feeder`, `co invest` or `coinvest`.
2. **Fund/manager:** Any `federal_exemptions` item starts with `3C`; otherwise, `is_pooled_fund` or `is_40_act` is true, `investment_fund_type` is nonempty, or `industry` is `pooled investment fund`. A name containing `fund`, `funds`, `private equity`, `venture capital`, `asset management` or `investment management` also triggers this class.
3. **Shell/holding:** The name contains `holdings`, `holding` or `holdco` and has no operating evidence.
4. **Operating:** Otherwise, filings with an industry and operating evidence, filings with only an industry, and filings with insufficient evidence all default to operating.

Operating evidence means `use_of_proceeds_clarification` contains `working capital`, `operations`, `operating expenses`, `payroll`, `inventory`, `equipment`, `product development`, `expansion`, `research and development` or `manufacturing`; or `size_range_type` is `revenue` and `size_range` is not blank, `no revenues`, `decline to disclose` or `not applicable`.

It agrees with 30 of 50 hand labels (60%):

| Class | Precision | Recall |
|---|---:|---:|
| Operating | 60% (9/15) | 90% (9/10) |
| Fund/manager | 66.7% (10/15) | 66.7% (10/15) |
| SPV | 60% (6/10) | 30% (6/20) |
| Shell/holding | 50% (5/10) | 100% (5/5) |

Labels were stratified by predicted class, so these unweighted metrics do not directly estimate population performance. Shell recall is based on only five manually labeled shells and is highly uncertain.

**Why the rules misclassify these cases:**

- **Fund and SPV signals overlap.** Five manually labeled SPVs, including ALPHYN and series vehicles, have pooled-fund and 3C signals but no SPV keyword; the fund rule wins. Conversely, `feeder` takes precedence over fund evidence, so four manually labeled funds become SPVs. Funds and single-deal vehicles can share these fields, and feeder funds can plausibly fit either definition; distinguishing them needs more context.
- **Industry is not proof of operating activity.** Five manually labeled SPVs, including Avalon Place and WF/TP Park, have an industry but no matching vehicle keyword or fund signal, so the industry-only fallback makes them operating. The filing may describe an asset's industry without revealing whether the issuer is a single-purpose vehicle; property or business evidence may be needed.
- **`Holding` does not establish a shell.** Four manually labeled SPVs and one operating company, Iron & Ivy Holdings, have a holding-name token and lack the narrow operating evidence, so they become shells. The name alone cannot distinguish an operating holding company, an SPV and a shell.
- **Manager names lack required keywords.** Forge Equity Partners is manually labeled fund/manager, but `partners` and industry `Investing` are not fund triggers; without other fund signals it falls through to operating. Establishing its actual role may require external evidence.

Due to lack of time, some of these fixes could be made, but I was unable to go back and refine the logic within the allocated timeframe.

### Part 4: Produce a scored output 

The separately reviewed 30-person file, `data/outputs/part_4_scored_reviewed.csv`, contains estimated wealth bounds, assumptions and confidence, liquidity timing and events, introduction-path strength, and field-specific source URLs and retrieval dates. In hindsight, the 30 records could have been chosen from only operating companies. The toughest part was determining liquidity events; another source would be needed to determine if an event was near or when it happened. Another SEC form could be helpful and would have been used if given more time. I had to rely on an agent to do a majority of the web scraping for this part.



### Possible Errors

Due to time constraints, many possible errors may exist:
- In the coverage table, the heavily rules-based logic for determining whether a name is an entity may remove genuine people whose names resemble common entity characteristics.
- During triangulation of the three sources, fuzzy joins were needed to match GLEIF to SEC Form D, so some records may be inaccurate and need manual review. They were left in the dataset for now. For example, an entity called 'Commit' has multiple fuzzy matches.
- Similarly, due to time constraints, we could not confirm whether the NYC Open Data joins or API calls were accurate, so everything returned by the API is assumed to be correct.
- Refresh logic may break the code because time was limited and not every scenario was tested.
- Due to my limited knowledge of company classification before this case study, the rules-based logic may not be ideal and could be improved. I was learning as the case went on, but I did not have time to improve the initial rules.
- Refreshing raw SEC data can leave old cleaned data in use; the SEC index schema also rejects dates after November 30, 2026. NYC downloads have no explicit 429 retry. The default cached run works, but live refreshes were not tested.
- Evaluation reads predictions saved in the label CSV rather than recalculating metrics from current classifier predictions. If rules or the sample change, metrics can become stale. The current stratified metrics also should not be presented as population-wide estimates.


### Can the Dataset Be Created?

While the task is complicated by the need to understand the different datasets necessary to build a robust signal, I believe it is possible. The key would be to understand the importance of different company types so it is easier to understand the available datasets and their value. For example, many paid datasets exist, but not all would be valuable in creating the ultimate wealth signal helpful to bankers. In addition, understanding how different datasets can be joined or matched based on professional relationships, working under the same company, or an exact entity match requires consideration and time. After completing this case study, I believe this task is possible and would be invaluable to the wealth management industry.
