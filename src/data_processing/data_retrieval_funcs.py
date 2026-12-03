"""
Helper file for functions that are used in data_retrieval
by GSK 11/30/26
"""
####################################################
#               Import libraries
####################################################
import httpx
import pathlib
import re
import requests
import time
import unicodedata
import datetime
import hashlib
import json
import polars as pl

from urllib.parse import urlencode
from datetime import date, timezone
from email.utils import parsedate_to_datetime
from collections import defaultdict
from lxml import etree
####################################################
#               Functions for Parsing the XML
####################################################
def extract_form_d_xml(html_text: str) -> bytes:
    match = re.search(r"<XML\b[^>]*>(.*?)</XML\s*>", html_text, re.DOTALL | re.IGNORECASE)
    if not match:
        raise ValueError("XML document not found in SEC submission.")
    return match.group(1).strip().encode("utf-8")


def parse_sec_xml(xml_bytes: bytes) -> etree._Element:
    parser = etree.XMLParser(
        resolve_entities=False,   # block XXE / billion laughs
        no_network=True,          # never fetch external DTDs
        load_dtd=False,           # don't even parse a DTD reference
        huge_tree=False,          # SEC files are small; cap resource use
        remove_comments=True,
        remove_pis=True,
    )
    return etree.fromstring(xml_bytes, parser)

import asyncio

def run_sync(coro):
    """Run a coroutine from sync code, whether or not a loop is already running."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        # No loop running — plain script, or a fresh Jupyter kernel
        return asyncio.run(coro)
    else:
        # Loop already running (Jupyter, IPython) — need nest_asyncio
        import nest_asyncio
        nest_asyncio.apply()
        return asyncio.run(coro)

class SecRateLimitError(RuntimeError):
    """Raised when SEC continues returning HTTP 429."""


def retry_after_seconds(response):
    value = response.headers.get("Retry-After")
    if value is None:
        return 0.0

    try:
        return max(0.0, float(value))
    except ValueError:
        try:
            retry_at = parsedate_to_datetime(value)
        except (TypeError, ValueError):
            return 0.0

        if retry_at.tzinfo is None:
            retry_at = retry_at.replace(tzinfo=timezone.utc)
        return max(0.0, (retry_at - datetime.datetime.now(timezone.utc)).total_seconds())


async def fetch_one(
    client,
    row,
    sem,
    stop_event,
    *,
    raw_dir: pathlib.Path,
    base_url: str,
    delay: float,
    max_429_retries: int,
    write_xml: bool
):
    filename = row["filename"]
    accession = pathlib.Path(filename).stem
    url = f"{base_url}/Archives/{filename}"
    xml_path = raw_dir / f"{accession}.xml"

    if xml_path.exists() and not write_xml:
        xml_bytes = xml_path.read_bytes()
    else:
        async with sem:
            if stop_event.is_set():
                return None

            for attempt in range(max_429_retries + 1):
                await asyncio.sleep(delay)
                response = await client.get(url)

                if response.status_code == 429:
                    if attempt == max_429_retries:
                        stop_event.set()
                        raise SecRateLimitError(
                            f"SEC kept returning HTTP 429 for {url}; stopping the batch."
                        )

                    backoff = 60.0 * (2 ** attempt)
                    wait = max(retry_after_seconds(response), backoff)
                    print(f"SEC returned HTTP 429; waiting {wait:.0f}s before retrying.")
                    await asyncio.sleep(wait)
                    continue

                response.raise_for_status()
                xml_bytes = extract_form_d_xml(response.text)
                break

        xml_path.write_bytes(xml_bytes)

    root = parse_sec_xml(xml_bytes)
    if root.tag != "edgarSubmission" or root.findtext("submissionType") not in ("D", "D/A"):
        return None, []

    record = build_record(root, accession, str(row["date_filed"]), url)
    if record is None:
        return None, []

    persons = (
        build_persons(root, accession)
        + build_signers(root, accession)
        + build_sales_comp(root, accession)
    )
    return record, persons


async def run(
    sample_df,
    *,
    raw_dir: pathlib.Path,
    user_agent: str,
    base_url: str,
    concurrency: int,
    delay: float,
    max_429_retries: int,
    write_xml: bool
):
    sem = asyncio.Semaphore(concurrency)
    stop_event = asyncio.Event()

    async def bounded(row):
        if stop_event.is_set():
            return None
        try:
            return await fetch_one(
                client,
                row,
                sem,
                stop_event,
                raw_dir=raw_dir,
                base_url=base_url,
                delay=delay,
                max_429_retries=max_429_retries,
                write_xml=write_xml
            )
        except (
            SecRateLimitError,
            httpx.HTTPError,
            ValueError,
            etree.XMLSyntaxError,
            OSError,
        ) as error:
            return error

    async with httpx.AsyncClient(
        headers={"User-Agent": user_agent},
        timeout=30.0,
        follow_redirects=True,
    ) as client:
        return await asyncio.gather(
            *(bounded(row) for row in sample_df.iter_rows(named=True))
        )


def get(root, path, default=None):
    val = root.findtext(path)
    return val.strip() if val and val.strip() else default

def get_number(el, path):
    raw = get(el, path)
    if raw is None:
        return None
    try:
        return float(raw)
    except ValueError:
        return None  # "Indefinite" etc.

def get_bool(el, path):
    v = get(el, path)
    return None if v is None else v == "true"

def build_record(root, accession, filing_date, source_url):
    issuer = root.find("primaryIssuer")
    if issuer is None:
        return None
    off = root.find("offeringData")
    new_amend = off.find("typeOfFiling/newOrAmendment") if off is not None else None

    return {
        "accession_number": accession,
        "filing_date": filing_date,
        "retrieval_date": date.today().isoformat(),
        "source_url": source_url,
        "schema_version": get(root, "schemaVersion"),
        "submission_type": get(root, "submissionType"),
        "test_or_live": get(root, "testOrLive"),

        # issuer
        "issuer_name": get(issuer, "entityName"),
        "issuer_previous_names": [el.text for el in issuer.findall("issuerPreviousNameList/value") if el.text and el.text != "None"],
        "edgar_previous_names": [el.text for el in issuer.findall("edgarPreviousNameList/value") if el.text and el.text != "None"],
        "issuer_cik": get(issuer, "cik"),
        "issuer_city": get(issuer, "issuerAddress/city"),
        "issuer_state": get(issuer, "issuerAddress/stateOrCountry"),
        "jurisdiction_of_inc": get(issuer, "jurisdictionOfInc"),
        "entity_type": get(issuer, "entityType"),
        "year_of_inc": get(issuer, "yearOfInc/value"),
        "year_of_inc_within_5y": get_bool(issuer, "yearOfInc/withinFiveYears"),
        "year_of_inc_over_5y": get_bool(issuer, "yearOfInc/overFiveYears"),

        # offering
        "industry": get(off, "industryGroup/industryGroupType"),
        "investment_fund_type": get(off, "industryGroup/investmentFundInfo/investmentFundType"),
        "is_40_act": get_bool(off, "industryGroup/investmentFundInfo/is40Act"),
        "size_range": get(off, "issuerSize/revenueRange")
                      or get(off, "issuerSize/aggregateNetAssetValueRange"),
        "size_range_type": "revenue" if get(off, "issuerSize/revenueRange")
                   else "nav" if get(off, "issuerSize/aggregateNetAssetValueRange")
                   else None,
        "federal_exemptions": [el.text for el in off.findall("federalExemptionsExclusions/item") if el.text],
        "is_amendment": get_bool(new_amend, "isAmendment"),
        "previous_accession": get(new_amend, "previousAccessionNumber"),
        "date_of_first_sale": get(off, "typeOfFiling/dateOfFirstSale/value"),
        "more_than_one_year": get_bool(off, "durationOfOffering/moreThanOneYear"),
        "is_equity": get_bool(off, "typesOfSecuritiesOffered/isEquityType"),
        "is_pooled_fund": get_bool(off, "typesOfSecuritiesOffered/isPooledInvestmentFundType"),
        "min_investment": get_number(off, "minimumInvestmentAccepted"),
        "total_offering_raw": get(off, "offeringSalesAmounts/totalOfferingAmount"),
        "total_offering_num": get_number(off, "offeringSalesAmounts/totalOfferingAmount"),
        "total_sold_raw": get(off, "offeringSalesAmounts/totalAmountSold"),
        "total_sold_num": get_number(off, "offeringSalesAmounts/totalAmountSold"),
        "total_remaining_raw": get(off, "offeringSalesAmounts/totalRemaining"),
        "total_remaining_num": get_number(off, "offeringSalesAmounts/totalRemaining"),
        "has_non_accredited": get_bool(off, "investors/hasNonAccreditedInvestors"),
        "num_investors": int(n) if (n := get_number(off, "investors/totalNumberAlreadyInvested")) is not None else None,
        "use_of_proceeds_clarification": get(off, "useOfProceeds/clarificationOfResponse"),

        # signature (often the only human when relatedPersonsList is empty)
        "signer_name": get(off, "signatureBlock/signature/nameOfSigner"),
        "signer_title": get(off, "signatureBlock/signature/signatureTitle"),
        "signer_date": get(off, "signatureBlock/signature/signatureDate")
    }



def build_persons(root, accession):
    persons = []
    for p in root.findall("relatedPersonsList/relatedPersonInfo"):
        roles = [r.text.strip() for r in p.findall("relatedPersonRelationshipList/relationship")
                 if r.text and r.text.strip()]
        persons.append({
            "accession_number": accession,
            "source": "related_person",
            "first_name": get(p, "relatedPersonName/firstName"),
            "middle_name": get(p, "relatedPersonName/middleName"),
            "last_name": get(p, "relatedPersonName/lastName"),
            "street1": get(p, "relatedPersonAddress/street1"),
            "city": get(p, "relatedPersonAddress/city"),
            "state": get(p, "relatedPersonAddress/stateOrCountry"),
            "zip": get(p, "relatedPersonAddress/zipCode"),
            "roles": roles,
            "relationship_clarification": get(p, "relationshipClarification"),
        })
    return persons


def build_signers(root, accession):
    out = []
    for sig in root.findall("offeringData/signatureBlock/signature"):
        out.append({
            "accession_number": accession,
            "source": "signature_block",
            "name": get(sig, "nameOfSigner"),
            "title": get(sig, "signatureTitle"),
            "signature_name": get(sig, "signatureName"),
            "date": get(sig, "signatureDate"),
        })
    return out


def build_sales_comp(root, accession):
    out = []
    for sc in root.findall("offeringData/salesCompensationList/salesCompensation"):
        out.append({
            "accession_number": accession,
            "source": "sales_compensation",
            "name": get(sc, "nameOfRecipient"),
            "crd": get(sc, "crdNumber"),
            "associated_bd": get(sc, "associatedBdName"),
        })
    return out


##############################################################
#               NYC data funcs
##############################################################
def download(dsid, PAGE):
    url = f"https://data.cityofnewyork.us/resource/{dsid}.json"
    rows, offset = [], 0
    while True:
        r = requests.get(
            url,
            params={"$limit": PAGE, "$offset": offset, "$order": ":id"},
            timeout=120,
        )
        r.raise_for_status()
        page = r.json()
        if not page:
            break
        rows.extend(page)
        print(f"  offset {offset}: +{len(page)} (total {len(rows)})")
        offset += len(page)
        if len(page) < PAGE:
            break
        time.sleep(1)
    return rows
##############################################################
#               GLEIF data functions
##############################################################
def normalize(value):
    value = unicodedata.normalize("NFKC", str(value or "")).casefold()
    return " ".join(
        "".join(char if char.isalnum() else " " for char in value).split()
    )


def build_unique_entities(frame):
    required = {"issuer_name", "jurisdiction_of_inc"}
    missing = required - set(frame.columns)
    if missing:
        raise ValueError(f"Filings are missing columns: {sorted(missing)}")

    columns = ["issuer_name", "jurisdiction_of_inc"]
    if "issuer_cik" in frame.columns:
        columns.append("issuer_cik")

    groups = defaultdict(list)
    for row in frame.select(columns).to_dicts():
        name = normalize(row["issuer_name"])
        jurisdiction = normalize(row["jurisdiction_of_inc"])
        if name:
            groups[(name, jurisdiction)].append(row)

    entities = []
    for (name, jurisdiction), rows in sorted(groups.items()):
        entities.append(
            {
                "entity_id": hashlib.sha256(
                    f"{name}|{jurisdiction}".encode()
                ).hexdigest()[:20],
                "issuer_name": rows[0]["issuer_name"],
                "normalized_name": name,
                "jurisdiction_of_inc": rows[0]["jurisdiction_of_inc"],
                "issuer_ciks": sorted(
                    {
                        str(row["issuer_cik"])
                        for row in rows
                        if row.get("issuer_cik")
                    }
                ),
                "filing_count": len(rows),
            }
        )
    return entities


def get_legal_name(entity):
    name = entity.get("legalName")
    return name.get("name") if isinstance(name, dict) else name


def read_full_records(run_dir):
    records = {}
    for folder in ("exact", "records"):
        response_dir = run_dir / "responses" / folder
        if not response_dir.exists():
            continue
        for path in response_dir.rglob("*.json"):
            payload = json.loads(path.read_text(encoding="utf-8"))
            data = payload.get("data", [])
            data = data if isinstance(data, list) else [data]
            for record in data:
                if (
                    isinstance(record, dict)
                    and record.get("id")
                    and record.get("attributes", {}).get("entity")
                ):
                    records[record["id"]] = record
    return records


def save_records_table(records, match_index, records_path):
    rows = []
    for issuer in match_index:
        for candidate in issuer["candidate_records"]:
            lei = candidate["lei"]
            record = records.get(lei)
            if record is None:
                continue

            attributes = record.get("attributes", {})
            entity = attributes.get("entity") or {}
            registration = attributes.get("registration") or {}
            legal_address = entity.get("legalAddress") or {}
            headquarters = entity.get("headquartersAddress") or {}
            method = candidate["match_method"]
            rows.append(
                {
                    "entity_id": issuer["entity_id"],
                    "issuer_name": issuer["issuer_name"],
                    "jurisdiction_of_inc": issuer["jurisdiction_of_inc"],
                    "api_search_term": (
                        issuer["normalized_name"]
                        if method == "direct_name_exact"
                        else issuer["issuer_name"]
                    ),
                    "match_method": method,
                    "lei": lei,
                    "legal_name": get_legal_name(entity),
                    "jurisdiction": entity.get("jurisdiction"),
                    "entity_category": entity.get("category"),
                    "entity_status": entity.get("status"),
                    "legal_address_country": legal_address.get("country"),
                    "legal_address_region": legal_address.get("region"),
                    "legal_address_city": legal_address.get("city"),
                    "headquarters_country": headquarters.get("country"),
                    "headquarters_region": headquarters.get("region"),
                    "headquarters_city": headquarters.get("city"),
                    "registration_status": registration.get("status"),
                    "initial_registration_date": registration.get("initialRegistrationDate"),
                    "last_update_date": registration.get("lastUpdateDate"),
                    "record_json": json.dumps(record, ensure_ascii=False),
                }
            )

    schema = {
        "entity_id": pl.String,
        "issuer_name": pl.String,
        "jurisdiction_of_inc": pl.String,
        "api_search_term": pl.String,
        "match_method": pl.String,
        "lei": pl.String,
        "legal_name": pl.String,
        "jurisdiction": pl.String,
        "entity_category": pl.String,
        "entity_status": pl.String,
        "legal_address_country": pl.String,
        "legal_address_region": pl.String,
        "legal_address_city": pl.String,
        "headquarters_country": pl.String,
        "headquarters_region": pl.String,
        "headquarters_city": pl.String,
        "registration_status": pl.String,
        "initial_registration_date": pl.String,
        "last_update_date": pl.String,
        "record_json": pl.String,
    }
    frame = pl.DataFrame(rows, schema=schema) if rows else pl.DataFrame(schema=schema)
    frame.write_parquet(records_path)
    print(f"Saved {frame.height} GLEIF records to {records_path}")


def find_completed_run(entities, output_dir):
    runs_dir = output_dir / "runs"
    if not runs_dir.exists():
        return None

    entity_ids = [entity["entity_id"] for entity in entities]
    manifests = sorted(
        runs_dir.glob("*/manifest.json"),
        key=lambda path: path.parent.name,
        reverse=True,
    )
    for manifest_path in manifests:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        run_dir = manifest_path.parent
        entities_path = run_dir / "entities.json"
        index_path = run_dir / "entity_match_index.json"
        if (
            manifest.get("status") == "completed"
            and manifest.get("entity_count") == len(entities)
            and entities_path.is_file()
            and index_path.is_file()
        ):
            saved_entities = json.loads(entities_path.read_text(encoding="utf-8"))
            if [entity.get("entity_id") for entity in saved_entities] == entity_ids:
                if any((run_dir / "responses").rglob("*.json")):
                    return run_dir
    return None


def save_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def request_json(client, url, params, response_path, delay, refresh, cache_dir):
    cache_key = hashlib.sha256(
        (url + "?" + urlencode(sorted(params.items()))).encode("utf-8")
    ).hexdigest()
    cache_path = cache_dir / f"{cache_key}.json"
    response_path.parent.mkdir(parents=True, exist_ok=True)

    if cache_path.exists() and not refresh:
        content = cache_path.read_text(encoding="utf-8")
        response_path.write_text(content, encoding="utf-8")
        return json.loads(content)

    for attempt in range(4):
        time.sleep(delay)
        response = client.get(url, params=params)
        if response.status_code == 429 and attempt < 3:
            wait = response.headers.get("Retry-After")
            time.sleep(float(wait) if wait and wait.isdigit() else delay * (2**attempt))
            continue
        response.raise_for_status()
        content = response.text
        response_path.write_text(content, encoding="utf-8")
        cache_path.write_text(content, encoding="utf-8")
        return response.json()

    raise RuntimeError(f"GLEIF rate-limit retry exhausted: {url}")


def get_records(
    client,
    params,
    response_dir,
    prefix,
    *,
    api_url,
    page_size,
    max_pages,
    delay,
    refresh,
    cache_dir,
    allow_broad=False,
):
    records = []
    for page in range(1, max_pages + 1):
        page_params = {**params, "page[number]": page, "page[size]": page_size}
        data = request_json(
            client,
            f"{api_url}/lei-records",
            page_params,
            response_dir / f"{prefix}_{page:04}.json",
            delay,
            refresh,
            cache_dir,
        )
        page_records = data.get("data") or []
        records.extend(page_records if isinstance(page_records, list) else [page_records])

        pages = data.get("meta", {}).get("pagination", {}).get("lastPage")
        if pages is not None:
            if int(pages) > max_pages and not allow_broad:
                raise OverflowError
            if page >= min(int(pages), max_pages):
                break
        elif len(page_records) < page_size:
            break
    return records


def get_name_batch(
    client,
    names,
    response_dir,
    prefix,
    *,
    api_url,
    page_size,
    max_pages,
    delay,
    refresh,
    cache_dir,
):
    options = {
        "api_url": api_url,
        "page_size": page_size,
        "max_pages": max_pages,
        "delay": delay,
        "refresh": refresh,
        "cache_dir": cache_dir,
    }
    try:
        return get_records(
            client,
            {"filter[entity.legalName]": ",".join(names)},
            response_dir,
            prefix,
            **options,
        )
    except OverflowError:
        if len(names) == 1:
            return get_records(
                client,
                {"filter[entity.legalName]": names[0]},
                response_dir,
                prefix,
                allow_broad=True,
                **options,
            )
        middle = len(names) // 2
        return get_name_batch(
            client, names[:middle], response_dir, prefix + "_a", **options
        ) + get_name_batch(
            client, names[middle:], response_dir, prefix + "_b", **options
        )


def run_retrieval(
    entities,
    *,
    run_dir,
    cache_dir,
    batch_size,
    api_url,
    records_path,
    input_path,
    delay,
    refresh,
    page_size,
    max_pages,
):
    run_dir.mkdir(parents=True, exist_ok=True)
    cache_dir.mkdir(parents=True, exist_ok=True)
    save_json(run_dir / "entities.json", entities)

    entity_ids_by_name = defaultdict(list)
    for entity in entities:
        entity_ids_by_name[entity["normalized_name"]].append(entity["entity_id"])

    exact_matches = defaultdict(set)
    fuzzy_matches = defaultdict(set)
    records_by_lei = {}
    names = sorted(entity_ids_by_name)
    batches = [names[i : i + batch_size] for i in range(0, len(names), batch_size)]
    options = {
        "api_url": api_url,
        "page_size": page_size,
        "max_pages": max_pages,
        "delay": delay,
        "refresh": refresh,
        "cache_dir": cache_dir,
    }

    with httpx.Client(
        timeout=30,
        headers={"Accept": "application/vnd.api+json"},
        follow_redirects=True,
    ) as client:
        for number, batch in enumerate(batches, 1):
            records = get_name_batch(
                client,
                batch,
                run_dir / "responses" / "exact",
                f"batch_{number:04}",
                **options,
            )
            for record in records:
                lei = record.get("id")
                legal_name = get_legal_name(
                    record.get("attributes", {}).get("entity", {})
                )
                for entity_id in entity_ids_by_name.get(normalize(legal_name), []):
                    if lei:
                        exact_matches[entity_id].add(lei)
                        records_by_lei[lei] = record

        missed = [entity for entity in entities if not exact_matches[entity["entity_id"]]]
        for number, entity in enumerate(missed, 1):
            result = request_json(
                client,
                f"{api_url}/fuzzycompletions",
                {"field": "entity.legalName", "q": entity["issuer_name"]},
                run_dir / "responses" / "fuzzy" / f"{entity['entity_id']}.json",
                delay,
                refresh,
                cache_dir,
            )
            for candidate in result.get("data", []):
                related = (
                    candidate.get("relationships", {})
                    .get("lei-records", {})
                    .get("data")
                )
                for item in related if isinstance(related, list) else [related]:
                    if isinstance(item, dict) and item.get("id"):
                        fuzzy_matches[entity["entity_id"]].add(item["id"])
            if number % 25 == 0:
                print(f"Fuzzy searched {number}/{len(missed)} unmatched entities")

        candidate_leis = sorted(
            {
                lei
                for matches in (exact_matches, fuzzy_matches)
                for values in matches.values()
                for lei in values
            }
        )
        for number, start in enumerate(range(0, len(candidate_leis), batch_size * 2), 1):
            batch = candidate_leis[start : start + batch_size * 2]
            records = get_records(
                client,
                {"filter[lei]": ",".join(batch)},
                run_dir / "responses" / "records",
                f"batch_{number:04}",
                **options,
            )
            records_by_lei.update(
                {record["id"]: record for record in records if record.get("id")}
            )

    match_index = []
    for entity in entities:
        entity_id = entity["entity_id"]
        matches = []
        for lei in sorted(exact_matches[entity_id]):
            record = records_by_lei.get(lei, {})
            gleif_entity = record.get("attributes", {}).get("entity", {})
            matches.append(
                {
                    "lei": lei,
                    "match_method": "direct_name_exact",
                    "gleif_legal_name": get_legal_name(gleif_entity),
                    "gleif_jurisdiction": gleif_entity.get("jurisdiction"),
                }
            )
        for lei in sorted(fuzzy_matches[entity_id] - exact_matches[entity_id]):
            record = records_by_lei.get(lei, {})
            gleif_entity = record.get("attributes", {}).get("entity", {})
            matches.append(
                {
                    "lei": lei,
                    "match_method": "fuzzy_candidate",
                    "gleif_legal_name": get_legal_name(gleif_entity),
                    "gleif_jurisdiction": gleif_entity.get("jurisdiction"),
                }
            )
        match_index.append(
            {
                **entity,
                "match_status": (
                    "direct_name_exact" if exact_matches[entity_id]
                    else "fuzzy_candidates" if fuzzy_matches[entity_id]
                    else "no_candidate"
                ),
                "candidate_records": matches,
            }
        )

    all_records = read_full_records(run_dir)
    save_json(run_dir / "entity_match_index.json", match_index)
    save_records_table(all_records, match_index, records_path)
    save_json(
        run_dir / "manifest.json",
        {
            "status": "completed",
            "input_path": str(input_path),
            "entity_count": len(entities),
            "direct_matches": sum(
                bool(exact_matches[entity["entity_id"]]) for entity in entities
            ),
            "fuzzy_candidates": sum(
                bool(fuzzy_matches[entity["entity_id"]]) for entity in entities
            ),
            "unique_candidate_leis": len(candidate_leis),
            "full_records_saved": len(all_records),
        },
    )
    print(f"Saved raw responses and match index to {run_dir}")

