# Key Modelling Decisions

This file explains the main choices I made while building the dataset and classifier. The coverage results, classification rules, and error analysis are in `Writeup.md`.

## Form D sample and people

- For collecting Form D data, I looked at the SEC quarterly downloads, EdgarTools, and the SEC index with an XML parser. The quarterly download I found only went through September 2026, so I used the SEC index and XML files to cover the intended window.
- Used Form D as the base because it provides a consistent starting point for issuers and related people. I sampled filings rather than unique issuers, so amendments and repeat filers remain in the analysis. I kept a fixed seed so the same sample can be used again.
- I kept related people, signature-block signers, and sales-compensation recipients as separate person records. This makes it possible to see where a name came from instead of treating all names as having the same relationship to an issuer.
- Some fields meant for a person's name contain company names. I used an entity-name heuristic to reduce those cases, but it can also remove real people. I kept signature-only evidence separate because a signature does not necessarily confirm a named individual.
- I kept raw offering values alongside parsed numeric values, since some filings have non-numeric or missing amounts. This avoids treating an unavailable amount as a real number.

## Matching the sources

- I used GLEIF to look for legal-entity records and NYC Doing Business data to look for people and organizations connected to New York issuers. I limited the NYC joins to New York issuer addresses; a missing match in those datasets does not mean there is no connection elsewhere.
- I used normalized names and incorporation jurisdiction to connect GLEIF candidates to Form D issuers, and normalized names for the NYC joins. I kept the Form D records even when there was no match so the enrichment would not reduce the original coverage.
- Due to time constraints, I treated returned GLEIF candidates and NYC name matches as matches in the combined data and counts without verifying each one. This is an assumption and may not be correct. Exact or fuzzy name matches are not proof that the records refer to the same entity or person.

## Classification and evaluation

- I used ordered rules instead of a trained model because the Form D fields provide some useful indicators and the decision for each filing can be inspected. The first matching rule determines the class. Where the rules do not find enough evidence for another class, the filing defaults to operating, which can overstate the operating-company share.
- I selected the 50 evaluation filings by predicted class so that the smaller classes would be represented. This made it easier to inspect errors across all four classes, but the resulting unweighted metrics should not be treated as population-wide estimates.
- I kept the label file fixed rather than resampling on every run, so changes to the classifier can be compared against the same records. The labels themselves may also contain errors and need review.

## Part 4 estimates

- I kept the reviewed 30-person file separate from the generated pipeline outputs so a pipeline run would not overwrite the research and assumptions. The wealth bands are estimates, not verified net worth, and the confidence field reflects the uncertainty.
- I did not treat a company's offering, assets, or transaction activity as proof of a person's wealth or liquidity. Where the available sources did not support a liquidity timing estimate, the file leaves it as `Cannot Tell` rather than assigning a date. I could have in hindsight used the offerings as an estimate to get a better sense of the person's wealth however this was something that I treated as a plus if I had time to get to it. 

## Use of AI

I used AI to help understand the SEC Form D structure, XML parsing, regular expressions, validation functions, and console formatting. I also used it to compare possible enrichment sources, understand how the NYC Open Data and GLEIF APIs work, and create basic schema testing files.

For the deliverables, I used AI to find non-SEC references and help with labeling and analysis for Parts 3 and 4. An agent did a majority of the web scraping for Part 4. Due to time, it helped produce the final outputs as well or else I would not have finished in the 6 hour limit. 

Finally, used AI to clean up and make my report look prettier and proofread it.
