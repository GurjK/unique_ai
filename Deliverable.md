## Deliverable

### Part 1

For this part we were asked to deliver a table with 



For bullet 4 we choose to determine an operating company in a simple but plausible way using a rules based filter. The filers are displayed below
- entity_type is either Coporation or Limited Liability Company
- industry is not Pooled Investment Industry
- No 3c federal exemptions
- no funds or spv token (fund,capital,partners,holdings,reit,trust,spv,series) are in issuer_name



### Part 3

The classifier is an ordered rule cascade over structured Form D fields and issuer names. It labels 1,500 filings as 26.9% operating, 64.5% fund or manager, 6.9% SPV and 1.7% shell. Against 50 hand labels, precision and recall were [fill from the per-class table]. Because the 50 were stratified on predicted class, precision per class is reasonable but recall is rough, and shell recall cannot be measured, since only 25 filings were predicted shell.

Unsolved pattern: single-asset real-estate vehicles classified as operating companies.
Issuers such as "NHK Wolf Creek, LP", "214 Arroyo TH, LLC" and "Investcorp US Real Estate Empl…" have an industry of Commercial, no fund exemption and no vehicle wording in the name. They reach the fallback rule and are labelled operating. In hand labelling, [X of Y] filings with a Commercial or Residential industry turned out to be one-property or one-deal vehicles. The structured Form D fields describe what the asset is, not whether the entity is a single-purpose holder of it or a business that operates. Name patterns cannot separate them either, since "Wolf Creek" and "Arroyo TH" look like any small company. Solving this needs information outside the filing, such as property records, a state registry entry showing a single-purpose entity, or the presence of staff and customers. We did not build this, and it is the largest single source of operating false positives we found.

Other patterns we saw or expect

"Operating" is a default, not a detection. 357 filings (23.8%) reach operating only because no other rule fired. Positive operating evidence (a reported revenue range or operating language in the use-of-proceeds text) exists for only 47 filings. Operating precision therefore rests on the fallback bucket, which contains both real companies (Attestiv, Supabase) and unrecognised vehicles.
SPVs without SPV wording. SPV detection depends on the name containing words like SPV, syndicate or feeder. A single-deal vehicle that files as a pooled fund and has a plain name is classified as fund or manager through its 3C exemption. [X of Y] labelled SPVs were missed this way. Related-person and address overlap would catch some of these, but we tested those features, found they changed 2 of 1,500 predictions, and removed them, because a random 1,500-filing sample sees only a slice of each sponsor's family.
Fund and manager are one class, and funds and SPVs share exemptions. 861 filings are classified fund solely because they claim a 3C exemption, which funds and SPVs both use. Management companies without a fund flag are caught only by name (37 filings), so managers whose names lack "management" or "fund" are missed.
Shell is only a name test. The 25 shell predictions are filings with "holdings" or "holdco" in the name and no operating evidence. The rule misses shells with neutral names, blank-check wording and acquisition vehicles, and it can flag real holding companies. [X of 10] labelled shell predictions were correct.
Name-based fund rules. The 37 fund-by-name predictions include operating startups with "fund" in the name, [X of 37 checked].
Feeder funds. "Feeder" in a name routes the issuer to SPV, but a master-feeder fund is arguably a fund. We labelled these as [fund / SPV] consistently.

Method limits. The labelled sample is stratified on our own predictions, and n=50 gives wide uncertainty on the rare classes. The classifier ran on all 1,500 filings without deduplicating the 11 repeat filers. The revenue non-answer strings used in the operating-evidence test were not verified against the full set of values in the data. No rule was changed after the labels were drawn [confirm this is true].