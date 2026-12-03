#!/usr/bin/env python3
"""Probe the GLEIF LEI API against the Form D issuers in people_new.csv.

Usage:
    python gleif_probe.py --csv people_new.csv            # live run (needs internet)
    python gleif_probe.py --csv people_new.csv --limit 5  # quick smoke test
    python gleif_probe.py --selftest                      # offline logic tests, no network

Outputs (under --out, default ./gleif_out):
    raw/<hash>.json        every raw API response (cache + provenance)
    gleif_matches.csv      one row per issuer: best match, score, category, LEI, URL
    gleif_candidates.csv   every candidate considered, for auditing the matcher
    Prints a summary: match rate, category mix, status codes seen.

GLEIF docs: https://www.gleif.org/en/lei-data/gleif-lei-look-up-api
Public API, no key. Documented limit is 60 requests/minute per user.
"""
#%%
from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import re
import sys
import time
from datetime import date
from pathlib import Path

import pandas as pd
import requests

BASE = "https://api.gleif.org/api/v1"
UA = "wealth-graph-case-study/0.1 (candidate research; contact: you@example.com)"

# ---------------------------------------------------------------- name logic
SUFFIXES = {
    "inc", "incorporated", "corp", "corporation", "co", "company", "llc", "lp", "llp",
    "ltd", "limited", "plc", "sa", "sarl", "scsp", "gmbh", "ag", "nv", "bv", "the",
}


def normalize_name(name: str) -> str:
    s = str(name or "").lower()
    s = re.sub(r"[^\w\s]", " ", s)
    toks = [t for t in s.split() if t not in SUFFIXES]
    return " ".join(toks)


def name_similarity(a: str, b: str) -> float:
    na, nb = normalize_name(a), normalize_name(b)
    if not na or not nb:
        return 0.0
    seq = difflib.SequenceMatcher(None, na, nb).ratio()
    ta, tb = set(na.split()), set(nb.split())
    jac = len(ta & tb) / len(ta | tb) if ta | tb else 0.0
    return round(max(seq, 0.5 * seq + 0.5 * jac), 4)


# Form D jurisdiction_of_inc (free text) -> GLEIF jurisdiction code
US_STATES = {
    "ALABAMA": "AL", "ALASKA": "AK", "ARIZONA": "AZ", "ARKANSAS": "AR", "CALIFORNIA": "CA",
    "COLORADO": "CO", "CONNECTICUT": "CT", "DELAWARE": "DE", "FLORIDA": "FL", "GEORGIA": "GA",
    "HAWAII": "HI", "IDAHO": "ID", "ILLINOIS": "IL", "INDIANA": "IN", "IOWA": "IA",
    "KANSAS": "KS", "KENTUCKY": "KY", "LOUISIANA": "LA", "MAINE": "ME", "MARYLAND": "MD",
    "MASSACHUSETTS": "MA", "MICHIGAN": "MI", "MINNESOTA": "MN", "MISSISSIPPI": "MS",
    "MISSOURI": "MO", "MONTANA": "MT", "NEBRASKA": "NE", "NEVADA": "NV", "NEW HAMPSHIRE": "NH",
    "NEW JERSEY": "NJ", "NEW MEXICO": "NM", "NEW YORK": "NY", "NORTH CAROLINA": "NC",
    "NORTH DAKOTA": "ND", "OHIO": "OH", "OKLAHOMA": "OK", "OREGON": "OR", "PENNSYLVANIA": "PA",
    "RHODE ISLAND": "RI", "SOUTH CAROLINA": "SC", "SOUTH DAKOTA": "SD", "TENNESSEE": "TN",
    "TEXAS": "TX", "UTAH": "UT", "VERMONT": "VT", "VIRGINIA": "VA", "WASHINGTON": "WA",
    "WEST VIRGINIA": "WV", "WISCONSIN": "WI", "WYOMING": "WY", "DISTRICT OF COLUMBIA": "DC",
}
OTHER_JURIS = {
    "LUXEMBOURG": "LU", "FRANCE": "FR", "CAYMAN ISLANDS": "KY", "ALBERTA, CANADA": "CA-AB",
    "ONTARIO, CANADA": "CA-ON", "BRITISH VIRGIN ISLANDS": "VG", "BERMUDA": "BM",
    "IRELAND": "IE", "UNITED KINGDOM": "GB", "JERSEY": "JE", "GUERNSEY": "GG",
}


def to_gleif_jurisdiction(form_d_value: str) -> str | None:
    v = str(form_d_value or "").strip().upper()
    if v in US_STATES:
        return f"US-{US_STATES[v]}"
    return OTHER_JURIS.get(v)


# ------------------------------------------------------------------- client
class GleifClient:
    """Throttled, retrying, disk-caching GET client. `session` is injectable for tests."""

    def __init__(self, cache_dir: Path, session=None, min_interval: float = 1.1,
                 max_retries: int = 5, sleep=time.sleep):
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": UA, "Accept": "application/vnd.api+json"})
        self.min_interval = min_interval  # ~54 req/min, under the 60/min limit
        self.max_retries = max_retries
        self._sleep = sleep
        self._last = 0.0
        self.stats = {"cache_hits": 0, "requests": 0, "retries": 0, "errors": 0}

    def _key(self, path, params):
        raw = path + "?" + json.dumps(params, sort_keys=True)
        return hashlib.sha1(raw.encode()).hexdigest()[:16]

    def get(self, path: str, params: dict) -> dict:
        key = self._key(path, params)
        f = self.cache_dir / f"{key}.json"
        if f.exists():
            self.stats["cache_hits"] += 1
            return json.loads(f.read_text())["body"]

        for attempt in range(self.max_retries):
            wait = self.min_interval - (time.monotonic() - self._last)
            if wait > 0:
                self._sleep(wait)
            self._last = time.monotonic()
            self.stats["requests"] += 1
            try:
                r = self.session.get(BASE + path, params=params, timeout=30)
            except requests.RequestException:
                self.stats["retries"] += 1
                self._sleep(min(2 ** attempt, 30))
                continue
            if r.status_code == 429 or r.status_code >= 500:
                self.stats["retries"] += 1
                retry_after = r.headers.get("Retry-After")
                self._sleep(float(retry_after) if retry_after else min(2 ** attempt * 2, 60))
                continue
            if r.status_code == 404:  # GLEIF can use 404 for "no match" on some filters
                body = {"data": [], "_note": "404"}
            else:
                try:
                    r.raise_for_status()
                    body = r.json()
                except (requests.HTTPError, ValueError):
                    self.stats["errors"] += 1
                    return {"data": [], "_error": f"status={r.status_code}"}
            f.write_text(json.dumps({
                "url": getattr(r, "url", BASE + path), "params": params,
                "retrieved": date.today().isoformat(), "status": r.status_code, "body": body,
            }))
            return body
        self.stats["errors"] += 1
        return {"data": [], "_error": "max_retries_exceeded"}


# ------------------------------------------------------------------ parsing
def _g(d, *path, default=None):
    """Safe nested get. GLEIF fields are frequently null or absent."""
    for p in path:
        if not isinstance(d, dict):
            return default
        d = d.get(p)
        if d is None:
            return default
    return d


def parse_record(rec: dict) -> dict:
    a = rec.get("attributes", {}) or {}
    ent = a.get("entity", {}) or {}
    return {
        "lei": rec.get("id") or a.get("lei"),
        "legal_name": _g(ent, "legalName", "name"),
        "category": ent.get("category"),            # GENERAL, FUND, BRANCH, SOLE_PROPRIETOR...
        "sub_category": ent.get("subCategory"),
        "entity_status": ent.get("status"),
        "jurisdiction": ent.get("jurisdiction"),
        "legal_form_id": _g(ent, "legalForm", "id"),
        "legal_city": _g(ent, "legalAddress", "city"),
        "legal_region": _g(ent, "legalAddress", "region"),
        "legal_country": _g(ent, "legalAddress", "country"),
        "hq_city": _g(ent, "headquartersAddress", "city"),
        "hq_region": _g(ent, "headquartersAddress", "region"),
        "registered_as": ent.get("registeredAs"),
        "reg_status": _g(a, "registration", "status"),
        "corroboration": _g(a, "registration", "corroborationLevel"),
        "last_update": _g(a, "registration", "lastUpdateDate"),
        "has_direct_parent_link": bool(_g(rec, "relationships", "direct-parent")),
        "has_ultimate_parent_link": bool(_g(rec, "relationships", "ultimate-parent")),
        "url": _g(rec, "links", "self") or (f"{BASE}/lei-records/{rec.get('id')}" if rec.get("id") else None),
    }


def score_candidate(issuer: dict, cand: dict) -> tuple[float, dict]:
    """Name similarity is the base; jurisdiction/city agreement adjusts it. Returns (score, parts)."""
    sim = name_similarity(issuer["issuer_name"], cand["legal_name"] or "")
    want_j = to_gleif_jurisdiction(issuer.get("jurisdiction_of_inc"))
    j_match = bool(want_j and cand["jurisdiction"] and want_j == cand["jurisdiction"])
    j_conflict = bool(want_j and cand["jurisdiction"] and want_j != cand["jurisdiction"])
    ic = str(issuer.get("issuer_city") or "").strip().lower()
    city_match = bool(ic and ic in {str(cand["legal_city"] or "").lower(), str(cand["hq_city"] or "").lower()})
    score = sim + (0.08 if j_match else 0) + (0.07 if city_match else 0) - (0.10 if j_conflict else 0)
    return round(min(score, 1.0), 4), {"name_sim": sim, "juris_match": j_match,
                                        "juris_conflict": j_conflict, "city_match": city_match}


def confidence_label(score: float, parts: dict) -> str:
    if score >= 0.95 and parts["name_sim"] >= 0.9:
        return "high"
    if score >= 0.80:
        return "medium"
    if score >= 0.60:
        return "low"
    return "none"


# -------------------------------------------------------------------- search
def search_issuer(client: GleifClient, issuer: dict, page_size: int = 10) -> list[dict]:
    """Try exact legal-name filter first, then fulltext on the normalized name."""
    seen, out = set(), []
    attempts = [
        ("/lei-records", {"filter[entity.legalName]": issuer["issuer_name"], "page[size]": page_size}),
        ("/lei-records", {"filter[fulltext]": normalize_name(issuer["issuer_name"]), "page[size]": page_size}),
    ]
    for i, (path, params) in enumerate(attempts):
        body = client.get(path, params)
        for rec in body.get("data", []) or []:
            p = parse_record(rec)
            if p["lei"] and p["lei"] not in seen:
                seen.add(p["lei"])
                p["found_by"] = "exact_name" if i == 0 else "fulltext"
                out.append(p)
        if out and i == 0:
            break  # exact hit, skip the looser query
    return out


def run(csv_path: str, out_dir: str, limit: int | None, client: GleifClient | None = None):
    out = Path(out_dir)
    client = client or GleifClient(out / "raw")
    df = pd.read_csv(csv_path)
    issuers = df.drop_duplicates("accession_number")
    if limit:
        issuers = issuers.head(limit)

    best_rows, cand_rows = [], []
    for _, row in issuers.iterrows():
        iss = row.to_dict()
        cands = search_issuer(client, iss)
        scored = []
        for c in cands:
            s, parts = score_candidate(iss, c)
            scored.append((s, parts, c))
            cand_rows.append({"accession_number": iss["accession_number"],
                              "issuer_name": iss["issuer_name"], "score": s, **parts, **c})
        scored.sort(key=lambda x: x[0], reverse=True)
        base = {"accession_number": iss["accession_number"], "issuer_name": iss["issuer_name"],
                "issuer_cik": iss.get("issuer_cik"), "n_candidates": len(scored),
                "retrieval_date": date.today().isoformat()}
        if scored:
            s, parts, c = scored[0]
            best_rows.append({**base, "score": s, "confidence": confidence_label(s, parts),
                              **parts, **c})
        else:
            best_rows.append({**base, "score": 0.0, "confidence": "none"})

    out.mkdir(parents=True, exist_ok=True)
    best = pd.DataFrame(best_rows)
    best.to_csv(out / "gleif_matches.csv", index=False)
    pd.DataFrame(cand_rows).to_csv(out / "gleif_candidates.csv", index=False)
    return best, client.stats


def summarize(best: pd.DataFrame, stats: dict):
    n = len(best)
    print(f"\nIssuers queried: {n}   client stats: {stats}")
    print("Confidence mix:\n", best["confidence"].value_counts().to_string())
    hit = best[best["confidence"].isin(["high", "medium"])]
    print(f"\nUsable match (high+medium): {len(hit)}/{n} = {len(hit)/max(n,1):.0%}")
    if "category" in best:
        print("\nGLEIF category among usable matches:\n", hit["category"].value_counts(dropna=False).to_string())


# ------------------------------------------------------------------ selftest
class _FakeResp:
    def __init__(self, status, body=None, headers=None):
        self.status_code, self._body, self.headers, self.url = status, body, headers or {}, "fake://"

    def json(self):
        if self._body is None:
            raise ValueError("no json")
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code))


def _rec(lei, name, cat, juris, city, country="US", region=None):
    # Shape follows GLEIF's documented JSON:API lei-records response.
    return {"type": "lei-records", "id": lei,
            "attributes": {"lei": lei, "entity": {
                "legalName": {"name": name, "language": "en"}, "category": cat,
                "status": "ACTIVE", "jurisdiction": juris,
                "legalAddress": {"city": city, "country": country, "region": region},
                "headquartersAddress": {"city": city, "country": country}},
                "registration": {"status": "ISSUED", "corroborationLevel": "FULLY_CORROBORATED",
                                 "lastUpdateDate": "2026-01-01T00:00:00Z"}},
            "relationships": {"direct-parent": {"links": {"reporting-exception": "x"}}},
            "links": {"self": f"{BASE}/lei-records/{lei}"}}


class _FakeSession:
    """Scripted responses: 429 once, malformed record, empty result, 500 then success."""

    def __init__(self):
        self.headers, self.calls = {}, []
        self.script = {
            "Fortress Ultimate Holdings, L.P.": [_FakeResp(429, headers={"Retry-After": "0"}),
                [_rec("5493001KJTIIGC8Y1R12", "Fortress Ultimate Holdings, L.P.", "GENERAL", "US-DE", "New York")]],
            "India Acorn Fund II (Cayman) Ltd": [
                [_rec("254900ABCDEF123456", "INDIA ACORN FUND II (CAYMAN) LTD", "FUND", "KY", "Grand Cayman", "KY")]],
            "Kagins Digital LLC": [[{"type": "lei-records", "id": "BROKEN0000000000001", "attributes": {}}]],
            "TiGR, LLC": [[_rec("MISMATCH00000000001", "TIGR TRADING LLC", "GENERAL", "US-TX", "Houston")]],
        }

    def get(self, url, params=None, timeout=None):
        self.calls.append(params)
        name = params.get("filter[entity.legalName]")
        if name is None:  # fulltext fallback never matches in the fake
            return _FakeResp(200, {"data": []})
        queue = self.script.get(name)
        if not queue:
            return _FakeResp(200, {"data": []})
        item = queue.pop(0)
        return item if isinstance(item, _FakeResp) else _FakeResp(200, {"data": item})


def selftest():
    import tempfile
    tmp = Path(tempfile.mkdtemp())
    sess = _FakeSession()
    client = GleifClient(tmp / "raw", session=sess, min_interval=0, sleep=lambda s: None)

    csv = tmp / "t.csv"
    pd.DataFrame([
        {"accession_number": "a1", "issuer_name": "Fortress Ultimate Holdings, L.P.", "jurisdiction_of_inc": "DELAWARE", "issuer_city": "NEW YORK", "issuer_cik": 1},
        {"accession_number": "a2", "issuer_name": "India Acorn Fund II (Cayman) Ltd", "jurisdiction_of_inc": "CAYMAN ISLANDS", "issuer_city": "GRAND CAYMAN", "issuer_cik": 2},
        {"accession_number": "a3", "issuer_name": "Kagins Digital LLC", "jurisdiction_of_inc": "CALIFORNIA", "issuer_city": "TIBURON", "issuer_cik": 3},
        {"accession_number": "a4", "issuer_name": "TiGR, LLC", "jurisdiction_of_inc": "DELAWARE", "issuer_city": "WILMINGTON", "issuer_cik": 4},
        {"accession_number": "a5", "issuer_name": "HGI Opportunity Fund XX, LP", "jurisdiction_of_inc": "DELAWARE", "issuer_city": "NORFOLK", "issuer_cik": 5},
        {"accession_number": "a5", "issuer_name": "HGI Opportunity Fund XX, LP", "jurisdiction_of_inc": "DELAWARE", "issuer_city": "NORFOLK", "issuer_cik": 5},  # dup person row
    ]).to_csv(csv, index=False)

    best, stats = run(str(csv), str(tmp / "out"), None, client=client)
    b = best.set_index("accession_number")

    assert len(best) == 5, "should dedupe person-level rows to issuers"
    assert stats["retries"] >= 1, "429 should trigger a retry"
    assert b.loc["a1", "confidence"] == "high" and b.loc["a1", "lei"].startswith("5493")
    assert b.loc["a2", "category"] == "FUND" and b.loc["a2", "confidence"] == "high"
    assert b.loc["a3", "confidence"] == "none" or pd.isna(b.loc["a3", "legal_name"]) or b.loc["a3", "score"] < 0.6, "broken record must not crash or match"
    assert b.loc["a4", "confidence"] in ("none", "low"), "different company w/ similar token must not be high"
    assert b.loc["a5", "confidence"] == "none" and b.loc["a5", "n_candidates"] == 0
    assert to_gleif_jurisdiction("DELAWARE") == "US-DE" and to_gleif_jurisdiction("ALBERTA, CANADA") == "CA-AB"

    # cache: second run makes zero new HTTP calls
    n_before = len(sess.calls)
    client2 = GleifClient(tmp / "raw", session=sess, min_interval=0, sleep=lambda s: None)
    run(str(csv), str(tmp / "out2"), None, client=client2)
    assert len(sess.calls) == n_before and client2.stats["cache_hits"] > 0, "cache should serve repeat run"

    print(best[["issuer_name", "lei", "category", "score", "confidence", "name_sim", "juris_match"]].to_string())
    print("\nSELFTEST PASSED")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv")
    ap.add_argument("--out", default="gleif_out")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    if args.selftest:
        selftest()
    elif args.csv:
        best, stats = run(args.csv, args.out, args.limit)
        summarize(best, stats)
    else:
        ap.error("pass --csv or --selftest")