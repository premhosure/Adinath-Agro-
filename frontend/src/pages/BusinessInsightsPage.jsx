import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  Download,
  FileSpreadsheet,
  Printer,
  RefreshCw,
  Search,
  TrendingDown,
  TrendingUp,
} from "lucide-react";
import { apiDownload, apiRequest } from "../api/client";
import VerticalBarChart from "../components/insights/VerticalBarChart";
import { formatCurrency, formatPrice, formatQuantity } from "../utils/formatters";

const TABS = [
  { id: "pnl", label: "Profit & Loss" },
  { id: "sales", label: "Sales Analysis" },
  { id: "expenses", label: "Expense Analysis" },
  { id: "inventory", label: "Inventory Valuation" },
  { id: "trends", label: "Trends & Comparison" },
];

function DeltaBadge({ pct }) {
  if (pct === null || pct === undefined) {
    return <span className="badge badge-neutral">Baseline —</span>;
  }
  const num = Number(pct);
  const up = num >= 0;
  return (
    <span className={`badge ${up ? "badge-success" : "badge-danger"}`}>
      {up ? <TrendingUp size={12} /> : <TrendingDown size={12} />}
      {up ? "+" : ""}
      {num.toFixed(2)}%
    </span>
  );
}

export default function BusinessInsightsPage() {
  const [activeTab, setActiveTab] = useState("pnl");
  const [salesGranularity, setSalesGranularity] = useState("monthly");
  const [invSearch, setInvSearch] = useState("");
  const [invLowOnly, setInvLowOnly] = useState(false);

  const [fySelection, setFySelection] = useState("");
  const [fromDate, setFromDate] = useState("");
  const [toDate, setToDate] = useState("");
  const [expiryDays, setExpiryDays] = useState("30");

  const [overview, setOverview] = useState(null);
  const [loading, setLoading] = useState(true);
  const [exporting, setExporting] = useState("");
  const [error, setError] = useState("");

  const buildQueryParams = useCallback(
    (overrides = {}) => {
      const fy = overrides.fySelection !== undefined ? overrides.fySelection : fySelection;
      const fd = overrides.fromDate !== undefined ? overrides.fromDate : fromDate;
      const td = overrides.toDate !== undefined ? overrides.toDate : toDate;
      const ed = overrides.expiryDays !== undefined ? overrides.expiryDays : expiryDays;
      const available = overview?.filters?.available_fiscal_years || [];
      const matchedFy = available.find((o) => o.code === fy || o.id === fy);

      const params = { expiry_days: ed || 30 };
      if (fy && fy !== "CUSTOM") {
        if (matchedFy?.id) {
          params.fiscal_year_id = matchedFy.id;
        } else {
          params.fy_code = fy;
        }
      } else if (fd || td) {
        if (fd) params.from_date = fd;
        if (td) params.to_date = td;
      }
      return params;
    },
    [expiryDays, fromDate, fySelection, overview?.filters?.available_fiscal_years, toDate]
  );

  const loadInsights = useCallback(
    async (overrides = {}) => {
      setLoading(true);
      setError("");
      try {
        const data = await apiRequest("/api/insights/overview", {
          params: buildQueryParams(overrides),
        });
        setOverview(data);
        if (data?.filters) {
          setFromDate(data.filters.from_date);
          setToDate(data.filters.to_date);
          setFySelection(
            data.filters.fiscal_year_id || data.filters.fiscal_year_code || "CUSTOM"
          );
        }
      } catch (err) {
        setError(err.message || "Failed to load Business Insights data.");
      } finally {
        setLoading(false);
      }
    },
    [buildQueryParams]
  );

  useEffect(() => {
    loadInsights();
    // Initial load resolves active financial year server-side.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function handleFyChange(val) {
    const available = overview?.filters?.available_fiscal_years || [];
    const opt = available.find((o) => (o.id || o.code) === val || o.code === val);
    setFySelection(val);
    if (opt) {
      setFromDate(opt.start_date);
      setToDate(opt.end_date);
      loadInsights({ fySelection: val, fromDate: opt.start_date, toDate: opt.end_date });
    } else if (val === "CUSTOM") {
      loadInsights({ fySelection: "CUSTOM" });
    }
  }

  function handleDateApply() {
    setFySelection("CUSTOM");
    loadInsights({ fySelection: "CUSTOM", fromDate, toDate });
  }

  async function handleExport(kind) {
    setExporting(kind);
    setError("");
    try {
      const path = kind === "xlsx" ? "/api/insights/export/xlsx" : "/api/insights/export/pdf";
      await apiDownload(path, {
        params: buildQueryParams(),
        defaultFilename: `adinath-business-insights.${kind}`,
      });
    } catch (err) {
      setError(err.message || `Unable to export ${kind.toUpperCase()} report.`);
    } finally {
      setExporting("");
    }
  }

  const f = overview?.filters;
  const pnl = overview?.profit_and_loss;
  const sales = overview?.sales_analysis;
  const exp = overview?.expense_analysis;
  const inv = overview?.inventory_valuation;
  const trends = overview?.trends_comparison;

  const salesTimeSeries = useMemo(() => {
    if (!sales) return [];
    if (salesGranularity === "daily") return sales.daily_sales || [];
    if (salesGranularity === "weekly") return sales.weekly_sales || [];
    return sales.monthly_sales || [];
  }, [sales, salesGranularity]);

  const filteredProducts = useMemo(() => {
    const list = inv?.product_valuation || [];
    return list.filter((p) => {
      if (invLowOnly && !p.is_low_stock) return false;
      if (invSearch.trim()) {
        const term = invSearch.trim().toLowerCase();
        return (
          p.name.toLowerCase().includes(term) ||
          p.sku.toLowerCase().includes(term) ||
          p.category_name.toLowerCase().includes(term)
        );
      }
      return true;
    });
  }, [inv?.product_valuation, invLowOnly, invSearch]);

  return (
    <>
      <div className="page-header-row no-print">
        <div>
          <h1 className="page-title">Business Insights</h1>
          <div className="page-breadcrumb">Adinath Agro Service / Business Insights</div>
          <p className="page-subtitle">
            Accrual Profit &amp; Loss, sales &amp; expense analytics, WAC inventory valuation, and financial period comparisons
          </p>
        </div>

        <div className="header-actions">
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => loadInsights()}
            disabled={loading}
          >
            <RefreshCw size={15} className={loading ? "spin" : ""} /> Refresh
          </button>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => handleExport("xlsx")}
            disabled={loading || Boolean(exporting) || !overview}
          >
            <FileSpreadsheet size={15} />
            {exporting === "xlsx" ? "Exporting..." : "Export Excel"}
          </button>
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => handleExport("pdf")}
            disabled={loading || Boolean(exporting) || !overview}
          >
            <Download size={15} />
            {exporting === "pdf" ? "Exporting..." : "Export PDF"}
          </button>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => window.print()}
            disabled={loading || !overview}
          >
            <Printer size={15} /> Print
          </button>
        </div>
      </div>

      {/* Filters toolbar */}
      <div className="card no-print">
        <div className="card-body" style={{ padding: "12px 16px" }}>
          <div className="filter-bar">
            <div className="field" style={{ minWidth: 230 }}>
              <label>Financial Year</label>
              <select
                className="select"
                value={fySelection}
                onChange={(e) => handleFyChange(e.target.value)}
              >
                {(f?.available_fiscal_years || []).map((opt) => (
                  <option key={opt.id || opt.code} value={opt.id || opt.code}>
                    {opt.label}
                  </option>
                ))}
                <option value="CUSTOM">Custom Date Range</option>
              </select>
            </div>

            <div className="field" style={{ width: 155 }}>
              <label>From Date</label>
              <input
                type="date"
                className="input"
                value={fromDate}
                onChange={(e) => setFromDate(e.target.value)}
              />
            </div>

            <div className="field" style={{ width: 155 }}>
              <label>To Date</label>
              <input
                type="date"
                className="input"
                value={toDate}
                onChange={(e) => setToDate(e.target.value)}
              />
            </div>

            <div className="field" style={{ width: 145 }}>
              <label>Near-Expiry Window</label>
              <select
                className="select"
                value={expiryDays}
                onChange={(e) => {
                  const val = e.target.value;
                  setExpiryDays(val);
                  loadInsights({ expiryDays: val });
                }}
              >
                <option value="30">Within 30 days</option>
                <option value="60">Within 60 days</option>
                <option value="90">Within 90 days</option>
              </select>
            </div>

            <button
              type="button"
              className="btn btn-primary"
              onClick={handleDateApply}
              disabled={loading}
            >
              Apply Range
            </button>

            {f && (
              <div style={{ marginLeft: "auto", fontSize: "0.8rem", color: "var(--text-muted)" }}>
                Active Window: <strong>{f.from_date}</strong> to <strong>{f.to_date}</strong> ({f.period_days} days)
              </div>
            )}
          </div>
        </div>
      </div>

      {/* 5 Tabs */}
      <div className="tab-strip no-print">
        {TABS.map((t) => (
          <button
            key={t.id}
            type="button"
            className={`tab-btn${activeTab === t.id ? " active" : ""}`}
            onClick={() => setActiveTab(t.id)}
          >
            {t.label}
          </button>
        ))}
      </div>

      {error && (
        <div className="alert alert-error">
          <AlertCircle size={16} />
          <span>{error}</span>
        </div>
      )}

      {loading && !overview ? (
        <div className="card">
          <div className="empty-state">Loading Business Insights from PostgreSQL...</div>
        </div>
      ) : (
        overview && (
          <div className="printable-invoice-area" style={{ display: "flex", flexDirection: "column", gap: 16 }}>
            <div className="print-only" style={{ borderBottom: "2px solid #123B63", paddingBottom: 10, marginBottom: 8 }}>
              <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
                <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                  <img src="/adinath-logo.webp" alt="Adinath Agro Service" style={{ height: 42 }} />
                  <div>
                    <strong style={{ fontSize: "1.1rem", color: "#123B63" }}>ADINATH AGRO SERVICE</strong>
                    <div style={{ fontSize: "0.78rem", color: "#475569" }}>
                      Business Insights — {TABS.find((t) => t.id === activeTab)?.label}
                    </div>
                  </div>
                </div>
                <div style={{ fontSize: "0.78rem", textAlign: "right", color: "#475569" }}>
                  <div>Period: {f?.from_date} to {f?.to_date}</div>
                  <div>{f?.fiscal_year_label}</div>
                </div>
              </div>
            </div>

            {/* ================= TAB 1: PROFIT & LOSS ================= */}
            {activeTab === "pnl" && pnl && (
              <>
                <section className="kpi-grid" style={{ gridTemplateColumns: "repeat(4, minmax(0, 1fr))" }}>
                  <div className="kpi-card">
                    <div className="kpi-label">Gross Sales Revenue</div>
                    <div className="kpi-value num">{formatCurrency(pnl.gross_sales_revenue)}</div>
                    <div className="kpi-sub">Posted invoices (excl. GST &amp; drafts)</div>
                  </div>
                  <div className="kpi-card">
                    <div className="kpi-label">Sales Returns</div>
                    <div className="kpi-value num" style={{ color: Number(pnl.sales_returns) > 0 ? "#b91c1c" : "inherit" }}>
                      {formatCurrency(pnl.sales_returns)}
                    </div>
                    <div className="kpi-sub">Posted credit notes / GL 4110</div>
                  </div>
                  <div className="kpi-card">
                    <div className="kpi-label">Net Revenue</div>
                    <div className="kpi-value num">{formatCurrency(pnl.net_revenue)}</div>
                    <div className="kpi-sub">Gross sales less returns</div>
                  </div>
                  <div className="kpi-card">
                    <div className="kpi-label">Cost of Goods Sold (COGS)</div>
                    <div className="kpi-value num">{formatCurrency(pnl.cost_of_goods_sold)}</div>
                    <div className="kpi-sub">Net GL 5100 from deliveries &amp; returns</div>
                  </div>
                </section>

                <section className="kpi-grid" style={{ gridTemplateColumns: "repeat(3, minmax(0, 1fr))" }}>
                  <div className="kpi-card">
                    <div className="kpi-label">Gross Profit</div>
                    <div
                      className="kpi-value num"
                      style={{ color: Number(pnl.gross_profit) >= 0 ? "#166534" : "#b91c1c" }}
                    >
                      {formatCurrency(pnl.gross_profit)}
                    </div>
                    <div className="kpi-sub">Gross Margin: {Number(pnl.gross_margin_pct).toFixed(2)}%</div>
                  </div>
                  <div className="kpi-card">
                    <div className="kpi-label">Operating Expenses</div>
                    <div className="kpi-value num">{formatCurrency(pnl.operating_expenses)}</div>
                    <div className="kpi-sub">Accrued posted expenses (excl. COGS)</div>
                  </div>
                  <div className="kpi-card">
                    <div className="kpi-label">Net Profit</div>
                    <div
                      className="kpi-value num"
                      style={{ color: Number(pnl.net_profit) >= 0 ? "#166534" : "#b91c1c" }}
                    >
                      {formatCurrency(pnl.net_profit)}
                    </div>
                    <div className="kpi-sub">
                      Net Margin: {Number(pnl.net_margin_pct).toFixed(2)}% · Out GST: {formatCurrency(pnl.output_gst_collected)}
                    </div>
                  </div>
                </section>

                <div className="dashboard-bottom-grid">
                  <div className="card">
                    <div className="card-header">
                      <h2 className="card-title">Accrual Profit &amp; Loss Breakdown</h2>
                      <span style={{ fontSize: "0.75rem", color: "var(--text-muted)" }}>
                        Excluded: {pnl.excluded_draft_count} draft · {pnl.excluded_reversed_count} reversed
                      </span>
                    </div>
                    <div className="card-body">
                      <VerticalBarChart
                        data={[
                          { label: "Gross Sales", amount: Number(pnl.gross_sales_revenue) },
                          { label: "Returns", amount: Number(pnl.sales_returns) },
                          { label: "Net Revenue", amount: Number(pnl.net_revenue) },
                          { label: "COGS", amount: Number(pnl.cost_of_goods_sold) },
                          { label: "Gross Profit", amount: Number(pnl.gross_profit) },
                          { label: "Expenses", amount: Number(pnl.operating_expenses) },
                          { label: "Net Profit", amount: Number(pnl.net_profit) },
                        ]}
                        series={[{ key: "amount", label: "Amount (₹)", color: "#2867A5" }]}
                      />
                    </div>
                  </div>

                  <div className="card">
                    <div className="card-header">
                      <h2 className="card-title">Profit &amp; Loss Schedule</h2>
                    </div>
                    <div className="table-wrap">
                      <table className="erp-table">
                        <thead>
                          <tr>
                            <th>Code</th>
                            <th>Line Item</th>
                            <th className="text-right">Amount (₹)</th>
                          </tr>
                        </thead>
                        <tbody>
                          {!pnl.ledger_rows.length ? (
                            <tr>
                              <td colSpan={3} className="empty-state">
                                No posted financial transactions in selected period.
                              </td>
                            </tr>
                          ) : (
                            pnl.ledger_rows.map((lr, i) => (
                              <tr key={`${lr.account_code}-${i}`}>
                                <td className="num">{lr.account_code}</td>
                                <td>
                                  <div>{lr.label}</div>
                                  <div style={{ fontSize: "0.71rem", color: "var(--text-muted)" }}>
                                    {lr.section}
                                  </div>
                                </td>
                                <td className="text-right num">
                                  <strong>{formatPrice(lr.amount)}</strong>
                                </td>
                              </tr>
                            ))
                          )}
                          <tr style={{ background: "var(--bg-subtle)" }}>
                            <td colSpan={2}>
                              <strong>Net Profit (Gross Profit − Operating Expenses)</strong>
                            </td>
                            <td className="text-right num">
                              <strong style={{ color: Number(pnl.net_profit) >= 0 ? "#166534" : "#b91c1c" }}>
                                {formatCurrency(pnl.net_profit)}
                              </strong>
                            </td>
                          </tr>
                        </tbody>
                      </table>
                    </div>
                  </div>
                </div>
              </>
            )}

            {/* ================= TAB 2: SALES ANALYSIS ================= */}
            {activeTab === "sales" && sales && (
              <>
                <section className="kpi-grid" style={{ gridTemplateColumns: "repeat(4, minmax(0, 1fr))" }}>
                  <div className="kpi-card">
                    <div className="kpi-label">Gross Sales (Excl. GST)</div>
                    <div className="kpi-value num">{formatCurrency(sales.gross_sales_revenue)}</div>
                    <div className="kpi-sub">{sales.posted_invoice_count} posted invoices</div>
                  </div>
                  <div className="kpi-card">
                    <div className="kpi-label">Sales Return Value</div>
                    <div className="kpi-value num">{formatCurrency(sales.sales_return_taxable_value)}</div>
                    <div className="kpi-sub">
                      {sales.sales_return_count} returns (Gross Credit: {formatCurrency(sales.sales_return_gross_value)})
                    </div>
                  </div>
                  <div className="kpi-card">
                    <div className="kpi-label">Net Sales Revenue</div>
                    <div className="kpi-value num" style={{ color: "var(--brand-primary)" }}>
                      {formatCurrency(sales.net_sales_revenue)}
                    </div>
                    <div className="kpi-sub">Total GST Billed: {formatCurrency(sales.total_gst_collected)}</div>
                  </div>
                  <div className="kpi-card">
                    <div className="kpi-label">Confirmed Collections</div>
                    <div className="kpi-value num">{formatCurrency(sales.total_collections)}</div>
                    <div className="kpi-sub">Confirmed Cash, UPI, Bank &amp; Cheque receipts</div>
                  </div>
                </section>

                <div className="dashboard-bottom-grid">
                  <div className="card">
                    <div className="card-header">
                      <h2 className="card-title">Sales by Period ({salesGranularity})</h2>
                      <div className="tab-strip" style={{ padding: 2 }}>
                        {["daily", "weekly", "monthly"].map((g) => (
                          <button
                            key={g}
                            type="button"
                            className={`tab-btn${salesGranularity === g ? " active" : ""}`}
                            style={{ padding: "4px 10px", fontSize: "0.76rem", textTransform: "capitalize" }}
                            onClick={() => setSalesGranularity(g)}
                          >
                            {g}
                          </button>
                        ))}
                      </div>
                    </div>
                    <div className="card-body">
                      <VerticalBarChart
                        data={salesTimeSeries}
                        series={[
                          { key: "gross_revenue", label: "Gross Sales", color: "#2867A5" },
                          { key: "return_value", label: "Returns", color: "#DC2626" },
                        ]}
                      />
                    </div>
                  </div>

                  <div className="card">
                    <div className="card-header">
                      <h2 className="card-title">Top 10 Selling Products</h2>
                    </div>
                    <div className="card-body">
                      <VerticalBarChart
                        data={sales.top_selling_products}
                        series={[{ key: "taxable_revenue", label: "Taxable Sales", color: "#123B63" }]}
                        emptyMessage="No posted product sales in selected period."
                      />
                    </div>
                  </div>
                </div>

                <div className="card">
                  <div className="card-header">
                    <h2 className="card-title">Sales by Product</h2>
                  </div>
                  <div className="table-wrap">
                    <table className="erp-table">
                      <thead>
                        <tr>
                          <th>SKU</th>
                          <th>Product</th>
                          <th>Category</th>
                          <th className="text-right">Qty Sold</th>
                          <th className="text-right">Taxable Sales (₹)</th>
                          <th className="text-right">Returns (₹)</th>
                          <th className="text-right">Net Revenue (₹)</th>
                        </tr>
                      </thead>
                      <tbody>
                        {!sales.sales_by_product.length ? (
                          <tr>
                            <td colSpan={7} className="empty-state">
                              No posted product sales in this period.
                            </td>
                          </tr>
                        ) : (
                          sales.sales_by_product.map((p) => (
                            <tr key={p.product_id}>
                              <td className="num">{p.sku}</td>
                              <td><strong>{p.name}</strong></td>
                              <td>{p.category_name}</td>
                              <td className="text-right num">
                                {formatQuantity(p.qty_sold)} {p.uom}
                              </td>
                              <td className="text-right num">{formatPrice(p.taxable_revenue)}</td>
                              <td className="text-right num">{formatPrice(p.return_value)}</td>
                              <td className="text-right num"><strong>{formatPrice(p.net_revenue)}</strong></td>
                            </tr>
                          ))
                        )}
                      </tbody>
                    </table>
                  </div>
                </div>

                <div className="dashboard-bottom-grid">
                  <div className="card">
                    <div className="card-header">
                      <h2 className="card-title">Sales by Category</h2>
                    </div>
                    <div className="table-wrap">
                      <table className="erp-table">
                        <thead>
                          <tr>
                            <th>Category</th>
                            <th className="text-right">Qty</th>
                            <th className="text-right">Taxable Sales (₹)</th>
                            <th className="text-right">Share</th>
                          </tr>
                        </thead>
                        <tbody>
                          {!sales.sales_by_category.length ? (
                            <tr>
                              <td colSpan={4} className="empty-state">No category sales yet.</td>
                            </tr>
                          ) : (
                            sales.sales_by_category.map((c) => (
                              <tr key={c.category_name}>
                                <td><strong>{c.category_name}</strong></td>
                                <td className="text-right num">{formatQuantity(c.qty_sold)}</td>
                                <td className="text-right num">{formatPrice(c.taxable_revenue)}</td>
                                <td className="text-right num">{Number(c.share_pct).toFixed(1)}%</td>
                              </tr>
                            ))
                          )}
                        </tbody>
                      </table>
                    </div>
                  </div>

                  <div className="card">
                    <div className="card-header">
                      <h2 className="card-title">Collection Payment-Method Breakdown</h2>
                    </div>
                    <div className="table-wrap">
                      <table className="erp-table">
                        <thead>
                          <tr>
                            <th>Method</th>
                            <th className="text-right">Receipts</th>
                            <th className="text-right">Collected (₹)</th>
                            <th className="text-right">Share</th>
                          </tr>
                        </thead>
                        <tbody>
                          {!sales.payment_method_breakdown.length ? (
                            <tr>
                              <td colSpan={4} className="empty-state">No confirmed customer receipts in period.</td>
                            </tr>
                          ) : (
                            sales.payment_method_breakdown.map((pm) => (
                              <tr key={pm.payment_mode}>
                                <td><strong>{pm.payment_mode}</strong></td>
                                <td className="text-right num">{pm.transaction_count}</td>
                                <td className="text-right num">{formatPrice(pm.total_amount)}</td>
                                <td className="text-right num">{Number(pm.share_pct).toFixed(1)}%</td>
                              </tr>
                            ))
                          )}
                        </tbody>
                      </table>
                    </div>
                  </div>
                </div>

                <div className="card">
                  <div className="card-header">
                    <h2 className="card-title">Sales by Customer</h2>
                  </div>
                  <div className="table-wrap">
                    <table className="erp-table">
                      <thead>
                        <tr>
                          <th>Customer</th>
                          <th className="text-right">Invoices</th>
                          <th className="text-right">Taxable Revenue (₹)</th>
                          <th className="text-right">Gross Billed (₹)</th>
                          <th className="text-right">Received (₹)</th>
                          <th className="text-right">Outstanding (₹)</th>
                        </tr>
                      </thead>
                      <tbody>
                        {!sales.sales_by_customer.length ? (
                          <tr>
                            <td colSpan={6} className="empty-state">No customer invoices posted in selected period.</td>
                          </tr>
                        ) : (
                          sales.sales_by_customer.map((c) => (
                            <tr key={c.customer_id}>
                              <td><strong>{c.customer_name}</strong></td>
                              <td className="text-right num">{c.invoice_count}</td>
                              <td className="text-right num">{formatPrice(c.taxable_revenue)}</td>
                              <td className="text-right num">{formatPrice(c.gross_total)}</td>
                              <td className="text-right num">{formatPrice(c.amount_received)}</td>
                              <td className="text-right num">{formatPrice(c.outstanding_amount)}</td>
                            </tr>
                          ))
                        )}
                      </tbody>
                    </table>
                  </div>
                </div>
              </>
            )}

            {/* ================= TAB 3: EXPENSE ANALYSIS ================= */}
            {activeTab === "expenses" && exp && (
              <>
                <section className="kpi-grid" style={{ gridTemplateColumns: "repeat(4, minmax(0, 1fr))" }}>
                  <div className="kpi-card">
                    <div className="kpi-label">Total Operating Expenses</div>
                    <div className="kpi-value num">{formatCurrency(exp.total_expenses)}</div>
                    <div className="kpi-sub">
                      {exp.posted_expense_count} posted vouchers (GL net: {formatCurrency(exp.gl_operating_expenses)})
                    </div>
                  </div>
                  <div className="kpi-card">
                    <div className="kpi-label">Paid Expenses</div>
                    <div className="kpi-value num" style={{ color: "#166534" }}>
                      {formatCurrency(exp.paid_amount)}
                    </div>
                    <div className="kpi-sub">Settled against posted vouchers</div>
                  </div>
                  <div className="kpi-card">
                    <div className="kpi-label">Outstanding Payable</div>
                    <div
                      className="kpi-value num"
                      style={{ color: Number(exp.outstanding_amount) > 0 ? "#b91c1c" : "inherit" }}
                    >
                      {formatCurrency(exp.outstanding_amount)}
                    </div>
                    <div className="kpi-sub">Unpaid / Partial voucher balances</div>
                  </div>
                  <div className="kpi-card">
                    <div className="kpi-label">Eligible Input GST ITC</div>
                    <div className="kpi-value num">{formatCurrency(exp.itc_eligible_gst)}</div>
                    <div className="kpi-sub">Non-ITC expensed GST: {formatCurrency(exp.non_itc_gst)}</div>
                  </div>
                </section>

                <div className="dashboard-bottom-grid">
                  <div className="card">
                    <div className="card-header">
                      <h2 className="card-title">Monthly Expense Trends</h2>
                    </div>
                    <div className="card-body">
                      <VerticalBarChart
                        data={exp.monthly_expense_trends}
                        series={[
                          { key: "total_amount", label: "Total Expense", color: "#2867A5" },
                          { key: "paid_amount", label: "Paid", color: "#16A34A" },
                        ]}
                        emptyMessage="No posted expenses recorded in selected period."
                      />
                    </div>
                  </div>

                  <div className="card">
                    <div className="card-header">
                      <h2 className="card-title">Top Expense Categories</h2>
                    </div>
                    <div className="card-body">
                      <VerticalBarChart
                        data={exp.top_expense_categories}
                        labelKey="category_name"
                        series={[{ key: "total_amount", label: "Expense Total", color: "#123B63" }]}
                        emptyMessage="No posted expense categories in selected period."
                      />
                    </div>
                  </div>
                </div>

                <div className="dashboard-bottom-grid">
                  <div className="card">
                    <div className="card-header">
                      <h2 className="card-title">Category-wise Expenses</h2>
                    </div>
                    <div className="table-wrap">
                      <table className="erp-table">
                        <thead>
                          <tr>
                            <th>Category</th>
                            <th className="text-right">Count</th>
                            <th className="text-right">Total (₹)</th>
                            <th className="text-right">Paid (₹)</th>
                            <th className="text-right">Open (₹)</th>
                            <th className="text-right">Share</th>
                          </tr>
                        </thead>
                        <tbody>
                          {!exp.category_wise_expenses.length ? (
                            <tr>
                              <td colSpan={6} className="empty-state">No posted expenses in period.</td>
                            </tr>
                          ) : (
                            exp.category_wise_expenses.map((c) => (
                              <tr key={c.category_id}>
                                <td>
                                  <strong>{c.category_name}</strong>
                                  <div style={{ fontSize: "0.71rem", color: "var(--text-muted)" }}>
                                    GL {c.account_code}
                                  </div>
                                </td>
                                <td className="text-right num">{c.expense_count}</td>
                                <td className="text-right num"><strong>{formatPrice(c.total_amount)}</strong></td>
                                <td className="text-right num">{formatPrice(c.paid_amount)}</td>
                                <td className="text-right num">{formatPrice(c.outstanding_amount)}</td>
                                <td className="text-right num">{Number(c.share_pct).toFixed(1)}%</td>
                              </tr>
                            ))
                          )}
                        </tbody>
                      </table>
                    </div>
                  </div>

                  <div className="card">
                    <div className="card-header">
                      <h2 className="card-title">Expense Payment-Method Breakdown</h2>
                    </div>
                    <div className="table-wrap">
                      <table className="erp-table">
                        <thead>
                          <tr>
                            <th>Payment Method</th>
                            <th className="text-right">Payments</th>
                            <th className="text-right">Amount Paid (₹)</th>
                            <th className="text-right">Share</th>
                          </tr>
                        </thead>
                        <tbody>
                          {!exp.payment_method_breakdown.length ? (
                            <tr>
                              <td colSpan={4} className="empty-state">No posted expense payments in period.</td>
                            </tr>
                          ) : (
                            exp.payment_method_breakdown.map((pm) => (
                              <tr key={pm.payment_mode}>
                                <td><strong>{pm.payment_mode}</strong></td>
                                <td className="text-right num">{pm.transaction_count}</td>
                                <td className="text-right num">{formatPrice(pm.total_amount)}</td>
                                <td className="text-right num">{Number(pm.share_pct).toFixed(1)}%</td>
                              </tr>
                            ))
                          )}
                        </tbody>
                      </table>
                    </div>
                  </div>
                </div>
              </>
            )}

            {/* ================= TAB 4: INVENTORY VALUATION ================= */}
            {activeTab === "inventory" && inv && (
              <>
                <section className="kpi-grid" style={{ gridTemplateColumns: "repeat(4, minmax(0, 1fr))" }}>
                  <div className="kpi-card">
                    <div className="kpi-label">Total Stock Quantity</div>
                    <div className="kpi-value num">{formatQuantity(inv.total_stock_qty)}</div>
                    <div className="kpi-sub">
                      {inv.total_active_goods} active goods · Quarantined: {formatQuantity(inv.total_quarantined_qty)}
                    </div>
                  </div>
                  <div className="kpi-card">
                    <div className="kpi-label">Total Stock Value (WAC)</div>
                    <div className="kpi-value num" style={{ color: "var(--brand-primary)" }}>
                      {formatCurrency(inv.total_stock_value)}
                    </div>
                    <div className="kpi-sub">Valued strictly at Weighted Average Cost</div>
                  </div>
                  <div className="kpi-card">
                    <div className="kpi-label">Low-Stock Products</div>
                    <div className="kpi-value num" style={{ color: inv.low_stock_count > 0 ? "#b45309" : "inherit" }}>
                      {inv.low_stock_count}
                    </div>
                    <div className="kpi-sub">At or below minimum stock level</div>
                  </div>
                  <div className="kpi-card">
                    <div className="kpi-label">Batch Expiry Alerts</div>
                    <div
                      className="kpi-value num"
                      style={{ color: inv.expired_batch_count > 0 ? "#b91c1c" : "inherit" }}
                    >
                      {inv.expired_batch_count + inv.near_expiry_batch_count}
                    </div>
                    <div className="kpi-sub">
                      {inv.expired_batch_count} expired · {inv.near_expiry_batch_count} near-expiry ({expiryDays}d)
                    </div>
                  </div>
                </section>

                <div className="dashboard-bottom-grid">
                  <div className="card">
                    <div className="card-header">
                      <h2 className="card-title">Category-wise Stock Valuation (WAC)</h2>
                    </div>
                    <div className="card-body">
                      <VerticalBarChart
                        data={inv.category_valuation}
                        labelKey="category_name"
                        series={[{ key: "total_value", label: "WAC Valuation", color: "#2867A5" }]}
                        emptyMessage="No active inventory categories found."
                      />
                    </div>
                  </div>

                  <div className="card">
                    <div className="card-header">
                      <h2 className="card-title">Category Valuation Summary</h2>
                    </div>
                    <div className="table-wrap">
                      <table className="erp-table">
                        <thead>
                          <tr>
                            <th>Category</th>
                            <th className="text-right">Products</th>
                            <th className="text-right">Total Qty</th>
                            <th className="text-right">WAC Value (₹)</th>
                            <th className="text-right">Share</th>
                          </tr>
                        </thead>
                        <tbody>
                          {!inv.category_valuation.length ? (
                            <tr>
                              <td colSpan={5} className="empty-state">No inventory categories available.</td>
                            </tr>
                          ) : (
                            inv.category_valuation.map((c) => (
                              <tr key={c.category_name}>
                                <td><strong>{c.category_name}</strong></td>
                                <td className="text-right num">{c.product_count}</td>
                                <td className="text-right num">{formatQuantity(c.total_qty)}</td>
                                <td className="text-right num"><strong>{formatPrice(c.total_value)}</strong></td>
                                <td className="text-right num">{Number(c.share_pct).toFixed(1)}%</td>
                              </tr>
                            ))
                          )}
                        </tbody>
                      </table>
                    </div>
                  </div>
                </div>

                <div className="card">
                  <div className="card-header">
                    <h2 className="card-title">Product-wise Stock Valuation (WAC)</h2>
                    <div className="toolbar-group no-print">
                      <label className="checkbox-label">
                        <input
                          type="checkbox"
                          checked={invLowOnly}
                          onChange={(e) => setInvLowOnly(e.target.checked)}
                        />
                        <span>Low Stock Only</span>
                      </label>
                      <div className="input-icon-wrap" style={{ minWidth: 210 }}>
                        <Search size={14} className="input-icon-left" />
                        <input
                          className="input input-with-icon"
                          placeholder="Search SKU, product, category..."
                          value={invSearch}
                          onChange={(e) => setInvSearch(e.target.value)}
                        />
                      </div>
                    </div>
                  </div>
                  <div className="table-wrap">
                    <table className="erp-table">
                      <thead>
                        <tr>
                          <th>SKU</th>
                          <th>Product</th>
                          <th>Category</th>
                          <th className="text-right">On Hand</th>
                          <th className="text-right">WAC Rate (₹)</th>
                          <th className="text-right">Stock Value (₹)</th>
                          <th className="text-right">Min Stock</th>
                          <th>Status</th>
                        </tr>
                      </thead>
                      <tbody>
                        {!filteredProducts.length ? (
                          <tr>
                            <td colSpan={8} className="empty-state">No inventory items match the filter.</td>
                          </tr>
                        ) : (
                          filteredProducts.map((p) => (
                            <tr key={p.product_id}>
                              <td className="num">{p.sku}</td>
                              <td><strong>{p.name}</strong></td>
                              <td>{p.category_name}</td>
                              <td className="text-right num">
                                {formatQuantity(p.quantity_on_hand)} {p.base_uom}
                              </td>
                              <td className="text-right num">{formatPrice(p.weighted_avg_cost)}</td>
                              <td className="text-right num"><strong>{formatPrice(p.stock_value)}</strong></td>
                              <td className="text-right num">{formatQuantity(p.min_stock_level)}</td>
                              <td>
                                <span className={`badge ${p.is_low_stock ? "badge-warn" : "badge-success"}`}>
                                  {p.is_low_stock ? "LOW STOCK" : "IN STOCK"}
                                </span>
                              </td>
                            </tr>
                          ))
                        )}
                      </tbody>
                    </table>
                  </div>
                </div>

                <div className="dashboard-bottom-grid">
                  <div className="card">
                    <div className="card-header">
                      <h2 className="card-title">Low-Stock Products ({inv.low_stock_count})</h2>
                    </div>
                    <div className="table-wrap">
                      <table className="erp-table">
                        <thead>
                          <tr>
                            <th>Product</th>
                            <th className="text-right">On Hand</th>
                            <th className="text-right">Min Level</th>
                            <th className="text-right">WAC Value (₹)</th>
                          </tr>
                        </thead>
                        <tbody>
                          {!inv.low_stock_products.length ? (
                            <tr>
                              <td colSpan={4} className="empty-state">All active goods are above minimum stock levels.</td>
                            </tr>
                          ) : (
                            inv.low_stock_products.map((p) => (
                              <tr key={p.product_id}>
                                <td>
                                  <strong>{p.name}</strong>
                                  <div style={{ fontSize: "0.71rem", color: "var(--text-muted)" }}>{p.sku}</div>
                                </td>
                                <td className="text-right num" style={{ color: "#b91c1c" }}>
                                  {formatQuantity(p.quantity_on_hand)} {p.base_uom}
                                </td>
                                <td className="text-right num">{formatQuantity(p.min_stock_level)}</td>
                                <td className="text-right num">{formatPrice(p.stock_value)}</td>
                              </tr>
                            ))
                          )}
                        </tbody>
                      </table>
                    </div>
                  </div>

                  <div className="card">
                    <div className="card-header">
                      <h2 className="card-title">Near-Expiry &amp; Expired Batches ({inv.expiry_batches.length})</h2>
                    </div>
                    <div className="table-wrap">
                      <table className="erp-table">
                        <thead>
                          <tr>
                            <th>Product / Batch</th>
                            <th>Expiry</th>
                            <th>Status</th>
                            <th className="text-right">Qty</th>
                            <th className="text-right">Value (₹)</th>
                          </tr>
                        </thead>
                        <tbody>
                          {!inv.expiry_batches.length ? (
                            <tr>
                              <td colSpan={5} className="empty-state">
                                No expired or near-expiry batches within {expiryDays} days.
                              </td>
                            </tr>
                          ) : (
                            inv.expiry_batches.map((b) => (
                              <tr key={b.batch_id}>
                                <td>
                                  <strong>{b.product_name}</strong>
                                  <div style={{ fontSize: "0.71rem", color: "var(--text-muted)" }}>
                                    Batch: {b.batch_number}
                                  </div>
                                </td>
                                <td className="num">
                                  <div>{b.expiry_date}</div>
                                  <div style={{ fontSize: "0.71rem", color: "var(--text-muted)" }}>
                                    {b.days_to_expiry < 0 ? `${Math.abs(b.days_to_expiry)}d ago` : `${b.days_to_expiry}d left`}
                                  </div>
                                </td>
                                <td>
                                  <span className={`badge ${b.expiry_status === "EXPIRED" ? "badge-danger" : "badge-warn"}`}>
                                    {b.expiry_status}
                                  </span>
                                </td>
                                <td className="text-right num">
                                  {formatQuantity(b.quantity_on_hand)} {b.base_uom}
                                </td>
                                <td className="text-right num">{formatPrice(b.stock_value)}</td>
                              </tr>
                            ))
                          )}
                        </tbody>
                      </table>
                    </div>
                  </div>
                </div>
              </>
            )}

            {/* ================= TAB 5: TRENDS & COMPARISON ================= */}
            {activeTab === "trends" && trends && (
              <>
                <section className="kpi-grid" style={{ gridTemplateColumns: "repeat(4, minmax(0, 1fr))" }}>
                  <div className="kpi-card">
                    <div className="kpi-label">Net Revenue (vs Previous)</div>
                    <div className="kpi-value num">{formatCurrency(trends.period_comparison.current.net_revenue)}</div>
                    <div className="kpi-sub" style={{ display: "flex", alignItems: "center", gap: 8 }}>
                      <span>Prev: {formatCurrency(trends.period_comparison.previous.net_revenue)}</span>
                      <DeltaBadge pct={trends.period_comparison.revenue_change_pct} />
                    </div>
                  </div>
                  <div className="kpi-card">
                    <div className="kpi-label">Operating Expenses (vs Previous)</div>
                    <div className="kpi-value num">{formatCurrency(trends.period_comparison.current.operating_expenses)}</div>
                    <div className="kpi-sub" style={{ display: "flex", alignItems: "center", gap: 8 }}>
                      <span>Prev: {formatCurrency(trends.period_comparison.previous.operating_expenses)}</span>
                      <DeltaBadge pct={trends.period_comparison.expense_change_pct} />
                    </div>
                  </div>
                  <div className="kpi-card">
                    <div className="kpi-label">Gross Profit (vs Previous)</div>
                    <div className="kpi-value num">{formatCurrency(trends.period_comparison.current.gross_profit)}</div>
                    <div className="kpi-sub" style={{ display: "flex", alignItems: "center", gap: 8 }}>
                      <span>Prev: {formatCurrency(trends.period_comparison.previous.gross_profit)}</span>
                      <DeltaBadge pct={trends.period_comparison.gross_profit_change_pct} />
                    </div>
                  </div>
                  <div className="kpi-card">
                    <div className="kpi-label">Net Profit (vs Previous)</div>
                    <div
                      className="kpi-value num"
                      style={{
                        color: Number(trends.period_comparison.current.net_profit) >= 0 ? "#166534" : "#b91c1c",
                      }}
                    >
                      {formatCurrency(trends.period_comparison.current.net_profit)}
                    </div>
                    <div className="kpi-sub" style={{ display: "flex", alignItems: "center", gap: 8 }}>
                      <span>Prev: {formatCurrency(trends.period_comparison.previous.net_profit)}</span>
                      <DeltaBadge pct={trends.period_comparison.net_profit_change_pct} />
                    </div>
                  </div>
                </section>

                <div className="dashboard-bottom-grid">
                  <div className="card">
                    <div className="card-header">
                      <h2 className="card-title">Month-on-Month Sales vs Operating Expenses</h2>
                    </div>
                    <div className="card-body">
                      <VerticalBarChart
                        data={trends.monthly_series}
                        series={[
                          { key: "net_revenue", label: "Net Sales", color: "#2867A5" },
                          { key: "operating_expenses", label: "Expenses", color: "#D97706" },
                        ]}
                      />
                    </div>
                  </div>

                  <div className="card">
                    <div className="card-header">
                      <h2 className="card-title">Gross Profit &amp; Net Profit Trends</h2>
                    </div>
                    <div className="card-body">
                      <VerticalBarChart
                        data={trends.monthly_series}
                        series={[
                          { key: "gross_profit", label: "Gross Profit", color: "#123B63" },
                          { key: "net_profit", label: "Net Profit", color: "#16A34A" },
                        ]}
                      />
                    </div>
                  </div>
                </div>

                <div className="dashboard-bottom-grid">
                  <div className="card">
                    <div className="card-header">
                      <h2 className="card-title">Current vs Previous Period Comparison</h2>
                    </div>
                    <div className="card-body">
                      <VerticalBarChart
                        data={[
                          {
                            label: "Net Revenue",
                            current: Number(trends.period_comparison.current.net_revenue),
                            previous: Number(trends.period_comparison.previous.net_revenue),
                          },
                          {
                            label: "Gross Profit",
                            current: Number(trends.period_comparison.current.gross_profit),
                            previous: Number(trends.period_comparison.previous.gross_profit),
                          },
                          {
                            label: "Expenses",
                            current: Number(trends.period_comparison.current.operating_expenses),
                            previous: Number(trends.period_comparison.previous.operating_expenses),
                          },
                          {
                            label: "Net Profit",
                            current: Number(trends.period_comparison.current.net_profit),
                            previous: Number(trends.period_comparison.previous.net_profit),
                          },
                        ]}
                        series={[
                          { key: "current", label: trends.period_comparison.current.label, color: "#2867A5" },
                          { key: "previous", label: trends.period_comparison.previous.label, color: "#94A3B8" },
                        ]}
                      />
                    </div>
                  </div>

                  <div className="card">
                    <div className="card-header">
                      <h2 className="card-title">Period Summary Comparison Table</h2>
                    </div>
                    <div className="table-wrap">
                      <table className="erp-table">
                        <thead>
                          <tr>
                            <th>Metric</th>
                            <th className="text-right">Current (₹)</th>
                            <th className="text-right">Previous (₹)</th>
                          </tr>
                        </thead>
                        <tbody>
                          <tr>
                            <td>Gross Sales Revenue</td>
                            <td className="text-right num">{formatPrice(trends.period_comparison.current.gross_sales_revenue)}</td>
                            <td className="text-right num">{formatPrice(trends.period_comparison.previous.gross_sales_revenue)}</td>
                          </tr>
                          <tr>
                            <td>Sales Returns</td>
                            <td className="text-right num">{formatPrice(trends.period_comparison.current.sales_returns)}</td>
                            <td className="text-right num">{formatPrice(trends.period_comparison.previous.sales_returns)}</td>
                          </tr>
                          <tr>
                            <td><strong>Net Revenue</strong></td>
                            <td className="text-right num"><strong>{formatPrice(trends.period_comparison.current.net_revenue)}</strong></td>
                            <td className="text-right num">{formatPrice(trends.period_comparison.previous.net_revenue)}</td>
                          </tr>
                          <tr>
                            <td>Cost of Goods Sold</td>
                            <td className="text-right num">{formatPrice(trends.period_comparison.current.cost_of_goods_sold)}</td>
                            <td className="text-right num">{formatPrice(trends.period_comparison.previous.cost_of_goods_sold)}</td>
                          </tr>
                          <tr>
                            <td><strong>Gross Profit</strong></td>
                            <td className="text-right num"><strong>{formatPrice(trends.period_comparison.current.gross_profit)}</strong></td>
                            <td className="text-right num">{formatPrice(trends.period_comparison.previous.gross_profit)}</td>
                          </tr>
                          <tr>
                            <td>Operating Expenses</td>
                            <td className="text-right num">{formatPrice(trends.period_comparison.current.operating_expenses)}</td>
                            <td className="text-right num">{formatPrice(trends.period_comparison.previous.operating_expenses)}</td>
                          </tr>
                          <tr style={{ background: "var(--bg-subtle)" }}>
                            <td><strong>Net Profit</strong></td>
                            <td className="text-right num"><strong>{formatPrice(trends.period_comparison.current.net_profit)}</strong></td>
                            <td className="text-right num"><strong>{formatPrice(trends.period_comparison.previous.net_profit)}</strong></td>
                          </tr>
                        </tbody>
                      </table>
                    </div>
                  </div>
                </div>

                <div className="card">
                  <div className="card-header">
                    <h2 className="card-title">Month-on-Month Financial Matrix</h2>
                  </div>
                  <div className="table-wrap">
                    <table className="erp-table">
                      <thead>
                        <tr>
                          <th>Month</th>
                          <th className="text-right">Gross Sales (₹)</th>
                          <th className="text-right">Returns (₹)</th>
                          <th className="text-right">Net Revenue (₹)</th>
                          <th className="text-right">COGS (₹)</th>
                          <th className="text-right">Gross Profit (₹)</th>
                          <th className="text-right">Expenses (₹)</th>
                          <th className="text-right">Net Profit (₹)</th>
                        </tr>
                      </thead>
                      <tbody>
                        {trends.monthly_series.map((m) => (
                          <tr key={m.month_key}>
                            <td><strong>{m.label}</strong></td>
                            <td className="text-right num">{formatPrice(m.gross_sales)}</td>
                            <td className="text-right num">{formatPrice(m.sales_returns)}</td>
                            <td className="text-right num">{formatPrice(m.net_revenue)}</td>
                            <td className="text-right num">{formatPrice(m.cogs)}</td>
                            <td className="text-right num">{formatPrice(m.gross_profit)}</td>
                            <td className="text-right num">{formatPrice(m.operating_expenses)}</td>
                            <td className="text-right num">
                              <strong style={{ color: Number(m.net_profit) >= 0 ? "#166534" : "#b91c1c" }}>
                                {formatPrice(m.net_profit)}
                              </strong>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              </>
            )}
          </div>
        )
      )}
    </>
  );
}
