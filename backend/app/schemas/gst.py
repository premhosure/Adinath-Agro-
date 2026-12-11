"""Pydantic schemas for GST Compliance & Return Preparation Reports (GSTR-1, GSTR-2B, GSTR-3B, Reconciliation)."""

from datetime import date, datetime
from decimal import Decimal
from typing import Literal
import uuid

from pydantic import BaseModel, Field

from app.schemas.insights import FiscalYearFilterOption

ItcClaimStatus = Literal["PENDING", "ELIGIBLE", "INELIGIBLE"]


class GstPeriodMeta(BaseModel):
    fiscal_year_id: uuid.UUID | None = None
    fiscal_year_label: str
    tax_period: str
    from_date: date
    to_date: date
    shop_gstin: str | None = None
    shop_name: str
    preparation_notice: str = (
        "Preparation report generated from posted ERP vouchers for CA review. Direct GSTN filing is disabled."
    )
    selectable_fiscal_years: list[FiscalYearFilterOption] = Field(default_factory=list)


class GstTaxBreakup(BaseModel):
    taxable_value: Decimal = Decimal("0.00")
    cgst: Decimal = Decimal("0.00")
    sgst: Decimal = Decimal("0.00")
    igst: Decimal = Decimal("0.00")
    cess: Decimal = Decimal("0.00")
    total_tax: Decimal = Decimal("0.00")
    invoice_value: Decimal = Decimal("0.00")
    document_count: int = 0


class Gstr1InvoiceRow(BaseModel):
    document_id: uuid.UUID
    document_number: str
    document_date: date
    document_type: str  # B2B | B2C_LARGE | B2C_SMALL | CREDIT_NOTE_B2B | CREDIT_NOTE_B2C | DEBIT_NOTE_PURCHASE_RETURN
    party_name: str
    party_gstin: str | None = None
    place_of_supply: str | None = None
    supply_type: str
    taxable_value: Decimal
    cgst: Decimal
    sgst: Decimal
    igst: Decimal
    total_tax: Decimal
    document_value: Decimal
    original_document_number: str | None = None


class Gstr1CustomerGstinSummaryRow(BaseModel):
    customer_id: uuid.UUID | None = None
    customer_name: str
    customer_gstin: str | None = None
    supply_category: str  # B2B | B2C
    invoice_count: int
    credit_note_count: int
    net_taxable_value: Decimal
    net_cgst: Decimal
    net_sgst: Decimal
    net_igst: Decimal
    net_total_tax: Decimal
    net_value: Decimal


class Gstr1ReportResponse(BaseModel):
    meta: GstPeriodMeta
    b2b_summary: GstTaxBreakup
    b2c_summary: GstTaxBreakup
    credit_notes_summary: GstTaxBreakup
    debit_notes_summary: GstTaxBreakup
    net_outward_summary: GstTaxBreakup
    b2b_rows: list[Gstr1InvoiceRow]
    b2c_rows: list[Gstr1InvoiceRow]
    credit_note_rows: list[Gstr1InvoiceRow]
    debit_note_rows: list[Gstr1InvoiceRow]
    customer_gstin_summary: list[Gstr1CustomerGstinSummaryRow]


class Gstr2bImportSummaryResponse(BaseModel):
    id: uuid.UUID
    tax_period: str
    file_name: str
    source_format: str
    total_entries: int
    matched_count: int
    mismatched_count: int
    missing_in_erp_count: int
    imported_at: datetime


class Gstr2bEntryResponse(BaseModel):
    id: uuid.UUID
    import_id: uuid.UUID
    row_number: int
    supplier_gstin: str
    supplier_name: str
    invoice_number: str
    invoice_date: date
    taxable_value: Decimal
    cgst_amount: Decimal
    sgst_amount: Decimal
    igst_amount: Decimal
    cess_amount: Decimal
    total_tax: Decimal
    invoice_value: Decimal
    gstr2b_itc_availability: str
    match_status: str
    itc_claim_status: str
    matched_supplier_bill_id: uuid.UUID | None = None
    matched_bill_number: str | None = None
    matched_bill_date: date | None = None
    matched_bill_taxable: Decimal | None = None
    matched_bill_tax: Decimal | None = None
    mismatch_reasons: list[str] = Field(default_factory=list)
    validated_at: datetime | None = None
    validation_notes: str | None = None


class Gstr2bMissingIn2bRow(BaseModel):
    bill_id: uuid.UUID
    bill_number: str
    supplier_invoice_number: str | None = None
    supplier_name: str
    supplier_gstin: str | None = None
    bill_date: date
    taxable_value: Decimal
    cgst: Decimal
    sgst: Decimal
    igst: Decimal
    total_tax: Decimal
    is_itc_eligible: bool


class Gstr2bItcStatusUpdateRequest(BaseModel):
    itc_claim_status: ItcClaimStatus
    notes: str | None = Field(default=None, max_length=500)


class Gstr2bReconciliationResponse(BaseModel):
    meta: GstPeriodMeta
    imports: list[Gstr2bImportSummaryResponse]
    matched_count: int
    mismatched_count: int
    missing_in_erp_count: int
    missing_in_2b_count: int
    eligible_itc_total: Decimal
    ineligible_itc_total: Decimal
    pending_itc_total: Decimal
    entries: list[Gstr2bEntryResponse]
    missing_in_2b_bills: list[Gstr2bMissingIn2bRow]


class Gstr3bLiabilityRow(BaseModel):
    tax_head: str  # IGST | CGST | SGST | TOTAL
    output_tax_liability: Decimal
    eligible_itc_books: Decimal
    itc_reversed: Decimal
    net_eligible_itc: Decimal
    ineligible_itc_books: Decimal
    validated_2b_eligible_itc: Decimal
    net_gst_payable: Decimal
    excess_itc_credit: Decimal


class GstGlReconciliationRow(BaseModel):
    account_code: str
    account_name: str
    register_net_amount: Decimal
    gl_net_amount: Decimal
    variance: Decimal
    status: str  # MATCHED | DISCREPANCY
    note: str


class Gstr3bReportResponse(BaseModel):
    meta: GstPeriodMeta
    outward_taxable_supplies: GstTaxBreakup
    credit_note_adjustments: GstTaxBreakup
    net_outward_liability: GstTaxBreakup
    eligible_itc_summary: GstTaxBreakup
    ineligible_itc_summary: GstTaxBreakup
    itc_reversals_summary: GstTaxBreakup
    net_itc_available: GstTaxBreakup
    validated_2b_itc: Decimal
    pending_2b_itc: Decimal
    tax_head_table: list[Gstr3bLiabilityRow]
    gl_reconciliation: list[GstGlReconciliationRow]
    warnings: list[str] = Field(default_factory=list)


class GstMismatchItem(BaseModel):
    category: str
    reference_number: str
    party_name: str
    party_gstin: str | None = None
    document_date: date | None = None
    register_tax: Decimal
    comparison_tax: Decimal
    variance: Decimal
    detail: str


class GstReconciliationReportResponse(BaseModel):
    meta: GstPeriodMeta
    sales_register_tax: Decimal
    gstr1_net_tax: Decimal
    output_gl_tax: Decimal
    sales_vs_gstr1_variance: Decimal
    sales_vs_gl_variance: Decimal
    purchase_eligible_itc_tax: Decimal
    purchase_ineligible_itc_tax: Decimal
    purchase_itc_reversals: Decimal
    gstr3b_net_itc: Decimal
    input_gl_net_itc: Decimal
    purchase_vs_gl_variance: Decimal
    gstr2b_matched_tax: Decimal
    gstr2b_validated_eligible_tax: Decimal
    purchase_vs_validated_2b_variance: Decimal
    missing_and_mismatch_items: list[GstMismatchItem]
    warnings: list[str] = Field(default_factory=list)


class GstComplianceOverviewResponse(BaseModel):
    meta: GstPeriodMeta
    gstr1: Gstr1ReportResponse
    gstr2b: Gstr2bReconciliationResponse
    gstr3b: Gstr3bReportResponse
    reconciliation: GstReconciliationReportResponse
