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

export default function SupplierLedgerPanel() {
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
      const res = await apiRequest("/api/ledgers/suppliers", {
        params: buildLedgerOverviewQueryParams({
          asOfDate,
          fySelection,
          availableFys: fiscalYears,
          search,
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
      setError(err.message || "Unable to load Supplier Ledger.");
    } finally {
      setLoading(false);
    }
  }, [
    asOfDate,
    balanceFilter,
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
        statusFilter,
        balanceFilter,
        sortBy,
        sortDir,
      });
      await apiDownload(`/api/ledgers/suppliers/export/${fmt}`, {
        params,
        defaultFilename: `supplier-ledger.${fmt}`,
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
      key: "supplier",
      label: "Supplier",
      render: (r) => (
        <div>
          <div style={{ fontWeight: 600 }}>
            {r.supplier_code} — {r.name}
          </div>
          <div style={{ fontSize: "0.73rem", color: "var(--text-muted)" }}>
            {r.phone || "No phone"}
            {r.payment_terms ? ` · ${r.payment_terms}` : ""}
            {r.gstin ? ` · GSTIN ${r.gstin}` : ""}
          </div>
        </div>
      ),
    },
    {
      key: "grn_val",
      label: "GRN Value (₹)",
      headerClassName: "text-right",
      cellClassName: "text-right num",
      render: (r) => formatPrice(r.total_grn_value),
    },
    {
      key: "billed",
      label: "Billed (₹)",
      headerClassName: "text-right",
      cellClassName: "text-right num",
      render: (r) => formatPrice(r.total_billed),
    },
    {
      key: "paid",
      label: "Paid + DN (₹)",
      headerClassName: "text-right",
      cellClassName: "text-right num",
      render: (r) => formatPrice(Number(r.total_paid) + Number(r.total_debit_notes)),
    },
    {
      key: "payable",
      label: "Payable (₹)",
      headerClassName: "text-right",
      cellClassName: "text-right num",
      render: (r) => <strong>{formatPrice(r.outstanding_payable)}</strong>,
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
      key: "grni",
      label: "Unbilled GRNI",
      headerClassName: "text-right",
      cellClassName: "text-right num",
      render: (r) => (
        <span style={{ color: Number(r.unbilled_grni) > 0 ? "#1D4ED8" : "var(--text-muted)" }}>
          {formatPrice(r.unbilled_grni)}
        </span>
      ),
    },
    {
      key: "adv",
      label: "Advance (₹)",
      headerClassName: "text-right",
      cellClassName: "text-right num",
      render: (r) => formatPrice(r.unallocated_advance),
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
              r.net_balance_type === "CR"
                ? "#B91C1C"
                : r.net_balance_type === "DR"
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
          onClick={() => navigate(`/reports/supplier-ledger/${r.supplier_id}`)}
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
            <div className="kpi-label">Outstanding Payable</div>
            <div className="kpi-value num">{formatCurrency(summary.total_payable)}</div>
            <div className="kpi-sub">
              {summary.active_suppliers_with_balance} / {summary.total_suppliers} suppliers active
            </div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label">Overdue Payable</div>
            <div className="kpi-value num" style={{ color: "#B91C1C" }}>
              {formatCurrency(summary.overdue_payable)}
            </div>
            <div className="kpi-sub">As of {data?.as_of_date}</div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label">Unbilled GRNI Liability</div>
            <div className="kpi-value num" style={{ color: "#1D4ED8" }}>
              {formatCurrency(summary.total_unbilled_grni)}
            </div>
            <div className="kpi-sub">Goods received awaiting supplier bill</div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label">Supplier Advances Paid</div>
            <div className="kpi-value num">{formatCurrency(summary.total_supplier_advances)}</div>
            <div className="kpi-sub">
              Net Position: {formatCurrency(summary.net_supplier_position)}
            </div>
          </div>
        </div>
      )}

      <LedgerControlBar
        reconciliation={data?.reconciliation || []}
        title="Payables Control Account Reconciliation (2100 / 1150 / 2150)"
      />

      <div className="card">
        <div className="card-header" style={{ flexWrap: "wrap", gap: 10 }}>
          <div>
            <h2 className="card-title">Supplier Ledger Overview</h2>
            <div style={{ fontSize: "0.78rem", color: "var(--text-muted)" }}>
              GRNs, supplier bills, payments, advances, and purchase returns as of {data?.as_of_date || "today"}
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
                placeholder="Search supplier code, name, phone, GSTIN..."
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
            style={{ width: 155 }}
            value={balanceFilter}
            onChange={(e) => {
              setBalanceFilter(e.target.value);
              setPage(1);
            }}
          >
            <option value="all">All Balances</option>
            <option value="payable">Payable &gt; 0</option>
            <option value="overdue">Overdue Bills Only</option>
            <option value="unbilled_grni">Has Unbilled GRNI</option>
            <option value="advance">Has Supplier Advance</option>
            <option value="settled">Settled (Zero)</option>
          </select>
          <select
            className="select"
            style={{ width: 155 }}
            value={`${sortBy}:${sortDir}`}
            onChange={(e) => {
              const [sb, sd] = e.target.value.split(":");
              setSortBy(sb);
              setSortDir(sd);
              setPage(1);
            }}
          >
            <option value="net_balance:desc">Net Balance (High-Low)</option>
            <option value="outstanding_payable:desc">Payable (High-Low)</option>
            <option value="unbilled_grni:desc">Unbilled GRNI (High-Low)</option>
            <option value="overdue_total:desc">Overdue (High-Low)</option>
            <option value="total_billed:desc">Billed (High-Low)</option>
            <option value="name:asc">Name (A-Z)</option>
          </select>
        </div>

        <DataTable
          columns={columns}
          rows={rows}
          rowKey={(r) => r.supplier_id}
          loading={loading}
          loadingMessage="Computing supplier ledger balances, GRNI, and ageing..."
          emptyMessage="No supplier ledger accounts matched your filter."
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

