import { useCallback, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  AlertCircle,
  ArrowLeft,
  Download,
  FileSpreadsheet,
  Printer,
  RefreshCw,
} from "lucide-react";
import { apiDownload, apiRequest } from "../../api/client";
import { useAuth } from "../../context/AuthContext";
import DataTable from "../DataTable";
import { formatCurrency, formatPrice } from "../../utils/formatters";
import {
  buildStatementQueryParams,
  formatSignedBalance,
  getAgeingBadgeClass,
} from "../../utils/ledgerHelpers";

export default function LedgerStatementView({ mode, partyId }) {
  const isCustomer = mode === "customer";
  const navigate = useNavigate();
  const { user } = useAuth();
  const canExport =
    user?.roles?.includes("owner") ||
    user?.roles?.includes("admin") ||
    (user?.permissions || []).includes("ledgers:export");

  const [fiscalYears, setFiscalYears] = useState([]);
  const [fySelection, setFySelection] = useState("CUSTOM");
  const [fromDate, setFromDate] = useState("");
  const [toDate, setToDate] = useState("");
  const [transactionType, setTransactionType] = useState("");
  const [includeReversed, setIncludeReversed] = useState(false);

  const [stmt, setStmt] = useState(null);
  const [loading, setLoading] = useState(true);
  const [exporting, setExporting] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    apiRequest("/api/ledgers/fiscal-years")
      .then((rows) => setFiscalYears(rows || []))
      .catch(() => {});
  }, []);

  const endpointBase = isCustomer
    ? `/api/ledgers/customers/${partyId}`
    : `/api/ledgers/suppliers/${partyId}`;

  const loadStatement = useCallback(async () => {
    if (!partyId) return;
    setLoading(true);
    setError("");
    try {
      const res = await apiRequest(endpointBase, {
        params: buildStatementQueryParams({
          fromDate,
          toDate,
          fySelection,
          availableFys: fiscalYears,
          transactionType,
          includeReversed,
        }),
      });
      setStmt(res);
      if (res?.from_date && !fromDate) setFromDate(res.from_date);
      if (res?.to_date && !toDate) setToDate(res.to_date);
    } catch (err) {
      setError(err.message || "Unable to load account statement.");
    } finally {
      setLoading(false);
    }
  }, [endpointBase, fiscalYears, fromDate, fySelection, includeReversed, partyId, toDate, transactionType]);

  useEffect(() => {
    loadStatement();
  }, [loadStatement]);

  async function handleExport(fmt) {
    setExporting(fmt);
    setError("");
    try {
      const params = buildStatementQueryParams({
        fromDate,
        toDate,
        fySelection,
        availableFys: fiscalYears,
        transactionType,
        includeReversed,
      });
      await apiDownload(`${endpointBase}/export/${fmt}`, {
        params,
        defaultFilename: `${mode}-statement.${fmt}`,
      });
    } catch (err) {
      setError(err.message || `Failed to export ${fmt.toUpperCase()} statement.`);
    } finally {
      setExporting("");
    }
  }

  const party = isCustomer ? stmt?.customer : stmt?.supplier;
  const partyCode = isCustomer ? party?.customer_code : party?.supplier_code;

  const entryColumns = [
    { key: "date", label: "Date", render: (e) => e.entry_date },
    {
      key: "type",
      label: "Type",
      render: (e) => (
        <span className={`badge ${e.affects_balance ? "badge-info" : "badge-neutral"}`}>
          {e.transaction_type}
        </span>
      ),
    },
    {
      key: "doc",
      label: "Document No.",
      cellClassName: "num",
      render: (e) => (
        <div>
          <strong>{e.document_number}</strong>
          {e.reference_number && (
            <div style={{ fontSize: "0.72rem", color: "var(--text-muted)" }}>
              Ref: {e.reference_number}
            </div>
          )}
        </div>
      ),
    },
    {
      key: "desc",
      label: "Particulars / Journal",
      render: (e) => (
        <div style={{ opacity: e.affects_balance ? 1 : 0.7 }}>
          <div>{e.description}</div>
          <div style={{ fontSize: "0.72rem", color: "var(--text-muted)" }}>
            {e.status}
            {e.journal_entry_number ? ` · JE ${e.journal_entry_number}` : ""}
            {!e.affects_balance ? " · Memo / Reversed" : ""}
          </div>
        </div>
      ),
    },
    {
      key: "debit",
      label: "Debit (₹)",
      headerClassName: "text-right",
      cellClassName: "text-right num",
      render: (e) => (Number(e.debit_amount) > 0 ? formatPrice(e.debit_amount) : "—"),
    },
    {
      key: "credit",
      label: "Credit (₹)",
      headerClassName: "text-right",
      cellClassName: "text-right num",
      render: (e) => (Number(e.credit_amount) > 0 ? formatPrice(e.credit_amount) : "—"),
    },
    {
      key: "bal",
      label: "Running Balance",
      headerClassName: "text-right",
      cellClassName: "text-right num",
      render: (e) => (
        <strong>{formatSignedBalance(e.running_balance, e.balance_type)}</strong>
      ),
    },
  ];

  const txTypeOptions = isCustomer
    ? [
        { value: "", label: "All Transactions" },
        { value: "INVOICE", label: "Sales Invoices" },
        { value: "RECEIPT", label: "Customer Receipts" },
        { value: "ADVANCE_ALLOCATION", label: "Advance Allocations" },
        { value: "SALES_RETURN", label: "Sales Returns" },
        { value: "REFUND", label: "Customer Refunds" },
      ]
    : [
        { value: "", label: "All Transactions" },
        { value: "GRN", label: "Goods Receipts (GRN)" },
        { value: "SUPPLIER_BILL", label: "Supplier Bills" },
        { value: "SUPPLIER_PAYMENT", label: "Supplier Payments" },
        { value: "SUPPLIER_ADVANCE_ALLOCATION", label: "Advance Allocations" },
        { value: "PURCHASE_RETURN", label: "Purchase Returns / Debit Notes" },
      ];

  return (
    <div className="printable-invoice-area">
      <div className="page-header-row no-print">
        <div>
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={() =>
                navigate(`/reports?tab=${isCustomer ? "customer_ledger" : "supplier_ledger"}`)
              }
            >
              <ArrowLeft size={14} /> Back to Ledger
            </button>
            <h1 className="page-title" style={{ margin: 0 }}>
              {isCustomer ? "Customer Account Statement" : "Supplier Account Statement"}
            </h1>
          </div>
          <div className="page-breadcrumb">
            Adinath Agro Service / Reports / {isCustomer ? "Customer Ledger" : "Supplier Ledger"} /{" "}
            {partyCode || partyId}
          </div>
        </div>
        <div className="header-actions">
          <button type="button" className="btn btn-secondary btn-sm" onClick={loadStatement} disabled={loading}>
            <RefreshCw size={14} /> Refresh
          </button>
          <button type="button" className="btn btn-secondary btn-sm" onClick={() => window.print()}>
            <Printer size={14} /> Print
          </button>
          {canExport && (
            <>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => handleExport("xlsx")}
                disabled={!!exporting}
              >
                <FileSpreadsheet size={14} /> {exporting === "xlsx" ? "Exporting..." : "Excel"}
              </button>
              <button
                type="button"
                className="btn btn-primary btn-sm"
                onClick={() => handleExport("pdf")}
                disabled={!!exporting}
              >
                <Download size={14} /> {exporting === "pdf" ? "Exporting..." : "Multi-page PDF"}
              </button>
            </>
          )}
        </div>
      </div>

      {error && (
        <div className="alert alert-error">
          <AlertCircle size={16} />
          <span>{error}</span>
        </div>
      )}

      {party && (
        <div className="card" style={{ marginBottom: 16 }}>
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))",
              gap: 14,
              padding: 16,
            }}
          >
            <div>
              <div style={{ fontSize: "0.74rem", color: "var(--text-muted)" }}>
                {isCustomer ? "Customer Account" : "Supplier Account"}
              </div>
              <div style={{ fontSize: "1.02rem", fontWeight: 700, color: "var(--navy)" }}>
                {partyCode} — {party.name}
              </div>
              {party.business_name && (
                <div style={{ fontSize: "0.82rem", color: "var(--text-main)" }}>
                  {party.business_name}
                </div>
              )}
              <div style={{ fontSize: "0.78rem", color: "var(--text-muted)", marginTop: 4 }}>
                Phone: {party.phone || "—"} | GSTIN: {party.gstin || "Unregistered"} | State:{" "}
                {party.state_code || "—"}
              </div>
            </div>

            <div>
              <div style={{ fontSize: "0.74rem", color: "var(--text-muted)" }}>Credit &amp; Terms</div>
              <div style={{ fontWeight: 600 }}>
                Credit Limit: {formatCurrency(party.credit_limit)}
              </div>
              <div style={{ fontSize: "0.8rem", color: "var(--text-muted)" }}>
                Terms: {party.payment_terms || "Immediate"}
              </div>
              {isCustomer ? (
                <div style={{ fontSize: "0.78rem", marginTop: 4 }}>
                  Category: <span className="badge badge-neutral">{party.customer_category}</span>
                  {party.is_over_credit_limit && (
                    <span className="badge badge-danger" style={{ marginLeft: 6 }}>
                      Over Credit Limit
                    </span>
                  )}
                </div>
              ) : (
                <div style={{ fontSize: "0.78rem", marginTop: 4 }}>
                  Unbilled GRNI: <strong>{formatCurrency(party.unbilled_grni)}</strong>
                </div>
              )}
            </div>

            <div>
              <div style={{ fontSize: "0.74rem", color: "var(--text-muted)" }}>Period Opening &amp; Closing</div>
              <div style={{ fontSize: "0.82rem" }}>
                Opening ({stmt.from_date}):{" "}
                <strong className="num">
                  {formatSignedBalance(stmt.opening_balance, stmt.opening_balance_type)}
                </strong>
              </div>
              <div style={{ fontSize: "0.82rem", marginTop: 2 }}>
                Dr {formatCurrency(stmt.total_debit)} | Cr {formatCurrency(stmt.total_credit)}
              </div>
              <div style={{ fontSize: "0.98rem", marginTop: 4, color: "var(--navy)" }}>
                Closing ({stmt.to_date}):{" "}
                <strong className="num">
                  {formatSignedBalance(stmt.closing_balance, stmt.closing_balance_type)}
                </strong>
              </div>
            </div>

            <div>
              <div style={{ fontSize: "0.74rem", color: "var(--text-muted)" }}>
                {isCustomer ? "Receivable Ageing" : "Payable Ageing"} (as of {stmt.to_date})
              </div>
              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 4, fontSize: "0.76rem", marginTop: 4 }}>
                <span>Current: {formatPrice(stmt.ageing.current_not_due)}</span>
                <span>1–30d: {formatPrice(stmt.ageing.days_1_30)}</span>
                <span>31–60d: {formatPrice(stmt.ageing.days_31_60)}</span>
                <span>61–90d: {formatPrice(stmt.ageing.days_61_90)}</span>
                <span>90+d: {formatPrice(stmt.ageing.days_90_plus)}</span>
                <strong style={{ color: Number(stmt.ageing.overdue_total) > 0 ? "#B91C1C" : "inherit" }}>
                  Overdue: {formatPrice(stmt.ageing.overdue_total)}
                </strong>
              </div>
            </div>
          </div>
        </div>
      )}

      <div className="card" style={{ marginBottom: 16 }}>
        <div className="filter-bar no-print" style={{ padding: "12px 16px" }}>
          <select
            className="select"
            style={{ width: 175 }}
            value={fySelection}
            onChange={(e) => {
              const val = e.target.value;
              setFySelection(val);
              if (val !== "CUSTOM") {
                const matched = fiscalYears.find((f) => (f.id || f.code) === val);
                if (matched) {
                  setFromDate(matched.start_date);
                  setToDate(matched.end_date);
                }
              }
            }}
          >
            <option value="CUSTOM">Custom Date Window</option>
            {fiscalYears.map((fy) => (
              <option key={fy.code} value={fy.id || fy.code}>
                {fy.label}
              </option>
            ))}
          </select>
          <input
            type="date"
            className="input"
            style={{ width: 150 }}
            value={fromDate}
            onChange={(e) => {
              setFromDate(e.target.value);
              setFySelection("CUSTOM");
            }}
          />
          <input
            type="date"
            className="input"
            style={{ width: 150 }}
            value={toDate}
            onChange={(e) => {
              setToDate(e.target.value);
              setFySelection("CUSTOM");
            }}
          />
          <select
            className="select"
            style={{ width: 200 }}
            value={transactionType}
            onChange={(e) => setTransactionType(e.target.value)}
          >
            {txTypeOptions.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
          <label style={{ display: "flex", alignItems: "center", gap: 6, fontSize: "0.82rem", cursor: "pointer" }}>
            <input
              type="checkbox"
              checked={includeReversed}
              onChange={(e) => setIncludeReversed(e.target.checked)}
            />
            Include reversed &amp; memo entries
          </label>
        </div>

        <DataTable
          columns={entryColumns}
          rows={stmt?.entries || []}
          rowKey={(e, idx) => `${e.entry_id}-${e.transaction_type}-${idx}`}
          loading={loading}
          loadingMessage="Building running ledger statement..."
          emptyMessage="No transactions recorded in the selected date window."
        />
      </div>

      {stmt && (
        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(auto-fit, minmax(380px, 1fr))",
            gap: 16,
          }}
        >
          <div className="card">
            <div className="card-header">
              <h2 className="card-title">
                {isCustomer ? "Open Invoices & Ageing" : "Open Supplier Bills & Ageing"}
              </h2>
            </div>
            <DataTable
              columns={
                isCustomer
                  ? [
                      { key: "no", label: "Invoice", cellClassName: "num", render: (r) => <strong>{r.invoice_number}</strong> },
                      { key: "dt", label: "Date / Due", render: (r) => `${r.invoice_date}${r.due_date ? ` / ${r.due_date}` : ""}` },
                      { key: "tot", label: "Total", headerClassName: "text-right", cellClassName: "text-right num", render: (r) => formatPrice(r.grand_total) },
                      { key: "out", label: "Outstanding", headerClassName: "text-right", cellClassName: "text-right num", render: (r) => <strong>{formatPrice(r.outstanding_amount)}</strong> },
                      {
                        key: "age",
                        label: "Ageing",
                        render: (r) => (
                          <span className={`badge ${getAgeingBadgeClass(r.ageing_bucket)}`}>
                            {r.ageing_bucket} ({r.days_overdue}d)
                          </span>
                        ),
                      },
                    ]
                  : [
                      { key: "no", label: "Bill", cellClassName: "num", render: (r) => <strong>{r.bill_number}</strong> },
                      { key: "dt", label: "Date / Due", render: (r) => `${r.bill_date}${r.due_date ? ` / ${r.due_date}` : ""}` },
                      { key: "tot", label: "Total", headerClassName: "text-right", cellClassName: "text-right num", render: (r) => formatPrice(r.grand_total) },
                      { key: "out", label: "Payable", headerClassName: "text-right", cellClassName: "text-right num", render: (r) => <strong>{formatPrice(r.outstanding_amount)}</strong> },
                      {
                        key: "age",
                        label: "Ageing",
                        render: (r) => (
                          <span className={`badge ${getAgeingBadgeClass(r.ageing_bucket)}`}>
                            {r.ageing_bucket} ({r.days_overdue}d)
                          </span>
                        ),
                      },
                    ]
              }
              rows={(isCustomer ? stmt.open_invoices : stmt.open_bills) || []}
              rowKey={(r) => (isCustomer ? r.invoice_id : r.bill_id)}
              emptyMessage={isCustomer ? "No open receivable invoices." : "No open payable supplier bills."}
            />
          </div>

          <div className="card">
            <div className="card-header">
              <h2 className="card-title">
                {isCustomer ? "Unallocated Customer Advances" : "Unallocated Advances & Open GRNI"}
              </h2>
            </div>
            <DataTable
              columns={[
                {
                  key: "no",
                  label: isCustomer ? "Receipt No." : "Payment No.",
                  cellClassName: "num",
                  render: (r) => <strong>{isCustomer ? r.receipt_number : r.payment_number}</strong>,
                },
                {
                  key: "dt",
                  label: "Date / Mode",
                  render: (r) => `${isCustomer ? r.receipt_date : r.payment_date} · ${r.payment_mode}`,
                },
                {
                  key: "tot",
                  label: "Total",
                  headerClassName: "text-right",
                  cellClassName: "text-right num",
                  render: (r) => formatPrice(r.total_amount),
                },
                {
                  key: "unalloc",
                  label: "Unallocated",
                  headerClassName: "text-right",
                  cellClassName: "text-right num",
                  render: (r) => <strong>{formatPrice(r.unallocated_amount)}</strong>,
                },
              ]}
              rows={stmt.available_advances || []}
              rowKey={(r) => (isCustomer ? r.receipt_id : r.payment_id)}
              emptyMessage="No unallocated advances available."
            />

            {!isCustomer && stmt.unbilled_grns?.length > 0 && (
              <div style={{ borderTop: "1px solid var(--border)", marginTop: 10 }}>
                <div className="card-header" style={{ paddingBottom: 8 }}>
                  <h3 className="card-title" style={{ fontSize: "0.9rem" }}>
                    Unbilled Goods Receipts (GRNI)
                  </h3>
                </div>
                <DataTable
                  columns={[
                    { key: "grn", label: "GRN No.", cellClassName: "num", render: (g) => <strong>{g.grn_number}</strong> },
                    { key: "po", label: "PO No.", cellClassName: "num", render: (g) => g.po_number },
                    { key: "dt", label: "Date", render: (g) => g.receipt_date },
                    {
                      key: "val",
                      label: "Unbilled GRNI (₹)",
                      headerClassName: "text-right",
                      cellClassName: "text-right num",
                      render: (g) => <strong>{formatPrice(g.unbilled_grni_value)}</strong>,
                    },
                  ]}
                  rows={stmt.unbilled_grns}
                  rowKey={(g) => g.grn_id}
                />
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

