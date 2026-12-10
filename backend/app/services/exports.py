"""Standards-compliant XLSX (OOXML) and PDF 1.4 export builders for Business Insights."""

from decimal import Decimal
import io
from xml.sax.saxutils import escape
import zipfile

from app.models.billing import ShopSettings
from app.schemas.insights import BusinessInsightsOverviewResponse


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

    def __init__(self) -> None:
        self.pages: list[list[str]] = []
        self.commands: list[str] = []
        self.y = 800
        self.new_page()

    def new_page(self) -> None:
        if self.commands:
            self.pages.append(self.commands)
        self.commands = []
        self.y = 805

    def ensure_space(self, needed: int = 24) -> None:
        if self.y - needed < 48:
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
        objects: list[bytes] = []

        # 1: Catalog, 2: Pages, 3: F1 Helvetica, 4: F2 Helvetica-Bold
        objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
        page_obj_nums = [5 + i * 2 for i in range(len(pages_all))]
        kids_str = " ".join(f"{n} 0 R" for n in page_obj_nums)
        objects.append(f"<< /Type /Pages /Kids [ {kids_str} ] /Count {len(pages_all)} >>".encode("latin-1"))
        objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
        objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")

        for idx, cmds in enumerate(pages_all):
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
