import { useCallback, useEffect, useState } from "react";
import { AlertCircle, CheckCircle2, Download, FileSpreadsheet, RefreshCw, Search } from "lucide-react";
import { apiDownload, apiRequest } from "../../api/client";
import DataTable from "../DataTable";
import { formatCurrency, formatPrice } from "../../utils/formatters";

export default function CashBookPanel({ canExport }) {
  const today = new Date().toISOString().slice(0, 10);
  const [fromDate, setFromDate] = useState(`${today.slice(0, 7)}-01`);
  const [toDate, setToDate] = useState(today);
  const [sourceType, setSourceType] = useState("");
  const [search, setSearch] = useState("");

  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [exporting, setExporting] = useState("");
  const [error, setError] = useState("");

  const loadCashBook = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const res = await apiRequest("/api/cash-bank/cash-book", {
        params: {
          from_date: fromDate || undefined,
          to_date: toDate || undefined,
          source_type: sourceType || undefined,
          search: search.trim() || undefined,
        },
      });
      setData(res);
    } catch (err) {
      setError(err.message || "Unable to load Cash Book.");
    } finally {
      setLoading(false);
    }
  }, [fromDate, search, sourceType, toDate]);

  useEffect(() => {
    loadCashBook();
  }, [loadCashBook]);

  async function handleExport(fmt) {
    setExporting(fmt);
    setError("");
    try {
      await apiDownload(`/api/cash-bank/cash-book/export/${fmt}`, {
        params: {
          from_date: fromDate || undefined,
          to_date: toDate || undefined,
          source_type: sourceType || undefined,
          search: search.trim() || undefined,
        },
        defaultFilename: `cash-book-${fromDate}-to-${toDate}.${fmt}`,
      });
    } catch (err) {
      setError(err.message || "Export failed.");
    } finally {
      setExporting("");
    }
  }

  return (
    <div>
      {error && (
        <div className="alert alert-error">
          <AlertCircle size={16} />
          <span>{error}</span>
        </div>
      )}

      {data && (
        <div className="kpi-grid kpi-grid-4" style={{ marginBottom: 16 }}>
          <div className="kpi-card">
            <div className="kpi-label">Opening Cash Balance</div>
            <div className="kpi-value num">{formatCurrency(data.opening_cash_balance)}</div>
            <div className="kpi-sub">Account 1010 before {data.from_date}</div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label">Total Cash Receipts (In)</div>
            <div className="kpi-value num" style={{ color: "#15803D" }}>
              {formatCurrency(data.total_cash_receipts)}
            </div>
            <div className="kpi-sub">
              Customer receipts: {formatCurrency(data.cash_customer_receipts)}
            </div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label">Total Cash Payments (Out)</div>
            <div className="kpi-value num" style={{ color: "#B91C1C" }}>
              {formatCurrency(data.total_cash_payments)}
            </div>
            <div className="kpi-sub">
              Exp: {formatPrice(data.cash_expenses)} · Sup: {formatPrice(data.cash_supplier_payments)} · Dep:{" "}
              {formatPrice(data.bank_cash_deposits)}
            </div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label">Closing Cash Balance</div>
            <div className="kpi-value num">{formatCurrency(data.closing_cash_balance)}</div>
            <div className="kpi-sub">
              <span className={`badge ${data.is_reconciled ? "badge-success" : "badge-danger"}`}>
                <CheckCircle2 size={11} /> GL 1010 Reconciled (Var: ₹{formatPrice(data.gl_variance)})
              </span>
            </div>
          </div>
        </div>
      )}

      <div className="card">
        <div className="card-header" style={{ flexWrap: "wrap", gap: 10 }}>
          <div>
            <h2 className="card-title">Daily Cash Book (GL 1010 — Cash in Hand)</h2>
            <div style={{ fontSize: "0.78rem", color: "var(--text-muted)" }}>
              Cash sales/customer receipts, expenses, supplier payments, refunds, and cash deposits/withdrawals
            </div>
          </div>
          <div className="toolbar-group">
            <button type="button" className="btn btn-secondary btn-sm" onClick={loadCashBook} disabled={loading}>
              <RefreshCw size={14} /> Refresh
            </button>
            {canExport && (
              <>
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={() => handleExport("xlsx")}
                  disabled={!!exporting}
                >
                  <FileSpreadsheet size={14} /> Excel
                </button>
                <button
                  type="button"
                  className="btn btn-primary btn-sm"
                  onClick={() => handleExport("pdf")}
                  disabled={!!exporting}
                >
                  <Download size={14} /> PDF
                </button>
              </>
            )}
          </div>
        </div>

        <div className="filter-bar" style={{ padding: "0 16px 12px" }}>
          <div className="filter-search">
            <div className="input-icon-wrap">
              <Search size={15} className="input-icon-left" />
              <input
                type="search"
                className="input input-with-icon"
                placeholder="Search document no., customer/supplier, description..."
                value={search}
                onChange={(e) => setSearch(e.target.value)}
              />
            </div>
          </div>
          <input type="date" className="input" style={{ width: 150 }} value={fromDate} onChange={(e) => setFromDate(e.target.value)} />
          <input type="date" className="input" style={{ width: 150 }} value={toDate} onChange={(e) => setToDate(e.target.value)} />
          <select className="select" style={{ width: 185 }} value={sourceType} onChange={(e) => setSourceType(e.target.value)}>
            <option value="">All Cash Entries</option>
            <option value="CUSTOMER_RECEIPT">Customer Cash Receipts</option>
            <option value="EXPENSE_PAYMENT">Cash Expenses</option>
            <option value="SUPPLIER_PAYMENT">Supplier Cash Payments</option>
            <option value="CUSTOMER_REFUND">Cash Refunds</option>
            <option value="BANK">Bank Cash Deposits/Withdrawals</option>
            <option value="PETTY_CASH">Petty Cash Transfers</option>
            <option value="CASH_ADJUSTMENT">Cash Closing Adjustments</option>
          </select>
        </div>

        <DataTable
          columns={[
            { key: "dt", label: "Date", render: (e) => e.entry_date },
            { key: "cat", label: "Category", render: (e) => <span className="badge badge-neutral">{e.category_label}</span> },
            {
              key: "doc",
              label: "Doc / Journal",
              cellClassName: "num",
              render: (e) => (
                <div>
                  <strong>{e.document_number}</strong>
                  {e.journal_entry_number && (
                    <div style={{ fontSize: "0.72rem", color: "var(--text-muted)" }}>{e.journal_entry_number}</div>
                  )}
                </div>
              ),
            },
            {
              key: "party",
              label: "Party / Counter",
              render: (e) => (
                <div>
                  <div style={{ fontWeight: 500 }}>{e.party_or_counter}</div>
                  <div style={{ fontSize: "0.72rem", color: "var(--text-muted)" }}>{e.description}</div>
                </div>
              ),
            },
            {
              key: "rec",
              label: "Receipt (₹)",
              headerClassName: "text-right",
              cellClassName: "text-right num",
              render: (e) =>
                Number(e.receipt_amount) > 0 ? (
                  <span style={{ color: "#15803D" }}>+{formatPrice(e.receipt_amount)}</span>
                ) : (
                  "—"
                ),
            },
            {
              key: "pay",
              label: "Payment (₹)",
              headerClassName: "text-right",
              cellClassName: "text-right num",
              render: (e) =>
                Number(e.payment_amount) > 0 ? (
                  <span style={{ color: "#B91C1C" }}>-{formatPrice(e.payment_amount)}</span>
                ) : (
                  "—"
                ),
            },
            {
              key: "bal",
              label: "Running Cash (₹)",
              headerClassName: "text-right",
              cellClassName: "text-right num",
              render: (e) => <strong>{formatPrice(e.running_balance)}</strong>,
            },
          ]}
          rows={data?.entries || []}
          rowKey={(e) => e.entry_id}
          loading={loading}
          emptyMessage="No cash transactions recorded in this date range."
        />
      </div>
    </div>
  );
}
