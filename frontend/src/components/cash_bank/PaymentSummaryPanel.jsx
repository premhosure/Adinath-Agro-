import { useCallback, useEffect, useState } from "react";
import { AlertCircle, Download, FileSpreadsheet, RefreshCw } from "lucide-react";
import { apiDownload, apiRequest } from "../../api/client";
import DataTable from "../DataTable";
import { formatCurrency, formatPrice } from "../../utils/formatters";

export default function PaymentSummaryPanel({ canExport }) {
  const today = new Date().toISOString().slice(0, 10);
  const [fromDate, setFromDate] = useState(`${today.slice(0, 4)}-04-01`);
  const [toDate, setToDate] = useState(today);
  const [viewMode, setViewMode] = useState("daily");

  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [exporting, setExporting] = useState("");
  const [error, setError] = useState("");

  const loadSummary = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const res = await apiRequest("/api/cash-bank/payment-summary", {
        params: {
          from_date: fromDate || undefined,
          to_date: toDate || undefined,
        },
      });
      setData(res);
    } catch (err) {
      setError(err.message || "Unable to load payment summary.");
    } finally {
      setLoading(false);
    }
  }, [fromDate, toDate]);

  useEffect(() => {
    loadSummary();
  }, [loadSummary]);

  async function handleExport(fmt) {
    setExporting(fmt);
    setError("");
    try {
      await apiDownload(`/api/cash-bank/payment-summary/export/${fmt}`, {
        params: { from_date: fromDate || undefined, to_date: toDate || undefined },
        defaultFilename: `payment-summary-${fromDate}-to-${toDate}.${fmt}`,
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
            <div className="kpi-label">Customer Receipts</div>
            <div className="kpi-value num" style={{ color: "#15803D" }}>
              {formatCurrency(data.total_customer_receipts)}
            </div>
            <div className="kpi-sub">Confirmed Cash, UPI, Bank &amp; Cheque</div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label">Supplier Payments</div>
            <div className="kpi-value num">{formatCurrency(data.total_supplier_payments)}</div>
            <div className="kpi-sub">Posted AP bills &amp; advances</div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label">Expenses &amp; Refunds</div>
            <div className="kpi-value num" style={{ color: "#B91C1C" }}>
              {formatCurrency(Number(data.total_expenses) + Number(data.total_refunds))}
            </div>
            <div className="kpi-sub">
              Exp: {formatPrice(data.total_expenses)} · Refunds: {formatPrice(data.total_refunds)}
            </div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label">Internal Bank Transfers</div>
            <div className="kpi-value num">{formatCurrency(data.total_bank_transfers)}</div>
            <div className="kpi-sub">
              Net Cash: {formatPrice(data.total_cash_net)} · UPI: {formatPrice(data.total_upi_net)}
            </div>
          </div>
        </div>
      )}

      <div className="card" style={{ marginBottom: 16 }}>
        <div className="card-header" style={{ flexWrap: "wrap", gap: 10 }}>
          <div>
            <h2 className="card-title">Payment Mode &amp; Category Summary</h2>
            <div style={{ fontSize: "0.78rem", color: "var(--text-muted)" }}>
              Consolidated flow breakdown by Cash, UPI, Bank, Cheque &amp; Other without double-counting internal transfers
            </div>
          </div>
          <div className="toolbar-group">
            <input type="date" className="input" style={{ width: 145 }} value={fromDate} onChange={(e) => setFromDate(e.target.value)} />
            <input type="date" className="input" style={{ width: 145 }} value={toDate} onChange={(e) => setToDate(e.target.value)} />
            <button type="button" className="btn btn-secondary btn-sm" onClick={loadSummary} disabled={loading}>
              <RefreshCw size={14} /> Refresh
            </button>
            {canExport && (
              <>
                <button type="button" className="btn btn-secondary btn-sm" onClick={() => handleExport("xlsx")} disabled={!!exporting}>
                  <FileSpreadsheet size={14} /> Excel
                </button>
                <button type="button" className="btn btn-primary btn-sm" onClick={() => handleExport("pdf")} disabled={!!exporting}>
                  <Download size={14} /> PDF
                </button>
              </>
            )}
          </div>
        </div>

        <DataTable
          columns={[
            { key: "cat", label: "Transaction Category", render: (r) => <strong>{r.category}</strong> },
            { key: "cash", label: "Cash (₹)", headerClassName: "text-right", cellClassName: "text-right num", render: (r) => formatPrice(r.cash_amount) },
            { key: "upi", label: "UPI (₹)", headerClassName: "text-right", cellClassName: "text-right num", render: (r) => formatPrice(r.upi_amount) },
            { key: "bank", label: "Bank (₹)", headerClassName: "text-right", cellClassName: "text-right num", render: (r) => formatPrice(r.bank_amount) },
            { key: "oth", label: "Cheque/Other", headerClassName: "text-right", cellClassName: "text-right num", render: (r) => formatPrice(r.cheque_other_amount) },
            { key: "tot", label: "Total (₹)", headerClassName: "text-right", cellClassName: "text-right num", render: (r) => <strong>{formatPrice(r.total_amount)}</strong> },
            { key: "cnt", label: "Txns", headerClassName: "text-right", cellClassName: "text-right num", render: (r) => r.tx_count },
          ]}
          rows={data?.by_category || []}
          rowKey={(r) => r.category}
          loading={loading}
        />
      </div>

      <div className="card">
        <div className="card-header">
          <h2 className="card-title">{viewMode === "daily" ? "Date-wise Breakdown" : "Monthly Trends"}</h2>
          <div className="toolbar-group">
            <button
              type="button"
              className={`btn btn-sm ${viewMode === "daily" ? "btn-primary" : "btn-secondary"}`}
              onClick={() => setViewMode("daily")}
            >
              Daily View
            </button>
            <button
              type="button"
              className={`btn btn-sm ${viewMode === "monthly" ? "btn-primary" : "btn-secondary"}`}
              onClick={() => setViewMode("monthly")}
            >
              Monthly View
            </button>
          </div>
        </div>

        {viewMode === "daily" ? (
          <DataTable
            columns={[
              { key: "dt", label: "Date", render: (r) => <strong>{r.summary_date}</strong> },
              { key: "rec", label: "Receipts", headerClassName: "text-right", cellClassName: "text-right num", render: (r) => formatPrice(r.customer_receipts) },
              { key: "sup", label: "Sup. Pay", headerClassName: "text-right", cellClassName: "text-right num", render: (r) => formatPrice(r.supplier_payments) },
              { key: "exp", label: "Expenses", headerClassName: "text-right", cellClassName: "text-right num", render: (r) => formatPrice(r.expenses) },
              { key: "ref", label: "Refunds", headerClassName: "text-right", cellClassName: "text-right num", render: (r) => formatPrice(r.refunds) },
              { key: "trf", label: "Transfers", headerClassName: "text-right", cellClassName: "text-right num", render: (r) => formatPrice(r.bank_transfers) },
              { key: "net", label: "Net Cash+UPI+Bank", headerClassName: "text-right", cellClassName: "text-right num", render: (r) => <strong>{formatPrice(r.net_cash_upi_bank)}</strong> },
            ]}
            rows={data?.daily_series || []}
            rowKey={(r) => r.summary_date}
            loading={loading}
            emptyMessage="No payment activity recorded in this window."
          />
        ) : (
          <DataTable
            columns={[
              { key: "mo", label: "Month", render: (r) => <strong>{r.label}</strong> },
              { key: "c", label: "Cash Net", headerClassName: "text-right", cellClassName: "text-right num", render: (r) => formatPrice(r.cash_net) },
              { key: "u", label: "UPI Net", headerClassName: "text-right", cellClassName: "text-right num", render: (r) => formatPrice(r.upi_net) },
              { key: "b", label: "Bank Net", headerClassName: "text-right", cellClassName: "text-right num", render: (r) => formatPrice(r.bank_net) },
              { key: "rec", label: "Receipts", headerClassName: "text-right", cellClassName: "text-right num", render: (r) => formatPrice(r.customer_receipts) },
              { key: "sup", label: "Sup. Pay", headerClassName: "text-right", cellClassName: "text-right num", render: (r) => formatPrice(r.supplier_payments) },
              { key: "exp", label: "Expenses", headerClassName: "text-right", cellClassName: "text-right num", render: (r) => formatPrice(r.expenses) },
              { key: "trf", label: "Transfers", headerClassName: "text-right", cellClassName: "text-right num", render: (r) => formatPrice(r.bank_transfers) },
            ]}
            rows={data?.monthly_series || []}
            rowKey={(r) => r.month_key}
            loading={loading}
            emptyMessage="No monthly summary rows available."
          />
        )}
      </div>
    </div>
  );
}
