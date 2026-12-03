from datetime import date
from typing import Literal, Optional

import patito as pt
import polars as pl


class SECDocModel(pt.Model):
    """
    Validating the data which stores the URLs from the SEC website
    """
    # CIK number: use pt.field to reference the current column, or use the built-in regex parameter directly
    cik: str = pt.Field(
        constraints=pt.field.str.contains(r"^\d+$"),
        description="Central Index Key, stored as a numeric string"
    )
    
    # Company name: non-empty string
    company_name: str = pt.Field(
        min_length=1,
        description="Company name, cannot be empty"
    )
    
    # Form type: only D or D/A are allowed
    form_type: Literal["D", "D/A"] = pt.Field(
        description="Form type, limited to D or D/A"
    )
    
    # Filing date: must be a date type and not in the future
    date_filed: date = pt.Field(
        constraints=pt.field <= date(2026, 11, 30),
        description="Filing date, cannot be later than 2026-11-30"
    )
    
    # Filename: non-empty, typically an EDGAR path
    filename: str = pt.Field(
        constraints=pt.col('filename').str.ends_with(".txt"),
        description="EDGAR file path, must be a txt file"
    )


class FilingsModel(pt.Model):
    """Validate filings_df before parsing."""
    accession_number: str = pt.Field(pattern=r"^\d{10}-\d{2}-\d{6}$", 
        description="EDGAR accession number: CIK-year-sequence"
    )
    issuer_cik: str = pt.Field(
        pattern=r"^\d+$",
        description="Issuer CIK, numeric string with leading zeros preserved"
    )
    issuer_name: str = pt.Field(
        min_length=1,
        description="Issuer legal name, must not be empty"
    )
    submission_type: Literal["D", "D/A"] = pt.Field(
        description="Form D or amendment"
    )
    jurisdiction_of_inc: str = pt.Field(
        description="State/country of incorporation, core field for coverage analysis"
    )
    entity_type: str = pt.Field(
        description="Legal entity type (Corporation/LP/LLC etc.)"
    )
    industry: Optional[str] = pt.Field(
        default=None,
        description="Industry group, may be absent for some filings"
    )
    federal_exemptions: list[str] = pt.Field(
        description="Reg D exemption codes, e.g. ['06b', '3C']"
    )
    total_sold_num: Optional[float] = pt.Field(
        ge=0,
        description="Amount sold, may be null when 'Indefinite'"
    )
    num_investors: Optional[int] = pt.Field(
        ge=0,
        description="Number of investors, may be absent"
    )

class PersonsModel(pt.Model):
    """Validate persons_df before parsing."""
    accession_number: str = pt.Field(
        pattern=r"^\d{10}-\d{2}-\d{6}$",
        description="Foreign key to filings_df"
    )
    source: Literal["related_person", "signature_block", "sales_compensation"] = pt.Field(
        description="Which extraction path this person came from"
    )
    first_name: Optional[str] = pt.Field(
        default=None,
        description="First name, null for entity rows or signature_block"
    )
    middle_name: Optional[str] = pt.Field(
        default=None,
        description="Middle name, rarely populated"
    )
    last_name: Optional[str] = pt.Field(
        default=None,
        description="Last name, may contain entity suffix for GP LLCs"
    )
    name: Optional[str] = pt.Field(
        default=None,
        description="Full name from signature_block; null for related_person rows"
    )
    title: Optional[str] = pt.Field(
        default=None,
        description="Signer title from signature_block; null otherwise"
    )
    roles: Optional[list[str]] = pt.Field(
        default=None,
        description="Relationship roles; null for signature_block and sales_compensation rows"
    )
    relationship_clarification: Optional[str] = pt.Field(
        default=None,
        description="Free text explaining the relationship, often names the GP entity"
    )

    