import { useCallback, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  AlertCircle,
  Download,
  FileSpreadsheet,
  FileText,
  RefreshCw,
  Search,
} from "lucide-react";
import { apiDownload, apiRequest } from "../../api/client";
import { useAuth } from "../../context/AuthContext";
import DataTable from "../DataTable";
import { formatCurrency, formatPrice } from "../../utils/formatters";
import {
  buildLedgerOverviewQueryParams,
  formatSignedBalance,
} from "../../utils/ledgerHelpers";
import LedgerControlBar from "./LedgerControlBar";

export default function CustomerLedgerPanel() {
  const navigate = useNavigate();
  const { user } = useAuth();
  const canExport =
    user?.roles?.includes("owner") ||
    user?.roles?.includes("admin") ||
    (user?.permissions || []).includes("ledgers:export");

  const [fiscalYears, setFiscalYears] = useState([]);
  const [fySelection, setFySelection] = useState("CUSTOM");
  const [asOfDate, setAsOfDate] = useState("");
  const [search, setSearch] = useState("");
  const [category, setCategory] = useState("");
  const [statusFilter, setStatusFilter] = useState("all");
  const [balanceFilter, setBalanceFilter] = useState("all");
  const [sortBy, setSortBy] = useState("net_balance");
  const [sortDir, setSortDir] = useState("desc");
  const [page, setPage] = useState(1);

  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [exporting, setExporting] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    apiRequest("/api/ledgers/fiscal-years")
      .then((rows) => setFiscalYears(rows || []))
      .catch(() => {});
  }, []);

  const loadLedger = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const res = await apiRequest("/api/ledgers/customers", {
        params: buildLedgerOverviewQueryParams({
          asOfDate,
          fySelection,
          availableFys: fiscalYears,
          search,
          category,
          statusFilter,
          balanceFilter,
          sortBy,
          sortDir,
          page,
          pageSize: 20,
        }),
      });
      setData(res);
    } catch (err) {
      setError(err.message || "Unable to load Customer Ledger.");
    } finally {
      setLoading(false);
    }
  }, [
    asOfDate,
    balanceFilter,
    category,
    fiscalYears,
    fySelection,
    page,
    search,
    sortBy,
    sortDir,
    statusFilter,
  ]);

  useEffect(() => {
    loadLedger();
  }, [loadLedger]);

  async function handleExport(fmt) {
    setExporting(fmt);
    setError("");
    try {
      const params = buildLedgerOverviewQueryParams({
        asOfDate,
        fySelection,
        availableFys: fiscalYears,
        search,
        category,
        statusFilter,
        balanceFilter,
        sortBy,
        sortDir,
      });
      await apiDownload(`/api/ledgers/customers/export/${fmt}`, {
        params,
        defaultFilename: `customer-ledger.${fmt}`,
      });
    } catch (err) {
      setError(err.message || `Failed to export ${fmt.toUpperCase()} ledger.`);
    } finally {
      setExporting("");
    }
  }

  const summary = data?.summary;
  const rows = data?.items || [];

  const columns = [
    {
      key: "customer",
      label: "Customer",
      render: (r) => (
        <div>
          <div style={{ fontWeight: 600 }}>
            {r.customer_code} — {r.name}
          </div>
          <div style={{ fontSize: "0.73rem", color: "var(--text-muted)" }}>
            {r.phone || "No phone"} · {r.customer_category}
            {r.payment_terms ? ` · ${r.payment_terms}` : ""}
          </div>
        </div>
      ),
    },
    {
      key: "credit_limit",
      label: "Credit Limit",
      headerClassName: "text-right",
      cellClassName: "text-right num",
      render: (r) => (
        <div>
          <div>{formatPrice(r.credit_limit)}</div>
          {r.is_over_credit_limit && (
            <span className="badge badge-danger" style={{ fontSize: "0.68rem" }}>
              Over Limit ({r.credit_utilized_pct}%)
            </span>
          )}
        </div>
      ),
    },
    {
      key: "invoiced",
      label: "Invoiced (₹)",
      headerClassName: "text-right",
      cellClassName: "text-right num",
      render: (r) => formatPrice(r.total_invoiced),
    },
    {
      key: "receipts",
      label: "Receipts (₹)",
      headerClassName: "text-right",
      cellClassName: "text-right num",
      render: (r) => (
        <div>
          <div>{formatPrice(r.total_receipts)}</div>
          {Number(r.pending_offline_receipts) > 0 && (
            <div style={{ fontSize: "0.7rem", color: "#B7791F" }}>
              +{formatPrice(r.pending_offline_receipts)} UPI pend.
            </div>
          )}
        </div>
      ),
    },
    {
      key: "receivable",
      label: "Receivable (₹)",
      headerClassName: "text-right",
      cellClassName: "text-right num",
      render: (r) => <strong>{formatPrice(r.outstanding_receivable)}</strong>,
    },
    {
      key: "overdue",
      label: "Overdue (₹)",
      headerClassName: "text-right",
      cellClassName: "text-right num",
      render: (r) => (
        <span style={{ color: Number(r.ageing?.overdue_total) > 0 ? "#B91C1C" : "var(--text-muted)" }}>
          {formatPrice(r.ageing?.overdue_total)}
        </span>
      ),
    },
    {
      key: "adv_cr",
      label: "Adv / Ret Cr",
      headerClassName: "text-right",
      cellClassName: "text-right num",
      render: (r) => formatPrice(Number(r.unallocated_advance) + Number(r.unsettled_return_credit)),
    },
    {
      key: "net",
      label: "Net Balance",
      headerClassName: "text-right",
      cellClassName: "text-right num",
      render: (r) => (
        <strong
          style={{
            color:
              r.net_balance_type === "DR"
                ? "#123B63"
                : r.net_balance_type === "CR"
                  ? "#15803D"
                  : "var(--text-muted)",
          }}
        >
          {formatSignedBalance(r.net_balance, r.net_balance_type)}
        </strong>
      ),
    },
    {
      key: "actions",
      label: "Actions",
      headerClassName: "text-right",
      cellClassName: "text-right",
      render: (r) => (
        <button
          type="button"
          className="btn btn-secondary btn-sm"
          onClick={() => navigate(`/reports/customer-ledger/${r.customer_id}`)}
        >
          <FileText size={13} /> Statement
        </button>
      ),
    },
  ];

  return (
    <div>
      {error && (
        <div className="alert alert-error">
          <AlertCircle size={16} />
          <span>{error}</span>
        </div>
      )}

      {summary && (
        <div className="kpi-grid kpi-grid-4" style={{ marginBottom: 16 }}>
          <div className="kpi-card">
            <div className="kpi-label">Outstanding Receivable</div>
            <div className="kpi-value num">{formatCurrency(summary.total_receivable)}</div>
            <div className="kpi-sub">
              {summary.active_customers_with_balance} / {summary.total_customers} accounts active
            </div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label">Overdue Receivable</div>
            <div className="kpi-value num" style={{ color: "#B91C1C" }}>
              {formatCurrency(summary.overdue_receivable)}
            </div>
            <div className="kpi-sub">As of {data?.as_of_date}</div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label">Unallocated Advances</div>
            <div className="kpi-value num">{formatCurrency(summary.total_unallocated_advances)}</div>
            <div className="kpi-sub">
              Pending offline UPI: {formatCurrency(summary.pending_offline_receipts)}
            </div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label">Unsettled Return Credits</div>
            <div className="kpi-value num">{formatCurrency(summary.total_unsettled_return_credits)}</div>
            <div className="kpi-sub">
              Net Position: {formatCurrency(summary.net_customer_position)}
            </div>
          </div>
        </div>
      )}

      <LedgerControlBar
        reconciliation={data?.reconciliation || []}
        title="Receivables Control Account Reconciliation (1100 / 2200 / 2210)"
      />

      <div className="card">
        <div className="card-header" style={{ flexWrap: "wrap", gap: 10 }}>
          <div>
            <h2 className="card-title">Customer Ledger Overview</h2>
            <div style={{ fontSize: "0.78rem", color: "var(--text-muted)" }}>
              Posted invoices, receipts, advances, and sales return credits as of {data?.as_of_date || "today"}
            </div>
          </div>
          <div className="toolbar-group" style={{ flexWrap: "wrap" }}>
            <button type="button" className="btn btn-secondary btn-sm" onClick={loadLedger} disabled={loading}>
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
                  <FileSpreadsheet size={14} /> {exporting === "xlsx" ? "Exporting..." : "Excel"}
                </button>
                <button
                  type="button"
                  className="btn btn-primary btn-sm"
                  onClick={() => handleExport("pdf")}
                  disabled={!!exporting}
                >
                  <Download size={14} /> {exporting === "pdf" ? "Exporting..." : "PDF"}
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
                placeholder="Search customer code, name, phone, GSTIN..."
                value={search}
                onChange={(e) => {
                  setSearch(e.target.value);
                  setPage(1);
                }}
              />
            </div>
          </div>
          <select
            className="select"
            style={{ width: 170 }}
            value={fySelection}
            onChange={(e) => {
              setFySelection(e.target.value);
              setAsOfDate("");
              setPage(1);
            }}
          >
            <option value="CUSTOM">Current As-of Date</option>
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
            title="As of Date"
            value={asOfDate}
            onChange={(e) => {
              setAsOfDate(e.target.value);
              setFySelection("CUSTOM");
              setPage(1);
            }}
          />
          <select
            className="select"
            style={{ width: 135 }}
            value={category}
            onChange={(e) => {
              setCategory(e.target.value);
              setPage(1);
            }}
          >
            <option value="">All Categories</option>
            <option value="RETAIL">Retail</option>
            <option value="WHOLESALE">Wholesale</option>
            <option value="DEALER">Dealer</option>
            <option value="INSTITUTIONAL">Institutional</option>
          </select>
          <select
            className="select"
            style={{ width: 150 }}
            value={balanceFilter}
            onChange={(e) => {
              setBalanceFilter(e.target.value);
              setPage(1);
            }}
          >
            <option value="all">All Balances</option>
            <option value="receivable">Receivable &gt; 0</option>
            <option value="overdue">Overdue Only</option>
            <option value="advance">Has Advance / Credit</option>
            <option value="settled">Settled (Zero)</option>
          </select>
          <select
            className="select"
            style={{ width: 150 }}
            value={`${sortBy}:${sortDir}`}
            onChange={(e) => {
              const [sb, sd] = e.target.value.split(":");
              setSortBy(sb);
              setSortDir(sd);
              setPage(1);
            }}
          >
            <option value="net_balance:desc">Net Balance (High-Low)</option>
            <option value="outstanding_receivable:desc">Receivable (High-Low)</option>
            <option value="overdue_total:desc">Overdue (High-Low)</option>
            <option value="total_invoiced:desc">Invoiced (High-Low)</option>
            <option value="name:asc">Name (A-Z)</option>
            <option value="last_transaction_date:desc">Latest Activity</option>
          </select>
        </div>

        <DataTable
          columns={columns}
          rows={rows}
          rowKey={(r) => r.customer_id}
          loading={loading}
          loadingMessage="Computing customer ledger balances and ageing..."
          emptyMessage="No customer ledger accounts matched your filter."
          pagination={{
            page,
            pageSize: 20,
            total: data?.total || 0,
            onPageChange: setPage,
          }}
        />
      </div>
    </div>
  );
}

