import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { AlertCircle, Loader2, RefreshCw } from "lucide-react";
import { apiRequest } from "../api/client";
import {
  formatCurrency,
  formatPrice,
  formatQuantity,
  formatTodayLabel,
} from "../utils/formatters";

export default function DashboardPage() {
  const [summary, setSummary] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const loadSummary = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const data = await apiRequest("/api/dashboard/summary");
      setSummary(data);
    } catch (err) {
      setError(err.message || "Failed to load dashboard summary.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadSummary();
  }, [loadSummary]);

  const salesReady = Boolean(summary?.sales_module_available);

  return (
    <>
      <div className="page-header-row">
        <div>
          <h1 className="page-title">Dashboard</h1>
          <div className="page-breadcrumb">Adinath Agro Service / Dashboard</div>
        </div>

        <button
          type="button"
          className="btn btn-secondary"
          onClick={loadSummary}
          disabled={loading}
        >
          {loading ? (
            <Loader2 size={15} className="spin" />
          ) : (
            <RefreshCw size={15} />
          )}
          <span>{formatTodayLabel()}</span>
        </button>
      </div>

      {error && (
        <div className="alert alert-error">
          <AlertCircle size={16} />
          <span>{error}</span>
        </div>
      )}

      <section className="kpi-grid">
        <div className="kpi-card">
          <div className="kpi-label">Total Products</div>
          <div className="kpi-value num">
            {loading ? "—" : summary?.active_products ?? 0}
          </div>
          <div className="kpi-sub">
            {loading
              ? "Loading catalog..."
              : `${summary?.total_products ?? 0} total across ${summary?.total_categories ?? 0} active categories`}
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-label">Total Stock Value</div>
          <div className="kpi-value num">
            {loading ? "—" : formatCurrency(summary?.total_inventory_value)}
          </div>
          <div className="kpi-sub">Weighted-average-cost inventory valuation</div>
        </div>

        <div className="kpi-card">
          <div className="kpi-label">Low-Stock Products</div>
          <div className="kpi-value num">
            {loading ? "—" : summary?.low_stock_count ?? 0}
          </div>
          <div className="kpi-sub">
            {loading
              ? "Checking stock thresholds..."
              : `${summary?.out_of_stock_count ?? 0} out of stock among active goods`}
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-label">Today&apos;s Sales</div>
          <div className="kpi-value num">
            {loading
              ? "—"
              : summary?.today_sales !== null && summary?.today_sales !== undefined
                ? formatCurrency(summary.today_sales)
                : "Not yet available"}
          </div>
          <div className="kpi-sub">
            {salesReady
              ? "Posted counter and credit invoices"
              : "Sales billing module pending activation"}
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-label">Today&apos;s Purchases</div>
          <div className="kpi-value num">
            {loading ? "—" : formatCurrency(summary?.today_purchases)}
          </div>
          <div className="kpi-sub">
            {loading
              ? "Checking posted GRNs..."
              : `Total posted GRN value: ${formatCurrency(summary?.total_purchases)}`}
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-label">Outstanding Customer Balances</div>
          <div className="kpi-value num">
            {loading
              ? "—"
              : summary?.outstanding_customer_balances !== null &&
                  summary?.outstanding_customer_balances !== undefined
                ? formatCurrency(summary.outstanding_customer_balances)
                : "Not yet available"}
          </div>
          <div className="kpi-sub">
            {salesReady
              ? "Open customer receivables"
              : "Customer ledger pending Billing module"}
          </div>
        </div>
      </section>

      <section className="dashboard-middle-grid">
        <div className="card">
          <div className="card-header">
            <h2 className="card-title">Inventory Summary</h2>
            <Link to="/inventory" className="btn btn-secondary btn-sm">
              View All
            </Link>
          </div>
          <div className="table-wrap">
            {loading ? (
              <div className="empty-state">
                <span className="loading-inline">
                  <Loader2 size={16} className="spin" />
                  Loading inventory summary...
                </span>
              </div>
            ) : !summary?.inventory_summary?.length ? (
              <div className="empty-state">No active products added yet.</div>
            ) : (
              <table className="erp-table">
                <thead>
                  <tr>
                    <th>SKU</th>
                    <th>Product</th>
                    <th>Category</th>
                    <th className="text-right">Stock</th>
                    <th className="text-right">Purchase (₹)</th>
                    <th className="text-right">Selling (₹)</th>
                    <th className="text-right">Stock Value (₹)</th>
                  </tr>
                </thead>
                <tbody>
                  {summary.inventory_summary.map((item) => (
                    <tr key={item.product_id}>
                      <td className="num" style={{ color: "var(--text-muted)" }}>
                        {item.sku}
                      </td>
                      <td style={{ fontWeight: 500 }}>{item.name}</td>
                      <td>{item.category_name || "—"}</td>
                      <td className="text-right num">
                        {formatQuantity(item.quantity_on_hand)} {item.base_uom}
                      </td>
                      <td className="text-right num">
                        {formatPrice(item.default_purchase_price)}
                      </td>
                      <td className="text-right num">
                        {formatPrice(item.default_sale_price)}
                      </td>
                      <td className="text-right num">
                        {formatPrice(item.total_inventory_value)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </div>

        <div className="card">
          <div className="card-header">
            <h2 className="card-title">Low Stock Alert</h2>
            <Link
              to="/inventory?stock_status=low_stock"
              className="btn btn-secondary btn-sm"
            >
              View All
            </Link>
          </div>
          <div className="table-wrap">
            {loading ? (
              <div className="empty-state">
                <span className="loading-inline">
                  <Loader2 size={16} className="spin" />
                  Checking stock alerts...
                </span>
              </div>
            ) : !summary?.low_stock_items?.length ? (
              <div className="empty-state">No low stock items.</div>
            ) : (
              <table className="erp-table">
                <thead>
                  <tr>
                    <th>Product</th>
                    <th className="text-right">Current Stock</th>
                    <th className="text-right">Minimum Stock</th>
                  </tr>
                </thead>
                <tbody>
                  {summary.low_stock_items.map((item) => (
                    <tr key={item.product_id}>
                      <td>
                        <div style={{ fontWeight: 500 }}>{item.name}</div>
                        <div style={{ fontSize: "0.75rem", color: "var(--text-muted)" }}>
                          {item.sku}
                        </div>
                      </td>
                      <td className="text-right num">
                        {formatQuantity(item.quantity_on_hand)} {item.base_uom}
                      </td>
                      <td className="text-right num">
                        {formatQuantity(item.min_stock_level)} {item.base_uom}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </div>
      </section>

      <section className="dashboard-bottom-grid">
        <div className="card">
          <div className="card-header">
            <h2 className="card-title">Recent Purchases (Posted GRNs)</h2>
            <Link to="/purchase" className="btn btn-secondary btn-sm">
              View All
            </Link>
          </div>
          <div className="table-wrap">
            {loading ? (
              <div className="empty-state">Loading purchases...</div>
            ) : !summary?.recent_purchases?.length ? (
              <div className="empty-state">No goods receipts posted yet.</div>
            ) : (
              <table className="erp-table">
                <thead>
                  <tr>
                    <th>GRN No.</th>
                    <th>PO No.</th>
                    <th>Supplier</th>
                    <th>Date</th>
                    <th className="text-right">Base Qty</th>
                    <th className="text-right">Value (₹)</th>
                  </tr>
                </thead>
                <tbody>
                  {summary.recent_purchases.map((p) => (
                    <tr key={p.grn_id}>
                      <td className="num" style={{ fontWeight: 600 }}>
                        {p.grn_number}
                      </td>
                      <td className="num" style={{ color: "var(--text-muted)" }}>
                        {p.po_number}
                      </td>
                      <td>{p.supplier_name}</td>
                      <td>{p.receipt_date}</td>
                      <td className="text-right num">{formatQuantity(p.total_qty)}</td>
                      <td className="text-right num">{formatPrice(p.total_amount)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </div>

        <div className="card">
          <div className="card-header">
            <h2 className="card-title">Recent Sales</h2>
            <Link to="/billing" className="btn btn-secondary btn-sm">
              View All
            </Link>
          </div>
          <div className="table-wrap">
            {loading ? (
              <div className="empty-state">Loading sales...</div>
            ) : !summary?.recent_sales?.length ? (
              <div className="empty-state">No posted sales invoices recorded yet.</div>
            ) : (
              <table className="erp-table">
                <thead>
                  <tr>
                    <th>Invoice No.</th>
                    <th>Customer</th>
                    <th>Date</th>
                    <th className="text-right">Quantity</th>
                    <th className="text-right">Amount (₹)</th>
                  </tr>
                </thead>
                <tbody>
                  {summary.recent_sales.map((s) => (
                    <tr key={s.invoice_id}>
                      <td className="num" style={{ fontWeight: 600 }}>
                        {s.invoice_number}
                      </td>
                      <td>{s.customer_name}</td>
                      <td>{s.invoice_date}</td>
                      <td className="text-right num">{formatQuantity(s.total_qty)}</td>
                      <td className="text-right num">{formatPrice(s.grand_total)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </div>
      </section>
    </>
  );
}
