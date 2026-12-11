"""Standards-compliant XLSX (OOXML) and PDF 1.4 export builders for Business Insights and Ledgers."""

from collections.abc import Callable
from decimal import Decimal
import io
from xml.sax.saxutils import escape
import zipfile

from app.models.billing import ShopSettings
from app.schemas.insights import BusinessInsightsOverviewResponse
from app.schemas.ledger import (
    AgeingBreakdown,
    ControlAccountReconciliation,
    CustomerLedgerOverviewResponse,
    CustomerStatementResponse,
    LedgerStatementLine,
    SupplierLedgerOverviewResponse,
    SupplierStatementResponse,
)
from app.schemas.balance_sheet import BalanceSheetResponse
from app.schemas.gst import GstComplianceOverviewResponse
from app.schemas.cash_bank import (
    BankBookResponse,
    BankReconciliationStatementResponse,
    CashBookResponse,
    DailyClosingPreviewResponse,
    DailyClosingResponse,
    PaymentSummaryResponse,
    UpiRegisterResponse,
)


def _col_ref(col_idx: int) -> str:
    """Convert 1-based column index to Excel column letters (A, B, ..., AA)."""
    chars: list[str] = []
    n = col_idx
    while n > 0:
        n, rem = divmod(n - 1, 26)
        chars.append(chr(65 + rem))
    return "".join(reversed(chars))


def _xlsx_sheet_xml(rows: list[list[object]], *, bold_rows: set[int] | None = None) -> str:
    bold_set = bold_rows or {1}
    lines = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">',
        "<sheetData>",
    ]
    for r_idx, row in enumerate(rows, start=1):
        lines.append(f'<row r="{r_idx}">')
        style_attr = ' s="1"' if r_idx in bold_set else ""
        for c_idx, val in enumerate(row, start=1):
            cell_coord = f"{_col_ref(c_idx)}{r_idx}"
            if val is None:
                continue
            if isinstance(val, bool):
                lines.append(
                    f'<c r="{cell_coord}" t="inlineStr"{style_attr}><is><t>{escape("Yes" if val else "No")}</t></is></c>'
                )
            elif isinstance(val, (int, float, Decimal)):
                lines.append(f'<c r="{cell_coord}"{style_attr}><v>{val}</v></c>')
            else:
                text_val = escape(str(val))
                lines.append(
                    f'<c r="{cell_coord}" t="inlineStr"{style_attr}><is><t>{text_val}</t></is></c>'
                )
        lines.append("</row>")
    lines.append("</sheetData></worksheet>")
    return "".join(lines)


def build_xlsx_workbook(
    sheets: list[tuple[str, list[list[object]], set[int] | None]],
) -> bytes:
    """Generate a valid multi-sheet OOXML .xlsx workbook cleanly using stdlib zipfile."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        content_types = [
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">',
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
            '<Default Extension="xml" ContentType="application/xml"/>',
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>',
            '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>',
        ]
        wb_sheets: list[str] = []
        wb_rels: list[str] = []

        for idx, (sheet_name, rows, bold_rows) in enumerate(sheets, start=1):
            clean_name = escape(sheet_name[:31].replace("/", "-").replace("\\", "-"))
            content_types.append(
                f'<Override PartName="/xl/worksheets/sheet{idx}.xml" '
                'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            )
            wb_sheets.append(f'<sheet name="{clean_name}" sheetId="{idx}" r:id="rId{idx}"/>')
            wb_rels.append(
                f'<Relationship Id="rId{idx}" '
                'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
                f'Target="worksheets/sheet{idx}.xml"/>'
            )
            zf.writestr(f"xl/worksheets/sheet{idx}.xml", _xlsx_sheet_xml(rows, bold_rows=bold_rows))

        style_rid = len(sheets) + 1
        wb_rels.append(
            f'<Relationship Id="rId{style_rid}" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
            'Target="styles.xml"/>'
        )
        content_types.append("</Types>")
        zf.writestr("[Content_Types].xml", "".join(content_types))

        zf.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            "</Relationships>",
        )
        zf.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f"<sheets>{''.join(wb_sheets)}</sheets></workbook>",
        )
        zf.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f"{''.join(wb_rels)}</Relationships>",
        )
        zf.writestr(
            "xl/styles.xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<fonts count="2">'
            '<font><sz val="10"/><name val="Calibri"/></font>'
            '<font><b/><sz val="10"/><color rgb="FF123B63"/><name val="Calibri"/></font>'
            "</fonts>"
            '<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>'
            '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
            '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
            '<cellXfs count="2">'
            '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
            '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/>'
            "</cellXfs>"
            "</styleSheet>",
        )
    return buf.getvalue()


def build_insights_excel(
    overview: BusinessInsightsOverviewResponse,
    shop: ShopSettings,
) -> bytes:
    """Export all 5 Business Insights tabs as a multi-sheet .xlsx workbook matching active filters."""
    f = overview.filters
    pnl = overview.profit_and_loss
    sales = overview.sales_analysis
    exp = overview.expense_analysis
    inv = overview.inventory_valuation
    tr = overview.trends_comparison

    # Sheet 1: Profit & Loss
    pnl_rows: list[list[object]] = [
        [shop.shop_name, "Business Insights — Accrual Profit & Loss Statement"],
        ["Filter Window", f"{f.from_date.isoformat()} to {f.to_date.isoformat()}", "Financial Year", f.fiscal_year_label],
        ["Metric", "Amount (INR)", "Notes"],
        ["Gross Sales Revenue (excl. GST)", pnl.gross_sales_revenue, "Posted invoices & revenue journals (excludes draft/reversed)"],
        ["Less: Sales Returns & Allowances", pnl.sales_returns, "Contra-revenue credit notes & GL 4110"],
        ["Net Revenue", pnl.net_revenue, "Gross Sales Revenue - Sales Returns"],
        ["Less: Cost of Goods Sold (COGS)", pnl.cost_of_goods_sold, "Net GL 5100 (deliveries less return restorations)"],
        ["Gross Profit", pnl.gross_profit, f"Margin: {pnl.gross_margin_pct}%"],
        ["Less: Operating Expenses", pnl.operating_expenses, "GL Expense accounts excl. 5100 COGS"],
        ["Net Profit", pnl.net_profit, f"Net Margin: {pnl.net_margin_pct}%"],
        ["Output GST Collected (Memo)", pnl.output_gst_collected, "Excluded from revenue (statutory liability)"],
        ["Eligible Input GST ITC (Memo)", pnl.input_gst_itc, "GL 1310/1320/1330 input tax credit"],
        [],
        ["GL Account Code", "Section", "Particulars", "Amount (INR)"],
    ]
    for lr in pnl.ledger_rows:
        pnl_rows.append([lr.account_code, lr.section, lr.label, lr.amount])

    # Sheet 2: Sales Analysis
    sales_rows: list[list[object]] = [
        ["Sales Analysis Summary", f"{f.from_date.isoformat()} to {f.to_date.isoformat()}"],
        ["Posted Invoices", sales.posted_invoice_count, "Gross Sales Revenue", sales.gross_sales_revenue, "Returns (Taxable)", sales.sales_return_taxable_value, "Net Sales Revenue", sales.net_sales_revenue],
        [],
        ["Monthly Sales Trend", "Invoices", "Gross Revenue (INR)", "Returns (INR)", "Net Revenue (INR)"],
    ]
    for m in sales.monthly_sales:
        sales_rows.append([m.label, m.invoice_count, m.gross_revenue, m.return_value, m.net_revenue])
    sales_rows.extend([[], ["SKU", "Product", "Category", "Unit", "Qty Sold", "Taxable Revenue", "Return Value", "Net Revenue"]])
    for p in sales.sales_by_product:
        sales_rows.append([p.sku, p.name, p.category_name, p.uom, p.qty_sold, p.taxable_revenue, p.return_value, p.net_revenue])
    sales_rows.extend([[], ["Customer", "Invoices", "Taxable Revenue", "Gross Total", "Received", "Outstanding"]])
    for c in sales.sales_by_customer:
        sales_rows.append([c.customer_name, c.invoice_count, c.taxable_revenue, c.gross_total, c.amount_received, c.outstanding_amount])
    sales_rows.extend([[], ["Receipt Payment Mode", "Count", "Amount (INR)", "Share %"]])
    for pm in sales.payment_method_breakdown:
        sales_rows.append([pm.payment_mode, pm.transaction_count, pm.total_amount, pm.share_pct])

    # Sheet 3: Expense Analysis
    exp_rows: list[list[object]] = [
        ["Expense Analysis Summary", f"{f.from_date.isoformat()} to {f.to_date.isoformat()}"],
        ["Posted Vouchers", exp.posted_expense_count, "Voucher Total", exp.total_expenses, "Paid", exp.paid_amount, "Outstanding", exp.outstanding_amount],
        [],
        ["Category", "GL Code", "Count", "Taxable", "GST", "Total Amount", "Paid", "Outstanding", "Share %"],
    ]
    for cat in exp.category_wise_expenses:
        exp_rows.append([cat.category_name, cat.account_code, cat.expense_count, cat.taxable_amount, cat.gst_amount, cat.total_amount, cat.paid_amount, cat.outstanding_amount, cat.share_pct])
    exp_rows.extend([[], ["Payment Mode", "Payments", "Amount Paid (INR)", "Share %"]])
    for pm in exp.payment_method_breakdown:
        exp_rows.append([pm.payment_mode, pm.transaction_count, pm.total_amount, pm.share_pct])

    # Sheet 4: Inventory Valuation (WAC)
    inv_rows: list[list[object]] = [
        ["Inventory Valuation (Weighted Average Cost — Selling price excluded)"],
        ["Active Goods", inv.total_active_goods, "Total Stock Qty", inv.total_stock_qty, "Total WAC Value (INR)", inv.total_stock_value, "Low Stock Items", inv.low_stock_count],
        [],
        ["SKU", "Product", "Category", "Unit", "On Hand Qty", "Quarantined Qty", "Damaged Qty", "WAC Rate", "Stock Value (WAC)", "Low Stock"],
    ]
    for p in inv.product_valuation:
        inv_rows.append([p.sku, p.name, p.category_name, p.base_uom, p.quantity_on_hand, p.quarantined_quantity, p.damaged_quantity, p.weighted_avg_cost, p.stock_value, p.is_low_stock])
    inv_rows.extend([[], ["Batch Number", "SKU", "Product", "Expiry Date", "Days Left", "Status", "On Hand Qty", "WAC Value"]])
    for b in inv.expiry_batches:
        inv_rows.append([b.batch_number, b.sku, b.product_name, b.expiry_date.isoformat(), b.days_to_expiry, b.expiry_status, b.quantity_on_hand, b.stock_value])

    # Sheet 5: Trends & Comparison
    comp = tr.period_comparison
    trend_rows: list[list[object]] = [
        ["Trends & Period Comparison"],
        ["Period", "From Date", "To Date", "Net Revenue", "COGS", "Gross Profit", "Operating Expenses", "Net Profit"],
        [comp.current.label, comp.current.from_date.isoformat(), comp.current.to_date.isoformat(), comp.current.net_revenue, comp.current.cost_of_goods_sold, comp.current.gross_profit, comp.current.operating_expenses, comp.current.net_profit],
        [comp.previous.label, comp.previous.from_date.isoformat(), comp.previous.to_date.isoformat(), comp.previous.net_revenue, comp.previous.cost_of_goods_sold, comp.previous.gross_profit, comp.previous.operating_expenses, comp.previous.net_profit],
        [],
        ["Month", "Gross Sales", "Returns", "Net Revenue", "COGS", "Gross Profit", "Operating Expenses", "Net Profit"],
    ]
    for m in tr.monthly_series:
        trend_rows.append([m.label, m.gross_sales, m.sales_returns, m.net_revenue, m.cogs, m.gross_profit, m.operating_expenses, m.net_profit])

    return build_xlsx_workbook(
        [
            ("Profit & Loss", pnl_rows, {1, 3, 10, 14}),
            ("Sales Analysis", sales_rows, {1, 4}),
            ("Expense Analysis", exp_rows, {1, 4}),
            ("Inventory Valuation", inv_rows, {1, 4}),
            ("Trends & Comparison", trend_rows, {1, 2, 6}),
        ]
    )


def _pdf_escape(text: str) -> str:
    safe = (
        str(text)
        .replace("₹", "Rs. ")
        .replace("–", "-")
        .replace("—", "-")
        .encode("latin-1", "replace")
        .decode("latin-1")
    )
    return safe.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


class _SimplePdfBuilder:
    """Clean A4 PDF 1.4 multi-page tabular report writer using Type1 Helvetica fonts."""

    def __init__(self, *, footer_label: str = "Adinath Agro Service ERP") -> None:
        self.pages: list[list[str]] = []
        self.commands: list[str] = []
        self.footer_label = footer_label
        self.continuation_header: Callable[[], None] | None = None
        self._in_header = False
        self.y = 805
        self.new_page()

    def set_continuation_header(self, callback: Callable[[], None] | None) -> None:
        self.continuation_header = callback

    def new_page(self) -> None:
        if self.commands:
            self.pages.append(self.commands)
        self.commands = []
        self.y = 805
        if self.continuation_header is not None and not self._in_header:
            self._in_header = True
            try:
                self.continuation_header()
            finally:
                self._in_header = False

    def ensure_space(self, needed: int = 24) -> None:
        if self.y - needed < 54:
            self.new_page()

    def banner(self, title: str, subtitle: str) -> None:
        self.commands.append("0.071 0.231 0.388 rg 36 760 523 50 re f")
        self.commands.append(
            f"BT /F2 15 Tf 1 1 1 rg 48 790 Td ({_pdf_escape(title)}) Tj ET"
        )
        self.commands.append(
            f"BT /F1 9 Tf 0.85 0.91 0.96 rg 48 773 Td ({_pdf_escape(subtitle)}) Tj ET"
        )
        self.commands.append("0 0 0 rg")
        self.y = 742

    def section(self, heading: str) -> None:
        self.ensure_space(36)
        self.y -= 8
        self.commands.append(f"0.157 0.404 0.647 rg 36 {self.y - 3} 523 16 re f")
        self.commands.append(
            f"BT /F2 10 Tf 1 1 1 rg 42 {self.y + 1} Td ({_pdf_escape(heading)}) Tj ET"
        )
        self.commands.append("0 0 0 rg")
        self.y -= 20

    def row(self, cols: list[tuple[int, str]], *, bold: bool = False) -> None:
        self.ensure_space(16)
        font = "/F2" if bold else "/F1"
        for x, val in cols:
            self.commands.append(
                f"BT {font} 8.8 Tf 0.149 0.204 0.271 rg {x} {self.y} Td ({_pdf_escape(val)}) Tj ET"
            )
        self.commands.append(
            f"0.84 0.87 0.90 RG 0.4 w 36 {self.y - 4} m 559 {self.y - 4} l S"
        )
        self.y -= 15

    def build(self) -> bytes:
        pages_all = [*self.pages, self.commands] if self.commands else self.pages
        total_pages = max(len(pages_all), 1)
        rendered_pages: list[list[str]] = []
        for page_idx, cmds in enumerate(pages_all, start=1):
            with_footer = [
                *cmds,
                "0.84 0.87 0.90 RG 0.5 w 36 38 m 559 38 l S",
                f"BT /F1 8 Tf 0.443 0.502 0.588 rg 40 24 Td ({_pdf_escape(self.footer_label)}) Tj ET",
                f"BT /F1 8 Tf 0.443 0.502 0.588 rg 492 24 Td ({_pdf_escape(f'Page {page_idx} of {total_pages}')}) Tj ET",
            ]
            rendered_pages.append(with_footer)

        objects: list[bytes] = []

        # 1: Catalog, 2: Pages, 3: F1 Helvetica, 4: F2 Helvetica-Bold
        objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
        page_obj_nums = [5 + i * 2 for i in range(len(rendered_pages))]
        kids_str = " ".join(f"{n} 0 R" for n in page_obj_nums)
        objects.append(f"<< /Type /Pages /Kids [ {kids_str} ] /Count {len(rendered_pages)} >>".encode("latin-1"))
        objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
        objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")

        for idx, cmds in enumerate(rendered_pages):
            page_num = 5 + idx * 2
            content_num = page_num + 1
            stream_bytes = "\n".join(cmds).encode("latin-1")
            objects.append(
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
                f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents {content_num} 0 R >>".encode("latin-1")
            )
            objects.append(
                f"<< /Length {len(stream_bytes)} >>\nstream\n".encode("latin-1")
                + stream_bytes
                + b"\nendstream"
            )

        out = bytearray(b"%PDF-1.4\n")
        offsets: list[int] = [0]
        for idx, obj in enumerate(objects, start=1):
            offsets.append(len(out))
            out.extend(f"{idx} 0 obj\n".encode("latin-1"))
            out.extend(obj)
            out.extend(b"\nendobj\n")

        xref_pos = len(out)
        out.extend(f"xref\n0 {len(objects) + 1}\n".encode("latin-1"))
        out.extend(b"0000000000 65535 f \n")
        for off in offsets[1:]:
            out.extend(f"{off:010d} 00000 n \n".encode("latin-1"))
        out.extend(
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("latin-1")
        )
        return bytes(out)


def build_insights_pdf(
    overview: BusinessInsightsOverviewResponse,
    shop: ShopSettings,
) -> bytes:
    """Render a structured A4 Business Insights summary PDF matching active date & FY filters."""
    f = overview.filters
    pnl = overview.profit_and_loss
    sales = overview.sales_analysis
    exp = overview.expense_analysis
    inv = overview.inventory_valuation
    tr = overview.trends_comparison

    pdf = _SimplePdfBuilder()
    sub = f"Business Insights Report | Period: {f.from_date.isoformat()} to {f.to_date.isoformat()} | {f.fiscal_year_label}"
    pdf.banner(f"{shop.shop_name} - Business Insights", sub)

    pdf.section("1. Accrual Profit & Loss Statement")
    pdf.row([(42, "Particulars"), (390, "Amount (Rs.)")], bold=True)
    pdf.row([(42, "Gross Sales Revenue (excl. GST)"), (390, f"{pnl.gross_sales_revenue:,.2f}")])
    pdf.row([(42, "Less: Sales Returns & Allowances"), (390, f"-{pnl.sales_returns:,.2f}")])
    pdf.row([(42, "Net Revenue"), (390, f"{pnl.net_revenue:,.2f}")], bold=True)
    pdf.row([(42, "Less: Cost of Goods Sold (COGS)"), (390, f"-{pnl.cost_of_goods_sold:,.2f}")])
    pdf.row([(42, f"Gross Profit ({pnl.gross_margin_pct}% margin)"), (390, f"{pnl.gross_profit:,.2f}")], bold=True)
    pdf.row([(42, "Less: Operating Expenses"), (390, f"-{pnl.operating_expenses:,.2f}")])
    pdf.row([(42, f"Net Profit ({pnl.net_margin_pct}% margin)"), (390, f"{pnl.net_profit:,.2f}")], bold=True)
    pdf.row([(42, f"Excluded drafts: {pnl.excluded_draft_count} | Excluded reversed: {pnl.excluded_reversed_count}"), (390, f"Out GST: {pnl.output_gst_collected:,.2f}")])

    pdf.section("2. Sales Analysis (Top Products & Payment Mix)")
    pdf.row([(42, "Product"), (260, "Qty Sold"), (360, "Taxable Sales"), (470, "Returns")], bold=True)
    if not sales.top_selling_products:
        pdf.row([(42, "No posted sales recorded in selected period.")])
    for p in sales.top_selling_products[:10]:
        pdf.row([
            (42, f"{p.sku} - {p.name[:30]}"),
            (260, f"{p.qty_sold} {p.uom}"),
            (360, f"Rs. {p.taxable_revenue:,.2f}"),
            (470, f"Rs. {p.return_value:,.2f}"),
        ])
    pdf.row([
        (42, f"Invoices: {sales.posted_invoice_count} | Collections: Rs. {sales.total_collections:,.2f}"),
        (360, f"Net Sales: Rs. {sales.net_sales_revenue:,.2f}"),
    ], bold=True)

    pdf.section("3. Expense Analysis (Categories & Settlements)")
    pdf.row([(42, "Expense Category"), (240, "Count"), (320, "Total"), (420, "Paid"), (500, "Open")], bold=True)
    if not exp.category_wise_expenses:
        pdf.row([(42, "No posted expenses recorded in selected period.")])
    for c in exp.category_wise_expenses[:12]:
        pdf.row([
            (42, f"{c.category_name[:28]} ({c.account_code})"),
            (240, str(c.expense_count)),
            (320, f"{c.total_amount:,.2f}"),
            (420, f"{c.paid_amount:,.2f}"),
            (500, f"{c.outstanding_amount:,.2f}"),
        ])

    pdf.section("4. Inventory Valuation (Weighted Average Cost)")
    pdf.row([(42, "Product"), (245, "Category"), (350, "On Hand"), (430, "WAC Rate"), (500, "WAC Value")], bold=True)
    for p in inv.product_valuation[:15]:
        pdf.row([
            (42, f"{p.sku} - {p.name[:24]}"),
            (245, p.category_name[:16]),
            (350, f"{p.quantity_on_hand} {p.base_uom}"),
            (430, f"{p.weighted_avg_cost:,.2f}"),
            (500, f"{p.stock_value:,.2f}"),
        ])
    pdf.row([
        (42, f"Total Stock Value (WAC): Rs. {inv.total_stock_value:,.2f} | Low Stock: {inv.low_stock_count} | Expiring/Expired: {inv.near_expiry_batch_count + inv.expired_batch_count}"),
    ], bold=True)

    pdf.section("5. Period Comparison & Monthly Trends")
    comp = tr.period_comparison
    pdf.row([(42, "Period Window"), (250, "Net Revenue"), (350, "Gross Profit"), (445, "Expenses"), (510, "Net Profit")], bold=True)
    pdf.row([
        (42, comp.current.label[:34]),
        (250, f"{comp.current.net_revenue:,.2f}"),
        (350, f"{comp.current.gross_profit:,.2f}"),
        (445, f"{comp.current.operating_expenses:,.2f}"),
        (510, f"{comp.current.net_profit:,.2f}"),
    ])
    pdf.row([
        (42, comp.previous.label[:34]),
        (250, f"{comp.previous.net_revenue:,.2f}"),
        (350, f"{comp.previous.gross_profit:,.2f}"),
        (445, f"{comp.previous.operating_expenses:,.2f}"),
        (510, f"{comp.previous.net_profit:,.2f}"),
    ])

    return pdf.build()


# ---------------------------------------------------------------------------
# Customer & Supplier Ledger / Statement Export Builders
# ---------------------------------------------------------------------------


def _reconciliation_sheet_rows(reconciliation: list[ControlAccountReconciliation]) -> list[list[object]]:
    rows: list[list[object]] = [
        ["Control Account", "Account Name", "GL Debit", "GL Credit", "GL Net Balance", "Subledger Balance", "Variance", "Reconciled", "Note"]
    ]
    for r in reconciliation:
        rows.append([
            r.account_code,
            r.account_name,
            r.gl_total_debit,
            r.gl_total_credit,
            r.gl_net_balance,
            r.subledger_balance,
            r.variance,
            r.is_reconciled,
            r.note or "",
        ])
    return rows


def _append_reconciliation_pdf(pdf: _SimplePdfBuilder, reconciliation: list[ControlAccountReconciliation]) -> None:
    pdf.section("GL Control Account Reconciliation")
    pdf.row([(40, "Code"), (92, "Account"), (232, "GL Net"), (320, "Subledger"), (412, "Variance"), (492, "Status")], bold=True)
    for r in reconciliation:
        pdf.row([
            (40, r.account_code),
            (92, r.account_name[:22]),
            (232, f"{r.gl_net_balance:,.2f}"),
            (320, f"{r.subledger_balance:,.2f}"),
            (412, f"{r.variance:,.2f}"),
            (492, "RECONCILED" if r.is_reconciled else "VARIANCE"),
        ])


def _append_ageing_pdf(pdf: _SimplePdfBuilder, label: str, ageing: AgeingBreakdown) -> None:
    pdf.section(f"{label} Ageing Breakdown")
    pdf.row([(40, "Current (Not Due)"), (135, "1-30 Days"), (225, "31-60 Days"), (315, "61-90 Days"), (405, "90+ Days"), (490, "Total Overdue")], bold=True)
    pdf.row([
        (40, f"Rs. {ageing.current_not_due:,.2f}"),
        (135, f"Rs. {ageing.days_1_30:,.2f}"),
        (225, f"Rs. {ageing.days_31_60:,.2f}"),
        (315, f"Rs. {ageing.days_61_90:,.2f}"),
        (405, f"Rs. {ageing.days_90_plus:,.2f}"),
        (490, f"Rs. {ageing.overdue_total:,.2f}"),
    ], bold=True)


def _statement_entries_sheet_rows(
    entries: list[LedgerStatementLine],
    *,
    from_date_str: str,
    to_date_str: str,
    opening_balance: Decimal,
    opening_type: str,
    total_debit: Decimal,
    total_credit: Decimal,
    closing_balance: Decimal,
    closing_type: str,
) -> tuple[list[list[object]], set[int]]:
    rows: list[list[object]] = [
        ["Date", "Type", "Document No", "Reference", "Description", "Status", "Journal No", "Debit", "Credit", "Running Balance", "Bal Type"],
        [from_date_str, "OPENING", "OPENING-BAL", "", "Opening Balance brought forward", "POSTED", "", "", "", opening_balance, opening_type],
    ]
    for e in entries:
        rows.append([
            e.entry_date.isoformat(),
            e.transaction_type,
            e.document_number,
            e.reference_number or "",
            e.description,
            e.status,
            e.journal_entry_number or "",
            e.debit_amount,
            e.credit_amount,
            e.running_balance,
            e.balance_type,
        ])
    closing_row_idx = len(rows) + 1
    rows.append([
        to_date_str,
        "CLOSING",
        "CLOSING-BAL",
        "",
        "Period Totals & Closing Balance",
        "POSTED",
        "",
        total_debit,
        total_credit,
        closing_balance,
        closing_type,
    ])
    return rows, {1, 2, closing_row_idx}


def _append_statement_pdf_entries(
    pdf: _SimplePdfBuilder,
    banner_title: str,
    banner_subtitle: str,
    entries: list[LedgerStatementLine],
    *,
    from_date_str: str,
    to_date_str: str,
    opening_balance: Decimal,
    opening_type: str,
    total_debit: Decimal,
    total_credit: Decimal,
    closing_balance: Decimal,
    closing_type: str,
) -> None:
    def _cont_header() -> None:
        pdf.banner(f"{banner_title} (Continued)", banner_subtitle)
        pdf.row([(40, "Date"), (98, "Doc / Type"), (208, "Description"), (340, "Debit"), (405, "Credit"), (470, "Balance")], bold=True)

    pdf.set_continuation_header(_cont_header)
    pdf.section("Account Transaction Statement")
    pdf.row([(40, "Date"), (98, "Doc / Type"), (208, "Description"), (340, "Debit"), (405, "Credit"), (470, "Balance")], bold=True)
    pdf.row([
        (40, from_date_str),
        (98, "OPENING"),
        (208, "Opening Balance b/f"),
        (340, "-"),
        (405, "-"),
        (470, f"{opening_balance:,.2f} {opening_type}"),
    ], bold=True)
    if not entries:
        pdf.row([(40, "No ledger transactions recorded in this date window.")])
    for e in entries:
        status_tag = f" [{e.status}]" if not e.affects_balance else ""
        doc_label = f"{e.document_number} ({e.transaction_type[:4]})"
        pdf.row([
            (40, e.entry_date.isoformat()),
            (98, doc_label[:20]),
            (208, f"{e.description[:22]}{status_tag}"[:26]),
            (340, f"{e.debit_amount:,.2f}"),
            (405, f"{e.credit_amount:,.2f}"),
            (470, f"{e.running_balance:,.2f} {e.balance_type}"),
        ])
    pdf.row([
        (40, to_date_str),
        (98, "CLOSING"),
        (208, "Period Totals & Closing"),
        (340, f"{total_debit:,.2f}"),
        (405, f"{total_credit:,.2f}"),
        (470, f"{closing_balance:,.2f} {closing_type}"),
    ], bold=True)
    pdf.set_continuation_header(None)


def build_customer_ledger_excel(overview: CustomerLedgerOverviewResponse, shop: ShopSettings) -> bytes:
    """Export Customer Ledger overview, ageing, and GL control reconciliation to Excel."""
    s = overview.summary
    window = f"{overview.from_date.isoformat()} to {overview.to_date.isoformat()}" if overview.from_date and overview.to_date else f"As of {overview.as_of_date.isoformat()}"
    summary_rows: list[list[object]] = [
        [shop.shop_name, "Customer Ledger Overview", f"GSTIN: {shop.gstin or 'N/A'}"],
        ["Reporting Window", window, f"As of Date: {overview.as_of_date.isoformat()}"],
        [],
        ["Metric", "Value", "Metric", "Value"],
        ["Total Customers", s.total_customers, "Active With Balance", s.active_customers_with_balance],
        ["Total Invoiced", s.total_invoiced, "Total Receipts", s.total_receipts],
        ["Outstanding Receivable", s.total_receivable, "Overdue Receivable", s.overdue_receivable],
        ["Unallocated Advances", s.total_unallocated_advances, "Unsettled Return Credits", s.total_unsettled_return_credits],
        ["Pending Offline UPI", s.pending_offline_receipts, "Net Customer Position", s.net_customer_position],
    ]
    ledger_rows: list[list[object]] = [[
        "Code", "Customer Name", "Category", "Phone", "GSTIN", "Credit Limit", "Terms", "Active",
        "Invoiced", "Receipts", "Returns Credited", "Refunded", "Outstanding Receivable",
        "Unallocated Advance", "Unsettled Return Cr", "Pending Offline UPI",
        "Net Balance", "Bal Type", "Current", "1-30d", "31-60d", "61-90d", "90+d", "Overdue Total",
    ]]
    for c in overview.items:
        ledger_rows.append([
            c.customer_code, c.name, c.customer_category, c.phone or "", c.gstin or "", c.credit_limit,
            c.payment_terms or "", c.is_active, c.total_invoiced, c.total_receipts, c.total_returns_credited,
            c.total_refunded, c.outstanding_receivable, c.unallocated_advance, c.unsettled_return_credit,
            c.pending_offline_receipts, c.net_balance, c.net_balance_type,
            c.ageing.current_not_due, c.ageing.days_1_30, c.ageing.days_31_60, c.ageing.days_61_90,
            c.ageing.days_90_plus, c.ageing.overdue_total,
        ])
    recon_rows = _reconciliation_sheet_rows(overview.reconciliation)
    return build_xlsx_workbook([
        ("Summary", summary_rows, {1, 4}),
        ("Customer Ledger", ledger_rows, {1}),
        ("GL Reconciliation", recon_rows, {1}),
    ])


def build_customer_ledger_pdf(overview: CustomerLedgerOverviewResponse, shop: ShopSettings) -> bytes:
    """Export Customer Ledger overview & GL reconciliation as multi-page A4 PDF."""
    s = overview.summary
    pdf = _SimplePdfBuilder(footer_label=f"{shop.shop_name} | Customer Ledger | As of {overview.as_of_date.isoformat()}")
    sub = f"GSTIN: {shop.gstin or 'N/A'} | As of: {overview.as_of_date.isoformat()} | Customers: {overview.total}"
    title = f"{shop.shop_name} - Customer Ledger Overview"
    pdf.banner(title, sub)

    pdf.section("Receivables Control Summary")
    pdf.row([(40, "Metric"), (200, "Amount (Rs.)"), (310, "Metric"), (470, "Amount (Rs.)")], bold=True)
    pdf.row([(40, "Total Invoiced"), (200, f"{s.total_invoiced:,.2f}"), (310, "Total Receipts"), (470, f"{s.total_receipts:,.2f}")])
    pdf.row([(40, "Outstanding Receivable"), (200, f"{s.total_receivable:,.2f}"), (310, "Overdue Receivable"), (470, f"{s.overdue_receivable:,.2f}")])
    pdf.row([(40, "Unallocated Advances"), (200, f"{s.total_unallocated_advances:,.2f}"), (310, "Unsettled Return Credits"), (470, f"{s.total_unsettled_return_credits:,.2f}")])
    pdf.row([(40, "Pending Offline UPI"), (200, f"{s.pending_offline_receipts:,.2f}"), (310, "Net Position (AR-Adv-Cr)"), (470, f"{s.net_customer_position:,.2f}")], bold=True)

    _append_reconciliation_pdf(pdf, overview.reconciliation)

    def _cont() -> None:
        pdf.banner(f"{title} (Continued)", sub)
        pdf.row([(40, "Customer"), (172, "Invoiced"), (238, "Receipts"), (304, "Receivable"), (372, "Overdue"), (436, "Adv/Cr"), (496, "Net Bal")], bold=True)

    pdf.set_continuation_header(_cont)
    pdf.section("Customer-wise Ledger Balances & Ageing")
    pdf.row([(40, "Customer"), (172, "Invoiced"), (238, "Receipts"), (304, "Receivable"), (372, "Overdue"), (436, "Adv/Cr"), (496, "Net Bal")], bold=True)
    if not overview.items:
        pdf.row([(40, "No customers matched the selected filter.")])
    for c in overview.items:
        adv_cr = c.unallocated_advance + c.unsettled_return_credit
        pdf.row([
            (40, f"{c.customer_code} {c.name}"[:22]),
            (172, f"{c.total_invoiced:,.2f}"),
            (238, f"{c.total_receipts:,.2f}"),
            (304, f"{c.outstanding_receivable:,.2f}"),
            (372, f"{c.ageing.overdue_total:,.2f}"),
            (436, f"{adv_cr:,.2f}"),
            (496, f"{c.net_balance:,.2f} {c.net_balance_type}"),
        ])
    pdf.set_continuation_header(None)
    return pdf.build()


def build_customer_statement_excel(stmt: CustomerStatementResponse, shop: ShopSettings) -> bytes:
    """Export an individual Customer Account Statement to multi-sheet Excel."""
    c = stmt.customer
    header_rows: list[list[object]] = [
        [shop.shop_name, "Customer Account Statement", f"GSTIN: {shop.gstin or 'N/A'}"],
        ["Customer Code", c.customer_code, "Customer Name", c.name, "Category", c.customer_category],
        ["Phone", c.phone or "", "Business Name", c.business_name or "", "GSTIN", c.gstin or ""],
        ["Credit Limit", c.credit_limit, "Payment Terms", c.payment_terms or "", "Period", f"{stmt.from_date.isoformat()} to {stmt.to_date.isoformat()}"],
        [],
        ["Opening Balance", stmt.opening_balance, stmt.opening_balance_type, "Total Debit", stmt.total_debit, "Total Credit", stmt.total_credit],
        ["Closing Balance", stmt.closing_balance, stmt.closing_balance_type, "Open Receivable", c.outstanding_receivable, "Overdue", c.ageing.overdue_total],
    ]
    entry_rows, entry_bold = _statement_entries_sheet_rows(
        stmt.entries,
        from_date_str=stmt.from_date.isoformat(),
        to_date_str=stmt.to_date.isoformat(),
        opening_balance=stmt.opening_balance,
        opening_type=stmt.opening_balance_type,
        total_debit=stmt.total_debit,
        total_credit=stmt.total_credit,
        closing_balance=stmt.closing_balance,
        closing_type=stmt.closing_balance_type,
    )
    open_inv_rows: list[list[object]] = [
        ["Invoice No", "Invoice Date", "Due Date", "Pay Status", "Delivery", "Grand Total", "Received", "Return Cr", "Outstanding", "Days Overdue", "Bucket"]
    ]
    for inv in stmt.open_invoices:
        open_inv_rows.append([
            inv.invoice_number, inv.invoice_date.isoformat(), inv.due_date.isoformat() if inv.due_date else "",
            inv.payment_status, inv.delivery_status, inv.grand_total, inv.amount_received,
            inv.credit_note_applied, inv.outstanding_amount, inv.days_overdue, inv.ageing_bucket,
        ])
    return build_xlsx_workbook([
        ("Account Summary", header_rows, {1, 6, 7}),
        ("Statement Ledger", entry_rows, entry_bold),
        ("Open Invoices & Ageing", open_inv_rows, {1}),
    ])


def build_customer_statement_pdf(stmt: CustomerStatementResponse, shop: ShopSettings) -> bytes:
    """Export an individual Customer Account Statement as multi-page A4 PDF."""
    c = stmt.customer
    title = f"{shop.shop_name} - Customer Statement"
    sub = f"{c.customer_code} - {c.name} | Period: {stmt.from_date.isoformat()} to {stmt.to_date.isoformat()} | GSTIN: {c.gstin or 'N/A'}"
    pdf = _SimplePdfBuilder(footer_label=f"{shop.shop_name} | {c.customer_code} {c.name} | Statement")
    pdf.banner(title, sub)

    pdf.section("Customer Account Summary")
    pdf.row([(40, "Phone / Business"), (170, f"{c.phone or '-'} / {(c.business_name or '-')[:22]}"), (340, "Credit Limit / Terms"), (470, f"{c.credit_limit:,.2f} / {(c.payment_terms or '-')[:12]}")])
    pdf.row([(40, "Opening Balance"), (170, f"Rs. {stmt.opening_balance:,.2f} {stmt.opening_balance_type}"), (340, "Closing Balance"), (470, f"Rs. {stmt.closing_balance:,.2f} {stmt.closing_balance_type}")], bold=True)
    pdf.row([(40, "Open Receivable"), (170, f"Rs. {c.outstanding_receivable:,.2f}"), (340, "Unallocated Advance / Ret Cr"), (470, f"Rs. {(c.unallocated_advance + c.unsettled_return_credit):,.2f}")])

    _append_ageing_pdf(pdf, "Receivable", stmt.ageing)
    _append_statement_pdf_entries(
        pdf,
        title,
        sub,
        stmt.entries,
        from_date_str=stmt.from_date.isoformat(),
        to_date_str=stmt.to_date.isoformat(),
        opening_balance=stmt.opening_balance,
        opening_type=stmt.opening_balance_type,
        total_debit=stmt.total_debit,
        total_credit=stmt.total_credit,
        closing_balance=stmt.closing_balance,
        closing_type=stmt.closing_balance_type,
    )

    if stmt.open_invoices:
        pdf.section("Open Invoices & Overdue Status")
        pdf.row([(40, "Invoice No"), (135, "Date"), (215, "Due Date"), (295, "Grand Total"), (395, "Outstanding"), (485, "Ageing")], bold=True)
        for inv in stmt.open_invoices:
            pdf.row([
                (40, inv.invoice_number),
                (135, inv.invoice_date.isoformat()),
                (215, inv.due_date.isoformat() if inv.due_date else "-"),
                (295, f"{inv.grand_total:,.2f}"),
                (395, f"{inv.outstanding_amount:,.2f}"),
                (485, f"{inv.ageing_bucket} ({inv.days_overdue}d)"),
            ])
    return pdf.build()


def build_supplier_ledger_excel(overview: SupplierLedgerOverviewResponse, shop: ShopSettings) -> bytes:
    """Export Supplier Ledger overview, ageing, and GL control reconciliation to Excel."""
    s = overview.summary
    window = f"{overview.from_date.isoformat()} to {overview.to_date.isoformat()}" if overview.from_date and overview.to_date else f"As of {overview.as_of_date.isoformat()}"
    summary_rows: list[list[object]] = [
        [shop.shop_name, "Supplier Ledger Overview", f"GSTIN: {shop.gstin or 'N/A'}"],
        ["Reporting Window", window, f"As of Date: {overview.as_of_date.isoformat()}"],
        [],
        ["Metric", "Value", "Metric", "Value"],
        ["Total Suppliers", s.total_suppliers, "Active With Balance", s.active_suppliers_with_balance],
        ["Total GRN Value", s.total_grn_value, "Total Supplier Bills", s.total_billed],
        ["Total Supplier Paid", s.total_paid, "Outstanding Payable", s.total_payable],
        ["Unbilled GRNI", s.total_unbilled_grni, "Supplier Advances", s.total_supplier_advances],
        ["Overdue Payable", s.overdue_payable, "Net Supplier Position", s.net_supplier_position],
    ]
    ledger_rows: list[list[object]] = [[
        "Code", "Supplier Name", "Contact", "Phone", "GSTIN", "Credit Limit", "Terms", "Active",
        "GRN Value", "Billed", "Paid", "Debit Notes", "Outstanding Payable", "Unbilled GRNI",
        "Unallocated Advance", "Net Balance", "Bal Type",
        "Current", "1-30d", "31-60d", "61-90d", "90+d", "Overdue Total",
    ]]
    for sup in overview.items:
        ledger_rows.append([
            sup.supplier_code, sup.name, sup.contact_person or "", sup.phone or "", sup.gstin or "",
            sup.credit_limit, sup.payment_terms or "", sup.is_active, sup.total_grn_value, sup.total_billed,
            sup.total_paid, sup.total_debit_notes, sup.outstanding_payable, sup.unbilled_grni,
            sup.unallocated_advance, sup.net_balance, sup.net_balance_type,
            sup.ageing.current_not_due, sup.ageing.days_1_30, sup.ageing.days_31_60, sup.ageing.days_61_90,
            sup.ageing.days_90_plus, sup.ageing.overdue_total,
        ])
    recon_rows = _reconciliation_sheet_rows(overview.reconciliation)
    return build_xlsx_workbook([
        ("Summary", summary_rows, {1, 4}),
        ("Supplier Ledger", ledger_rows, {1}),
        ("GL Reconciliation", recon_rows, {1}),
    ])


def build_supplier_ledger_pdf(overview: SupplierLedgerOverviewResponse, shop: ShopSettings) -> bytes:
    """Export Supplier Ledger overview & GL reconciliation as multi-page A4 PDF."""
    s = overview.summary
    pdf = _SimplePdfBuilder(footer_label=f"{shop.shop_name} | Supplier Ledger | As of {overview.as_of_date.isoformat()}")
    sub = f"GSTIN: {shop.gstin or 'N/A'} | As of: {overview.as_of_date.isoformat()} | Suppliers: {overview.total}"
    title = f"{shop.shop_name} - Supplier Ledger Overview"
    pdf.banner(title, sub)

    pdf.section("Payables & GRNI Control Summary")
    pdf.row([(40, "Metric"), (200, "Amount (Rs.)"), (310, "Metric"), (470, "Amount (Rs.)")], bold=True)
    pdf.row([(40, "Total GRN Receipts"), (200, f"{s.total_grn_value:,.2f}"), (310, "Total Supplier Bills"), (470, f"{s.total_billed:,.2f}")])
    pdf.row([(40, "Total Payments"), (200, f"{s.total_paid:,.2f}"), (310, "Outstanding Payable"), (470, f"{s.total_payable:,.2f}")])
    pdf.row([(40, "Unbilled GRNI"), (200, f"{s.total_unbilled_grni:,.2f}"), (310, "Supplier Advances"), (470, f"{s.total_supplier_advances:,.2f}")])
    pdf.row([(40, "Overdue Payable"), (200, f"{s.overdue_payable:,.2f}"), (310, "Net Position (AP-Adv)"), (470, f"{s.net_supplier_position:,.2f}")], bold=True)

    _append_reconciliation_pdf(pdf, overview.reconciliation)

    def _cont() -> None:
        pdf.banner(f"{title} (Continued)", sub)
        pdf.row([(40, "Supplier"), (172, "GRN Val"), (238, "Billed"), (304, "Paid/DN"), (372, "Payable"), (436, "Unb.GRNI"), (496, "Net Bal")], bold=True)

    pdf.set_continuation_header(_cont)
    pdf.section("Supplier-wise Ledger Balances & Ageing")
    pdf.row([(40, "Supplier"), (172, "GRN Val"), (238, "Billed"), (304, "Paid/DN"), (372, "Payable"), (436, "Unb.GRNI"), (496, "Net Bal")], bold=True)
    if not overview.items:
        pdf.row([(40, "No suppliers matched the selected filter.")])
    for sup in overview.items:
        paid_dn = sup.total_paid + sup.total_debit_notes
        pdf.row([
            (40, f"{sup.supplier_code} {sup.name}"[:22]),
            (172, f"{sup.total_grn_value:,.2f}"),
            (238, f"{sup.total_billed:,.2f}"),
            (304, f"{paid_dn:,.2f}"),
            (372, f"{sup.outstanding_payable:,.2f}"),
            (436, f"{sup.unbilled_grni:,.2f}"),
            (496, f"{sup.net_balance:,.2f} {sup.net_balance_type}"),
        ])
    pdf.set_continuation_header(None)
    return pdf.build()


def build_supplier_statement_excel(stmt: SupplierStatementResponse, shop: ShopSettings) -> bytes:
    """Export an individual Supplier Account Statement to multi-sheet Excel."""
    sup = stmt.supplier
    header_rows: list[list[object]] = [
        [shop.shop_name, "Supplier Account Statement", f"GSTIN: {shop.gstin or 'N/A'}"],
        ["Supplier Code", sup.supplier_code, "Supplier Name", sup.name, "Contact", sup.contact_person or ""],
        ["Phone", sup.phone or "", "Business Name", sup.business_name or "", "GSTIN", sup.gstin or ""],
        ["Credit Limit", sup.credit_limit, "Payment Terms", sup.payment_terms or "", "Period", f"{stmt.from_date.isoformat()} to {stmt.to_date.isoformat()}"],
        [],
        ["Opening Balance", stmt.opening_balance, stmt.opening_balance_type, "Total Debit", stmt.total_debit, "Total Credit", stmt.total_credit],
        ["Closing Balance", stmt.closing_balance, stmt.closing_balance_type, "Open Payable", sup.outstanding_payable, "Unbilled GRNI", sup.unbilled_grni],
    ]
    entry_rows, entry_bold = _statement_entries_sheet_rows(
        stmt.entries,
        from_date_str=stmt.from_date.isoformat(),
        to_date_str=stmt.to_date.isoformat(),
        opening_balance=stmt.opening_balance,
        opening_type=stmt.opening_balance_type,
        total_debit=stmt.total_debit,
        total_credit=stmt.total_credit,
        closing_balance=stmt.closing_balance,
        closing_type=stmt.closing_balance_type,
    )
    open_bill_rows: list[list[object]] = [
        ["Bill No", "Supplier Inv No", "Bill Date", "Due Date", "Pay Status", "Grand Total", "Paid", "Debit Notes", "Outstanding", "Days Overdue", "Bucket"]
    ]
    for b in stmt.open_bills:
        open_bill_rows.append([
            b.bill_number, b.supplier_invoice_number or "", b.bill_date.isoformat(),
            b.due_date.isoformat() if b.due_date else "", b.payment_status, b.grand_total,
            b.amount_paid, b.debit_note_applied, b.outstanding_amount, b.days_overdue, b.ageing_bucket,
        ])
    grni_rows: list[list[object]] = [
        ["GRN No", "PO No", "Receipt Date", "Supplier Inv No", "GRN Total Value", "Unbilled GRNI Value"]
    ]
    for g in stmt.unbilled_grns:
        grni_rows.append([
            g.grn_number, g.po_number, g.receipt_date.isoformat(),
            g.supplier_invoice_no or "", g.total_received_value, g.unbilled_grni_value,
        ])
    return build_xlsx_workbook([
        ("Account Summary", header_rows, {1, 6, 7}),
        ("Statement Ledger", entry_rows, entry_bold),
        ("Open Bills & Ageing", open_bill_rows, {1}),
        ("Unbilled GRNs", grni_rows, {1}),
    ])


def build_supplier_statement_pdf(stmt: SupplierStatementResponse, shop: ShopSettings) -> bytes:
    """Export an individual Supplier Account Statement as multi-page A4 PDF."""
    sup = stmt.supplier
    title = f"{shop.shop_name} - Supplier Statement"
    sub = f"{sup.supplier_code} - {sup.name} | Period: {stmt.from_date.isoformat()} to {stmt.to_date.isoformat()} | GSTIN: {sup.gstin or 'N/A'}"
    pdf = _SimplePdfBuilder(footer_label=f"{shop.shop_name} | {sup.supplier_code} {sup.name} | Statement")
    pdf.banner(title, sub)

    pdf.section("Supplier Account Summary")
    pdf.row([(40, "Phone / Business"), (170, f"{sup.phone or '-'} / {(sup.business_name or '-')[:22]}"), (340, "Credit Limit / Terms"), (470, f"{sup.credit_limit:,.2f} / {(sup.payment_terms or '-')[:12]}")])
    pdf.row([(40, "Opening Balance"), (170, f"Rs. {stmt.opening_balance:,.2f} {stmt.opening_balance_type}"), (340, "Closing Balance"), (470, f"Rs. {stmt.closing_balance:,.2f} {stmt.closing_balance_type}")], bold=True)
    pdf.row([(40, "Open Payable"), (170, f"Rs. {sup.outstanding_payable:,.2f}"), (340, "Unbilled GRNI / Advance"), (470, f"Rs. {sup.unbilled_grni:,.2f} / Rs. {sup.unallocated_advance:,.2f}")])

    _append_ageing_pdf(pdf, "Payable", stmt.ageing)
    _append_statement_pdf_entries(
        pdf,
        title,
        sub,
        stmt.entries,
        from_date_str=stmt.from_date.isoformat(),
        to_date_str=stmt.to_date.isoformat(),
        opening_balance=stmt.opening_balance,
        opening_type=stmt.opening_balance_type,
        total_debit=stmt.total_debit,
        total_credit=stmt.total_credit,
        closing_balance=stmt.closing_balance,
        closing_type=stmt.closing_balance_type,
    )

    if stmt.open_bills:
        pdf.section("Open Supplier Bills & Overdue Status")
        pdf.row([(40, "Bill No"), (135, "Bill Date"), (215, "Due Date"), (295, "Grand Total"), (395, "Outstanding"), (485, "Ageing")], bold=True)
        for b in stmt.open_bills:
            pdf.row([
                (40, b.bill_number),
                (135, b.bill_date.isoformat()),
                (215, b.due_date.isoformat() if b.due_date else "-"),
                (295, f"{b.grand_total:,.2f}"),
                (395, f"{b.outstanding_amount:,.2f}"),
                (485, f"{b.ageing_bucket} ({b.days_overdue}d)"),
            ])
    if stmt.unbilled_grns:
        pdf.section("Unbilled Goods Receipts (Open GRNI)")
        pdf.row([(40, "GRN No"), (135, "PO No"), (235, "Date"), (355, "GRN Value"), (465, "Unbilled GRNI")], bold=True)
        for g in stmt.unbilled_grns:
            pdf.row([
                (40, g.grn_number),
                (135, g.po_number),
                (235, g.receipt_date.isoformat()),
                (355, f"{g.total_received_value:,.2f}"),
                (465, f"{g.unbilled_grni_value:,.2f}"),
            ])
    return pdf.build()


# ---------------------------------------------------------------------------
# Cash Book, UPI Register, Bank Book, BRS, Daily Closing & Payment Summary Exports
# ---------------------------------------------------------------------------


def build_cash_book_excel(cb: CashBookResponse, shop: ShopSettings) -> bytes:
    summary_rows: list[list[object]] = [
        [shop.shop_name, "Daily Cash Book", f"GSTIN: {shop.gstin or 'N/A'}"],
        ["Period", f"{cb.from_date.isoformat()} to {cb.to_date.isoformat()}", "GL 1010 Reconciled", cb.is_reconciled],
        [],
        ["Opening Cash", cb.opening_cash_balance, "Cash Receipts", cb.total_cash_receipts],
        ["Cash Payments", cb.total_cash_payments, "Closing Cash", cb.closing_cash_balance],
        ["GL 1010 Balance", cb.gl_1010_balance, "Variance", cb.gl_variance],
    ]
    entry_rows: list[list[object]] = [
        ["Date", "Category", "Doc No", "Party / Counter", "Description", "Journal", "Receipt (Dr)", "Payment (Cr)", "Running Bal"]
    ]
    entry_rows.append([cb.from_date.isoformat(), "OPENING", "OPENING-BAL", "Cash in Hand (1010)", "Opening cash balance b/f", "", "", "", cb.opening_cash_balance])
    for e in cb.entries:
        entry_rows.append([
            e.entry_date.isoformat(),
            e.category_label,
            e.document_number,
            e.party_or_counter,
            e.description,
            e.journal_entry_number or "",
            e.receipt_amount,
            e.payment_amount,
            e.running_balance,
        ])
    closing_idx = len(entry_rows) + 1
    entry_rows.append([cb.to_date.isoformat(), "CLOSING", "CLOSING-BAL", "Cash in Hand (1010)", "Closing cash balance", "", cb.total_cash_receipts, cb.total_cash_payments, cb.closing_cash_balance])
    return build_xlsx_workbook([
        ("Summary", summary_rows, {1, 4, 5}),
        ("Cash Book", entry_rows, {1, 2, closing_idx}),
    ])


def build_cash_book_pdf(cb: CashBookResponse, shop: ShopSettings) -> bytes:
    title = f"{shop.shop_name} - Daily Cash Book"
    sub = f"Period: {cb.from_date.isoformat()} to {cb.to_date.isoformat()} | GL 1010 Balance: Rs. {cb.gl_1010_balance:,.2f}"
    pdf = _SimplePdfBuilder(footer_label=f"{shop.shop_name} | Cash Book")
    pdf.banner(title, sub)
    pdf.section("Cash Summary (Account 1010)")
    pdf.row([(40, "Opening Cash"), (170, f"Rs. {cb.opening_cash_balance:,.2f}"), (310, "Total Cash Receipts"), (465, f"Rs. {cb.total_cash_receipts:,.2f}")])
    pdf.row([(40, "Total Cash Payments"), (170, f"Rs. {cb.total_cash_payments:,.2f}"), (310, "Closing Cash"), (465, f"Rs. {cb.closing_cash_balance:,.2f}")], bold=True)

    def _cont() -> None:
        pdf.banner(f"{title} (Continued)", sub)
        pdf.row([(40, "Date"), (98, "Doc No"), (176, "Category / Party"), (332, "Receipt"), (402, "Payment"), (472, "Balance")], bold=True)

    pdf.set_continuation_header(_cont)
    pdf.section("Cash Ledger Movements")
    pdf.row([(40, "Date"), (98, "Doc No"), (176, "Category / Party"), (332, "Receipt"), (402, "Payment"), (472, "Balance")], bold=True)
    pdf.row([(40, cb.from_date.isoformat()), (98, "OPENING"), (176, "Opening Cash Balance"), (332, "-"), (402, "-"), (472, f"{cb.opening_cash_balance:,.2f}")], bold=True)
    for e in cb.entries:
        pdf.row([
            (40, e.entry_date.isoformat()),
            (98, e.document_number[:14]),
            (176, f"{e.category_label[:14]} - {e.party_or_counter[:14]}"),
            (332, f"{e.receipt_amount:,.2f}"),
            (402, f"{e.payment_amount:,.2f}"),
            (472, f"{e.running_balance:,.2f}"),
        ])
    pdf.row([(40, cb.to_date.isoformat()), (98, "CLOSING"), (176, "Closing Cash Balance"), (332, f"{cb.total_cash_receipts:,.2f}"), (402, f"{cb.total_cash_payments:,.2f}"), (472, f"{cb.closing_cash_balance:,.2f}")], bold=True)
    pdf.set_continuation_header(None)
    return pdf.build()


def build_upi_register_excel(upi: UpiRegisterResponse, shop: ShopSettings) -> bytes:
    s = upi.summary
    summary_rows: list[list[object]] = [
        [shop.shop_name, "UPI Collection & Settlement Register", f"Period: {upi.from_date.isoformat()} to {upi.to_date.isoformat()}"],
        [],
        ["Confirmed Collections", s.confirmed_collections, "Pending Verification", s.pending_verification_collections],
        ["UPI Outflows & Refunds", s.total_outflows, "Net UPI Flow", s.net_upi_flow],
        ["Bank Matched", s.matched_to_bank_amount, "Unmatched", s.unmatched_amount],
    ]
    rows: list[list[object]] = [
        ["Date", "Dir", "Source", "Doc No", "Party", "UTR / Ref", "Bank Account", "Amount", "Settlement", "Recon Status", "Matched Amt", "Stmt Refs"]
    ]
    for r in upi.items:
        rows.append([
            r.transaction_date.isoformat(), r.direction, r.source_type, r.document_number, r.party_name,
            r.upi_reference or "", r.bank_account_name or "", r.amount, r.settlement_status,
            r.reconciliation_status, r.matched_bank_amount, ", ".join(r.matched_statement_refs),
        ])
    return build_xlsx_workbook([("UPI Summary", summary_rows, {1}), ("UPI Register", rows, {1})])


def build_upi_register_pdf(upi: UpiRegisterResponse, shop: ShopSettings) -> bytes:
    s = upi.summary
    title = f"{shop.shop_name} - UPI Collection Register"
    sub = f"Period: {upi.from_date.isoformat()} to {upi.to_date.isoformat()} | Matched: Rs. {s.matched_to_bank_amount:,.2f} | Unmatched: Rs. {s.unmatched_amount:,.2f}"
    pdf = _SimplePdfBuilder(footer_label=f"{shop.shop_name} | UPI Register")
    pdf.banner(title, sub)
    pdf.section("UPI Summary")
    pdf.row([(40, "Confirmed Inflows"), (170, f"Rs. {s.confirmed_collections:,.2f}"), (310, "Pending Verification"), (465, f"Rs. {s.pending_verification_collections:,.2f}")])
    pdf.row([(40, "UPI Outflows & Refunds"), (170, f"Rs. {s.total_outflows:,.2f}"), (310, "Net UPI Flow"), (465, f"Rs. {s.net_upi_flow:,.2f}")], bold=True)

    def _cont() -> None:
        pdf.banner(f"{title} (Continued)", sub)
        pdf.row([(40, "Date"), (98, "Doc No"), (168, "Dir / Party"), (292, "UTR / Ref"), (392, "Amount"), (468, "Status / Recon")], bold=True)

    pdf.set_continuation_header(_cont)
    pdf.section("UPI Transactions")
    pdf.row([(40, "Date"), (98, "Doc No"), (168, "Dir / Party"), (292, "UTR / Ref"), (392, "Amount"), (468, "Status / Recon")], bold=True)
    for r in upi.items:
        pdf.row([
            (40, r.transaction_date.isoformat()),
            (98, r.document_number[:13]),
            (168, f"{r.direction[:3]} {r.party_name[:18]}"),
            (292, (r.upi_reference or "-")[:18]),
            (392, f"{r.amount:,.2f}"),
            (468, f"{r.reconciliation_status[:14]}"),
        ])
    pdf.set_continuation_header(None)
    return pdf.build()


def build_bank_book_excel(bb: BankBookResponse, shop: ShopSettings) -> bytes:
    acct_title = bb.bank_account.account_name if bb.bank_account else "All Bank Accounts (Consolidated)"
    summary_rows: list[list[object]] = [
        [shop.shop_name, f"Bank Book - {acct_title}", f"Period: {bb.from_date.isoformat()} to {bb.to_date.isoformat()}"],
        ["Opening Balance", bb.opening_balance, "Total Deposits", bb.total_deposits],
        ["Total Withdrawals", bb.total_withdrawals, "Closing Balance", bb.closing_balance],
        ["GL Bank Balance", bb.gl_bank_balance, "Variance", bb.gl_variance],
    ]
    rows: list[list[object]] = [
        ["Date", "Bank Account", "Type", "Ref / Doc", "Counter / Desc", "Journal", "Deposit (Dr)", "Withdrawal (Cr)", "Running Bal", "Recon Status"]
    ]
    for e in bb.entries:
        rows.append([
            e.entry_date.isoformat(), e.bank_account_name, e.transaction_type, e.document_or_ref,
            e.description, e.journal_entry_number or "", e.deposit_amount, e.withdrawal_amount,
            e.running_balance, e.reconciliation_status,
        ])
    return build_xlsx_workbook([("Summary", summary_rows, {1}), ("Bank Book", rows, {1})])


def build_bank_book_pdf(bb: BankBookResponse, shop: ShopSettings) -> bytes:
    acct_title = bb.bank_account.account_name if bb.bank_account else "Consolidated Bank Book"
    title = f"{shop.shop_name} - {acct_title}"
    sub = f"Period: {bb.from_date.isoformat()} to {bb.to_date.isoformat()} | Closing: Rs. {bb.closing_balance:,.2f}"
    pdf = _SimplePdfBuilder(footer_label=f"{shop.shop_name} | Bank Book")
    pdf.banner(title, sub)
    pdf.section("Bank Book Summary")
    pdf.row([(40, "Opening Balance"), (170, f"Rs. {bb.opening_balance:,.2f}"), (310, "Deposits (Inflows)"), (465, f"Rs. {bb.total_deposits:,.2f}")])
    pdf.row([(40, "Withdrawals (Outflows)"), (170, f"Rs. {bb.total_withdrawals:,.2f}"), (310, "Closing Balance"), (465, f"Rs. {bb.closing_balance:,.2f}")], bold=True)

    def _cont() -> None:
        pdf.banner(f"{title} (Continued)", sub)
        pdf.row([(40, "Date"), (98, "Account / Type"), (218, "Description"), (332, "Deposit"), (402, "Withdrawal"), (478, "Balance")], bold=True)

    pdf.set_continuation_header(_cont)
    pdf.section("Bank Book Ledger")
    pdf.row([(40, "Date"), (98, "Account / Type"), (218, "Description"), (332, "Deposit"), (402, "Withdrawal"), (478, "Balance")], bold=True)
    for e in bb.entries:
        pdf.row([
            (40, e.entry_date.isoformat()),
            (98, f"{e.bank_account_name[:12]} {e.transaction_type[:6]}"),
            (218, e.description[:22]),
            (332, f"{e.deposit_amount:,.2f}"),
            (402, f"{e.withdrawal_amount:,.2f}"),
            (478, f"{e.running_balance:,.2f}"),
        ])
    pdf.set_continuation_header(None)
    return pdf.build()


def build_brs_excel(brs: BankReconciliationStatementResponse, shop: ShopSettings) -> bytes:
    summary_rows: list[list[object]] = [
        [shop.shop_name, "Bank Reconciliation Statement (BRS)", f"{brs.bank_account.account_name} ({brs.bank_account.masked_account_number or ''})"],
        ["As of Date", brs.as_of_date.isoformat(), "Bank", brs.bank_account.bank_name],
        [],
        ["ERP Book Closing Balance", brs.book_closing_balance],
        ["Less: Unreconciled Book Deposits (Not in Bank)", brs.unreconciled_book_deposits],
        ["Add: Unreconciled Book Withdrawals (Not Cleared)", brs.unreconciled_book_withdrawals],
        ["Add: Unmatched Bank Statement Credits", brs.unmatched_statement_credits],
        ["Less: Unmatched Bank Statement Debits / Fees", brs.unmatched_statement_debits],
        ["Derived Reconciled Bank Balance", brs.derived_reconciled_balance],
        ["Statement Closing Balance", brs.statement_closing_balance or "N/A"],
        ["Difference Against Statement", brs.difference_against_statement or Decimal("0.00")],
    ]
    line_rows: list[list[object]] = [
        ["Batch", "Line", "Date", "Description", "UTR / Ref", "Debit", "Credit", "Status", "Matched Amt", "Remaining", "Matched To"]
    ]
    for ln in brs.lines:
        matched_to = "; ".join(f"{m.document_number} ({m.matched_amount})" for m in ln.matches)
        line_rows.append([
            ln.import_batch_number, ln.line_number, ln.transaction_date.isoformat(), ln.description,
            ln.upi_utr or ln.reference_number or "", ln.debit_amount, ln.credit_amount,
            ln.match_status, ln.matched_amount, ln.remaining_amount, matched_to,
        ])
    return build_xlsx_workbook([("BRS Summary", summary_rows, {1, 9, 11}), ("Statement Lines", line_rows, {1})])


def build_brs_pdf(brs: BankReconciliationStatementResponse, shop: ShopSettings) -> bytes:
    title = f"{shop.shop_name} - Bank Reconciliation Statement"
    sub = f"{brs.bank_account.account_name} ({brs.bank_account.masked_account_number or 'Masked'}) | As of {brs.as_of_date.isoformat()}"
    pdf = _SimplePdfBuilder(footer_label=f"{shop.shop_name} | BRS")
    pdf.banner(title, sub)
    pdf.section("Reconciliation Summary")
    pdf.row([(40, "Particulars"), (430, "Amount (Rs.)")], bold=True)
    pdf.row([(40, "Closing Balance as per ERP Bank Book"), (430, f"{brs.book_closing_balance:,.2f}")])
    pdf.row([(40, "Less: Book Deposits / Receipts awaiting Bank clearance"), (430, f"-{brs.unreconciled_book_deposits:,.2f}")])
    pdf.row([(40, "Add: Book Withdrawals / Cheques awaiting Bank debit"), (430, f"+{brs.unreconciled_book_withdrawals:,.2f}")])
    pdf.row([(40, "Add: Unmatched Bank Statement Credits"), (430, f"+{brs.unmatched_statement_credits:,.2f}")])
    pdf.row([(40, "Less: Unmatched Bank Statement Debits / Charges"), (430, f"-{brs.unmatched_statement_debits:,.2f}")])
    pdf.row([(40, "Derived Reconciled Bank Balance"), (430, f"{brs.derived_reconciled_balance:,.2f}")], bold=True)
    if brs.statement_closing_balance is not None:
        pdf.row([(40, "Imported Bank Statement Closing Balance"), (430, f"{brs.statement_closing_balance:,.2f}")])
        pdf.row([(40, "Unexplained Statement Difference"), (430, f"{(brs.difference_against_statement or Decimal('0.00')):,.2f}")], bold=True)

    def _cont() -> None:
        pdf.banner(f"{title} (Continued)", sub)
        pdf.row([(40, "Date"), (98, "Batch#L"), (156, "Description"), (312, "Debit"), (380, "Credit"), (455, "Match Status")], bold=True)

    pdf.set_continuation_header(_cont)
    pdf.section("Statement Lines & Match Status")
    pdf.row([(40, "Date"), (98, "Batch#L"), (156, "Description"), (312, "Debit"), (380, "Credit"), (455, "Match Status")], bold=True)
    for ln in brs.lines:
        pdf.row([
            (40, ln.transaction_date.isoformat()),
            (98, f"{ln.import_batch_number}#{ln.line_number}"),
            (156, ln.description[:28]),
            (312, f"{ln.debit_amount:,.2f}"),
            (380, f"{ln.credit_amount:,.2f}"),
            (455, f"{ln.match_status} ({ln.matched_amount:,.2f})"),
        ])
    pdf.set_continuation_header(None)
    return pdf.build()


def build_daily_closing_excel(prev: DailyClosingPreviewResponse, shop: ShopSettings) -> bytes:
    cl = prev.existing_closing
    rows: list[list[object]] = [
        [shop.shop_name, "Daily Cash, UPI & Bank Closing Report", f"Date: {prev.closing_date.isoformat()}"],
        ["Status", cl.status if cl else "OPEN (PREVIEW)", "Closed By", cl.closed_by_name if cl else "Pending"],
        [],
        ["Cash Book Summary", "Amount", "UPI & Bank Summary", "Amount"],
        ["Opening Cash Balance", prev.opening_cash_balance, "UPI Collected", prev.upi_collected_total],
        ["Cash Receipts", prev.cash_receipts_total, "UPI Confirmed Settled", prev.upi_settled_total],
        ["Cash Payments", prev.cash_payments_total, "UPI Pending Verification", prev.upi_pending_total],
        ["Expected Closing Cash", prev.expected_closing_cash, "Bank Deposits", prev.bank_deposits_total],
        ["Actual Cash Counted", cl.actual_cash_counted if cl else "Not Submitted", "Bank Withdrawals", prev.bank_withdrawals_total],
        ["Cash Difference (Excess/Short)", cl.cash_difference if cl else Decimal("0.00"), "Adjustment Journal", cl.adjustment_journal_number if cl else ""],
    ]
    return build_xlsx_workbook([("Daily Closing", rows, {1, 4, 8, 10})])


def build_daily_closing_pdf(prev: DailyClosingPreviewResponse, shop: ShopSettings) -> bytes:
    cl = prev.existing_closing
    pdf = _SimplePdfBuilder(footer_label=f"{shop.shop_name} | Daily Closing {prev.closing_date.isoformat()}")
    pdf.banner(f"{shop.shop_name} - Daily Closing Report", f"Closing Date: {prev.closing_date.isoformat()} | Status: {cl.status if cl else 'PREVIEW (OPEN)'}")
    pdf.section("1. Cash Drawer Summary (Account 1010)")
    pdf.row([(40, "Opening Cash Balance"), (420, f"Rs. {prev.opening_cash_balance:,.2f}")])
    pdf.row([(40, "Add: Daily Cash Receipts"), (420, f"Rs. {prev.cash_receipts_total:,.2f}")])
    pdf.row([(40, "Less: Daily Cash Payments"), (420, f"-Rs. {prev.cash_payments_total:,.2f}")])
    pdf.row([(40, "Expected Closing Cash"), (420, f"Rs. {prev.expected_closing_cash:,.2f}")], bold=True)
    if cl is not None:
        pdf.row([(40, "Actual Physical Cash Counted"), (420, f"Rs. {cl.actual_cash_counted:,.2f}")], bold=True)
        pdf.row([(40, "Cash Variance (Counted - Expected)"), (420, f"Rs. {cl.cash_difference:,.2f}")], bold=True)
        if cl.notes:
            pdf.row([(40, f"Closing Notes: {cl.notes[:80]}")])
    pdf.section("2. Daily UPI & Bank Activity")
    pdf.row([(40, "UPI Collected"), (200, f"Rs. {prev.upi_collected_total:,.2f}"), (310, "UPI Pending"), (465, f"Rs. {prev.upi_pending_total:,.2f}")])
    pdf.row([(40, "UPI Confirmed"), (200, f"Rs. {prev.upi_settled_total:,.2f}"), (310, "UPI Refunds"), (465, f"Rs. {prev.upi_refunds_total:,.2f}")])
    pdf.row([(40, "Bank Deposits"), (200, f"Rs. {prev.bank_deposits_total:,.2f}"), (310, "Bank Withdrawals"), (465, f"Rs. {prev.bank_withdrawals_total:,.2f}")], bold=True)
    return pdf.build()


def build_payment_summary_excel(ps: PaymentSummaryResponse, shop: ShopSettings) -> bytes:
    mode_rows: list[list[object]] = [["Payment Mode", "Customer Receipts", "Supplier Payments", "Operating Expenses", "Refunds", "Net Flow", "Tx Count"]]
    for m in ps.by_mode:
        mode_rows.append([m.payment_mode, m.receipts, m.supplier_payments, m.expenses, m.refunds, m.net_flow, m.tx_count])
    cat_rows: list[list[object]] = [["Category", "Cash", "UPI", "Bank", "Cheque/Other", "Total", "Tx Count"]]
    for c in ps.by_category:
        cat_rows.append([c.category, c.cash_amount, c.upi_amount, c.bank_amount, c.cheque_other_amount, c.total_amount, c.tx_count])
    daily_rows: list[list[object]] = [["Date", "Cash In", "Cash Out", "UPI In", "UPI Out", "Bank In", "Bank Out", "Receipts", "Supplier Pay", "Expenses", "Refunds", "Bank Transfers", "Net Flow"]]
    for d in ps.daily_series:
        daily_rows.append([
            d.summary_date.isoformat(), d.cash_in, d.cash_out, d.upi_in, d.upi_out,
            d.bank_in, d.bank_out, d.customer_receipts, d.supplier_payments,
            d.expenses, d.refunds, d.bank_transfers, d.net_cash_upi_bank,
        ])
    monthly_rows: list[list[object]] = [["Month", "Cash Net", "UPI Net", "Bank Net", "Receipts", "Supplier Pay", "Expenses", "Refunds", "Bank Transfers"]]
    for m in ps.monthly_series:
        monthly_rows.append([
            m.label, m.cash_net, m.upi_net, m.bank_net, m.customer_receipts,
            m.supplier_payments, m.expenses, m.refunds, m.bank_transfers,
        ])
    return build_xlsx_workbook([
        ("By Mode", mode_rows, {1}),
        ("By Category", cat_rows, {1}),
        ("Daily Summary", daily_rows, {1}),
        ("Monthly Summary", monthly_rows, {1}),
    ])


def build_payment_summary_pdf(ps: PaymentSummaryResponse, shop: ShopSettings) -> bytes:
    title = f"{shop.shop_name} - Payment Mode Summary"
    sub = f"Period: {ps.from_date.isoformat()} to {ps.to_date.isoformat()}"
    pdf = _SimplePdfBuilder(footer_label=f"{shop.shop_name} | Payment Summary")
    pdf.banner(title, sub)
    pdf.section("1. Summary by Payment Mode")
    pdf.row([(40, "Mode"), (125, "Receipts"), (215, "Sup. Pay"), (305, "Expenses"), (395, "Refunds"), (480, "Net Flow")], bold=True)
    for m in ps.by_mode:
        pdf.row([
            (40, m.payment_mode),
            (125, f"{m.receipts:,.2f}"),
            (215, f"{m.supplier_payments:,.2f}"),
            (305, f"{m.expenses:,.2f}"),
            (395, f"{m.refunds:,.2f}"),
            (480, f"{m.net_flow:,.2f}"),
        ])
    pdf.section("2. Monthly Trends")
    pdf.row([(40, "Month"), (125, "Cash Net"), (215, "UPI Net"), (305, "Bank Net"), (395, "Receipts"), (480, "Transfers")], bold=True)
    for m in ps.monthly_series:
        pdf.row([
            (40, m.label),
            (125, f"{m.cash_net:,.2f}"),
            (215, f"{m.upi_net:,.2f}"),
            (305, f"{m.bank_net:,.2f}"),
            (395, f"{m.customer_receipts:,.2f}"),
            (480, f"{m.bank_transfers:,.2f}"),
        ])
    return pdf.build()


def build_balance_sheet_excel(bs: BalanceSheetResponse, shop: ShopSettings) -> bytes:
    """Export structured Balance Sheet (Summary, Account Detail, and Reconciliations) to XLSX."""
    summary_rows: list[list[object]] = [
        [shop.shop_name, "Balance Sheet Report"],
        ["As of Date", bs.as_of_date.isoformat(), "Financial Year", bs.fiscal_year_label],
        ["Section / Group", "Account Code", "Particulars", "Amount (INR)", "Note"],
    ]
    bold_summary = {1, 3}

    for section in (bs.assets, bs.liabilities, bs.equity):
        summary_rows.append([section.title.upper(), "", "", "", ""])
        bold_summary.add(len(summary_rows))
        for grp in section.groups:
            summary_rows.append([f"  {grp.label}", "", "Group Subtotal", grp.total, ""])
            bold_summary.add(len(summary_rows))
            for acc in grp.accounts:
                summary_rows.append([f"    {grp.label}", acc.account_code, acc.account_name, acc.balance, acc.note or ""])
        summary_rows.append([f"TOTAL {section.title.upper()}", "", "", section.total, ""])
        bold_summary.add(len(summary_rows))
        summary_rows.append([])

    summary_rows.append(["GRAND TOTAL CHECK", "", "Total Assets", bs.total_assets, ""])
    bold_summary.add(len(summary_rows))
    summary_rows.append(["GRAND TOTAL CHECK", "", "Total Liabilities + Owner's Equity", bs.total_liabilities_and_equity, ""])
    bold_summary.add(len(summary_rows))
    summary_rows.append(["EQUATION DIFFERENCE", "", "Assets - (Liabilities + Equity)", bs.balance_difference, "Balanced" if bs.is_balanced else "Imbalance Detected"])
    bold_summary.add(len(summary_rows))

    recon_rows: list[list[object]] = [
        [shop.shop_name, "Balance Sheet & Subledger Reconciliation"],
        ["As of Date", bs.as_of_date.isoformat(), "Trial Balance DR", bs.trial_balance_debit, "Trial Balance CR", bs.trial_balance_credit],
        [],
        ["Reconciliation Check", "GL Balance (INR)", "Subledger Balance (INR)", "Variance (INR)", "Status", "Notes"],
    ]
    for r in bs.reconciliations:
        recon_rows.append([
            r.label,
            r.gl_balance,
            r.subledger_balance if r.subledger_balance is not None else "N/A",
            r.variance,
            r.status,
            r.note,
        ])
    if bs.discrepancies:
        recon_rows.extend([[], ["Discrepancy Warnings"]])
        for warn in bs.discrepancies:
            recon_rows.append([warn])

    return build_xlsx_workbook([
        ("Balance Sheet", summary_rows, bold_summary),
        ("Reconciliations", recon_rows, {1, 4}),
    ])


def build_balance_sheet_pdf(bs: BalanceSheetResponse, shop: ShopSettings) -> bytes:
    """Render clean multi-page A4 PDF Balance Sheet statement."""
    pdf = _SimplePdfBuilder(footer_label=f"{shop.shop_name} | Balance Sheet as of {bs.as_of_date.isoformat()}")
    pdf.banner(
        f"{shop.shop_name} - Balance Sheet",
        f"As of: {bs.as_of_date.isoformat()} | {bs.fiscal_year_label} | {'Balanced' if bs.is_balanced else 'Variance Detected'}",
    )

    for section in (bs.assets, bs.liabilities, bs.equity):
        pdf.section(section.title)
        pdf.row([(40, "Group / Account"), (160, "Code"), (455, "Amount (Rs.)")], bold=True)
        for grp in section.groups:
            pdf.row([(40, grp.label), (160, ""), (455, f"{grp.total:,.2f}")], bold=True)
            for acc in grp.accounts:
                pdf.row([(52, acc.account_name[:42]), (160, acc.account_code), (455, f"{acc.balance:,.2f}")])
        pdf.row([(40, f"Total {section.title}"), (160, ""), (455, f"{section.total:,.2f}")], bold=True)

    pdf.section("Balance Sheet Equation & Reconciliation")
    pdf.row([(40, "Total Assets"), (455, f"{bs.total_assets:,.2f}")], bold=True)
    pdf.row([(40, "Total Liabilities + Owner's Equity"), (455, f"{bs.total_liabilities_and_equity:,.2f}")], bold=True)
    pdf.row([(40, "Balance Difference"), (455, f"{bs.balance_difference:,.2f}")], bold=True)
    pdf.row([(40, "Trial Balance (Debit vs Credit)"), (250, f"DR {bs.trial_balance_debit:,.2f}"), (455, f"CR {bs.trial_balance_credit:,.2f}")])

    for r in bs.reconciliations:
        sub_txt = f"{r.subledger_balance:,.2f}" if r.subledger_balance is not None else "N/A"
        pdf.row([
            (40, r.label[:38]),
            (270, f"GL {r.gl_balance:,.2f}"),
            (375, f"Sub {sub_txt}"),
            (485, r.status),
        ])

    if bs.discrepancies:
        pdf.section("Accounting Discrepancy Warnings")
        for warn in bs.discrepancies:
            pdf.row([(40, warn[:95])])

    return pdf.build()


def build_gst_excel(overview: GstComplianceOverviewResponse, shop: ShopSettings) -> bytes:
    """Export GST Summary, GSTR-1, GSTR-2B Reconciliation, GSTR-3B, and Ledger Variance to XLSX."""
    m = overview.meta
    g1 = overview.gstr1
    g2b = overview.gstr2b
    g3b = overview.gstr3b
    rec = overview.reconciliation

    summary_rows: list[list[object]] = [
        [shop.shop_name, "GST Compliance & Return Preparation Summary", "GSTIN", shop.gstin or "Not Configured"],
        ["Tax Period", m.tax_period, "Date Range", f"{m.from_date.isoformat()} to {m.to_date.isoformat()}", "Financial Year", m.fiscal_year_label],
        ["Notice", m.preparation_notice],
        [],
        ["GSTR-3B Net Liability Preparation", "Output Tax", "Eligible ITC (Books)", "ITC Reversed", "Net Eligible ITC", "Ineligible ITC", "Validated 2B ITC", "Net GST Payable", "Excess ITC Credit"],
    ]
    for r in g3b.tax_head_table:
        summary_rows.append([
            r.tax_head,
            r.output_tax_liability,
            r.eligible_itc_books,
            r.itc_reversed,
            r.net_eligible_itc,
            r.ineligible_itc_books,
            r.validated_2b_eligible_itc,
            r.net_gst_payable,
            r.excess_itc_credit,
        ])
    summary_rows.extend([[], ["GL Account Reconciliation", "Account Name", "Register Net", "GL Net", "Variance", "Status", "Notes"]])
    for g in g3b.gl_reconciliation:
        summary_rows.append([g.account_code, g.account_name, g.register_net_amount, g.gl_net_amount, g.variance, g.status, g.note])

    gstr1_rows: list[list[object]] = [
        ["GSTR-1 Outward Supplies & Notes", f"{m.from_date.isoformat()} to {m.to_date.isoformat()}"],
        ["Table", "Count", "Taxable Value", "CGST", "SGST", "IGST", "Total Tax", "Total Value"],
        ["B2B Supplies", g1.b2b_summary.document_count, g1.b2b_summary.taxable_value, g1.b2b_summary.cgst, g1.b2b_summary.sgst, g1.b2b_summary.igst, g1.b2b_summary.total_tax, g1.b2b_summary.invoice_value],
        ["B2C Supplies", g1.b2c_summary.document_count, g1.b2c_summary.taxable_value, g1.b2c_summary.cgst, g1.b2c_summary.sgst, g1.b2c_summary.igst, g1.b2c_summary.total_tax, g1.b2c_summary.invoice_value],
        ["Sales Credit Notes", g1.credit_notes_summary.document_count, g1.credit_notes_summary.taxable_value, g1.credit_notes_summary.cgst, g1.credit_notes_summary.sgst, g1.credit_notes_summary.igst, g1.credit_notes_summary.total_tax, g1.credit_notes_summary.invoice_value],
        ["Purchase Debit Notes (Ref)", g1.debit_notes_summary.document_count, g1.debit_notes_summary.taxable_value, g1.debit_notes_summary.cgst, g1.debit_notes_summary.sgst, g1.debit_notes_summary.igst, g1.debit_notes_summary.total_tax, g1.debit_notes_summary.invoice_value],
        ["Net Outward Liability", g1.net_outward_summary.document_count, g1.net_outward_summary.taxable_value, g1.net_outward_summary.cgst, g1.net_outward_summary.sgst, g1.net_outward_summary.igst, g1.net_outward_summary.total_tax, g1.net_outward_summary.invoice_value],
        [],
        ["Document Type", "Doc No.", "Date", "Party Name", "GSTIN", "POS", "Supply Type", "Taxable", "CGST", "SGST", "IGST", "Total Tax", "Total Value"],
    ]
    for doc_row in (*g1.b2b_rows, *g1.b2c_rows, *g1.credit_note_rows, *g1.debit_note_rows):
        gstr1_rows.append([
            doc_row.document_type,
            doc_row.document_number,
            doc_row.document_date.isoformat(),
            doc_row.party_name,
            doc_row.party_gstin or "",
            doc_row.place_of_supply or "",
            doc_row.supply_type,
            doc_row.taxable_value,
            doc_row.cgst,
            doc_row.sgst,
            doc_row.igst,
            doc_row.total_tax,
            doc_row.document_value,
        ])

    gstr2b_rows: list[list[object]] = [
        ["GSTR-2B Reconciliation", f"Matched: {g2b.matched_count}", f"Mismatched: {g2b.mismatched_count}", f"Missing in ERP: {g2b.missing_in_erp_count}", f"Missing in 2B: {g2b.missing_in_2b_count}"],
        ["Source", "Supplier GSTIN", "Supplier Name", "Invoice No.", "Date", "Taxable", "Total Tax", "Match Status", "ITC Status", "ERP Bill", "Reasons / Notes"],
    ]
    for e in g2b.entries:
        gstr2b_rows.append([
            "GSTR-2B",
            e.supplier_gstin,
            e.supplier_name,
            e.invoice_number,
            e.invoice_date.isoformat(),
            e.taxable_value,
            e.total_tax,
            e.match_status,
            e.itc_claim_status,
            e.matched_bill_number or "-",
            "; ".join(e.mismatch_reasons),
        ])
    for mb in g2b.missing_in_2b_bills:
        gstr2b_rows.append([
            "ERP MISSING IN 2B",
            mb.supplier_gstin or "-",
            mb.supplier_name,
            mb.supplier_invoice_number or mb.bill_number,
            mb.bill_date.isoformat(),
            mb.taxable_value,
            mb.total_tax,
            "MISSING_IN_2B",
            "INELIGIBLE" if not mb.is_itc_eligible else "PENDING",
            mb.bill_number,
            "Not present in imported GSTR-2B file",
        ])

    recon_rows: list[list[object]] = [
        ["GST Control & Register Reconciliation", m.tax_period],
        ["Metric", "Amount (INR)"],
        ["Sales Register Net Output Tax", rec.sales_register_tax],
        ["Output GL (2310/2320/2330)", rec.output_gl_tax],
        ["Output GL Variance", rec.sales_vs_gl_variance],
        ["Books Eligible Input ITC", rec.purchase_eligible_itc_tax],
        ["Purchase Return ITC Reversals", rec.purchase_itc_reversals],
        ["GSTR-3B Net Eligible ITC", rec.gstr3b_net_itc],
        ["Input GL (1310/1320/1330)", rec.input_gl_net_itc],
        ["Input GL Variance", rec.purchase_vs_gl_variance],
        ["GSTR-2B Validated Eligible ITC", rec.gstr2b_validated_eligible_tax],
        ["Books vs Validated 2B Variance", rec.purchase_vs_validated_2b_variance],
    ]

    return build_xlsx_workbook([
        ("GST Summary & 3B", summary_rows, {1, 5, 11}),
        ("GSTR-1 Outward", gstr1_rows, {1, 2, 7, 9}),
        ("GSTR-2B Recon", gstr2b_rows, {1, 2}),
        ("Reconciliation", recon_rows, {1, 2}),
    ])


def build_gst_pdf(overview: GstComplianceOverviewResponse, shop: ShopSettings) -> bytes:
    """Render clean multi-page A4 PDF GST preparation & reconciliation report (non-filing preparation draft)."""
    m = overview.meta
    g1 = overview.gstr1
    g2b = overview.gstr2b
    g3b = overview.gstr3b
    rec = overview.reconciliation

    pdf = _SimplePdfBuilder(footer_label=f"{shop.shop_name} | GST Preparation Draft ({m.tax_period})")
    pdf.banner(
        f"{shop.shop_name} - GST Compliance & Return Preparation",
        f"GSTIN: {shop.gstin or 'N/A'} | Period: {m.tax_period} ({m.from_date.isoformat()} to {m.to_date.isoformat()}) | CA Review Draft",
    )

    pdf.section("1. GSTR-1 Outward Supplies Summary")
    pdf.row([(40, "Category"), (170, "Docs"), (235, "Taxable"), (320, "CGST"), (395, "SGST"), (470, "IGST")], bold=True)
    for lbl, blk in (
        ("B2B Invoices", g1.b2b_summary),
        ("B2C Invoices", g1.b2c_summary),
        ("Sales Credit Notes", g1.credit_notes_summary),
        ("Net Outward", g1.net_outward_summary),
    ):
        pdf.row([
            (40, lbl),
            (170, str(blk.document_count)),
            (235, f"{blk.taxable_value:,.2f}"),
            (320, f"{blk.cgst:,.2f}"),
            (395, f"{blk.sgst:,.2f}"),
            (470, f"{blk.igst:,.2f}"),
        ], bold=(lbl == "Net Outward"))

    pdf.section("2. GSTR-3B Liability & ITC Preparation")
    pdf.row([(40, "Tax Head"), (130, "Output Tax"), (225, "Net Books ITC"), (325, "Validated 2B"), (425, "Net Payable"), (500, "Excess ITC")], bold=True)
    for row in g3b.tax_head_table:
        pdf.row([
            (40, row.tax_head),
            (130, f"{row.output_tax_liability:,.2f}"),
            (225, f"{row.net_eligible_itc:,.2f}"),
            (325, f"{row.validated_2b_eligible_itc:,.2f}"),
            (425, f"{row.net_gst_payable:,.2f}"),
            (500, f"{row.excess_itc_credit:,.2f}"),
        ], bold=(row.tax_head == "TOTAL"))

    pdf.section("3. GSTR-2B & Accounting Ledger Reconciliation")
    pdf.row([(40, f"Matched: {g2b.matched_count} | Mismatched: {g2b.mismatched_count} | Missing ERP: {g2b.missing_in_erp_count} | Missing 2B: {g2b.missing_in_2b_count}")])
    pdf.row([(40, "GL Account"), (230, "Register Net"), (330, "GL Net"), (430, "Variance"), (500, "Status")], bold=True)
    for gr in g3b.gl_reconciliation:
        pdf.row([
            (40, f"{gr.account_code} {gr.account_name[:24]}"),
            (230, f"{gr.register_net_amount:,.2f}"),
            (330, f"{gr.gl_net_amount:,.2f}"),
            (430, f"{gr.variance:,.2f}"),
            (500, gr.status),
        ])

    if rec.warnings:
        pdf.section("4. Compliance & Reconciliation Warnings")
        for w in rec.warnings:
            pdf.row([(40, w[:95])])

    return pdf.build()
