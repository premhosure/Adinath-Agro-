import { useCallback, useEffect, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import {
  AlertCircle,
  ArrowLeftRight,
  Download,
  Edit2,
  Eye,
  FolderPlus,
  Loader2,
  PackagePlus,
  Plus,
  Power,
  Save,
  Search,
  Upload,
  X,
} from "lucide-react";
import { apiRequest } from "../api/client";
import CategoryModal from "../components/CategoryModal";
import ConfirmDialog from "../components/ConfirmDialog";
import ProductDetailModal from "../components/ProductDetailModal";
import ProductImportModal from "../components/ProductImportModal";
import ProductModal from "../components/ProductModal";
import AddProductWizardModal from "../components/inventory/AddProductWizardModal";
import BulkImportPanel from "../components/inventory/BulkImportPanel";
import ExpiryManagementTab from "../components/inventory/ExpiryManagementTab";
import LowStockTab from "../components/inventory/LowStockTab";
import StockAdjustmentTab from "../components/inventory/StockAdjustmentTab";
import StockHistoryTab from "../components/inventory/StockHistoryTab";
import { formatPrice, formatQuantity } from "../utils/formatters";

function buildVisiblePages(currentPage, totalPages) {
  const maxButtons = 5;
  const start = Math.max(
    1,
    Math.min(currentPage - 2, Math.max(1, totalPages - maxButtons + 1))
  );
  const end = Math.min(totalPages, start + maxButtons - 1);
  const pages = [];
  for (let p = start; p <= end; p += 1) {
    pages.push(p);
  }
  return pages;
}

export default function InventoryPage() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const [activeTab, setActiveTab] = useState(
    searchParams.get("tab") || "dashboard"
  );
  const [searchInput, setSearchInput] = useState("");
  const [appliedSearch, setAppliedSearch] = useState("");
  const [categoryFilter, setCategoryFilter] = useState("");
  const [stockFilter, setStockFilter] = useState(
    searchParams.get("stock_status") || "all"
  );
  const [activeFilter, setActiveFilter] = useState("all");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);

  const [categories, setCategories] = useState([]);
  const [products, setProducts] = useState([]);
  const [allGoodsCatalog, setAllGoodsCatalog] = useState([]);
  const [dashboard, setDashboard] = useState(null);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const [editingPrices, setEditingPrices] = useState(false);
  const [priceDrafts, setPriceDrafts] = useState({});
  const [savingPrices, setSavingPrices] = useState(false);

  const [productModalOpen, setProductModalOpen] = useState(false);
  const [wizardOpen, setWizardOpen] = useState(false);
  const [editingProduct, setEditingProduct] = useState(null);
  const [viewingProduct, setViewingProduct] = useState(null);
  const [confirmToggleProduct, setConfirmToggleProduct] = useState(null);
  const [togglingId, setTogglingId] = useState(null);
  const [categoryModalOpen, setCategoryModalOpen] = useState(false);
  const [importModalOpen, setImportModalOpen] = useState(false);
  const [preselectedAdjustment, setPreselectedAdjustment] = useState(null);

  useEffect(() => {
    const timer = setTimeout(() => {
      setAppliedSearch(searchInput.trim());
      setPage(1);
    }, 220);
    return () => clearTimeout(timer);
  }, [searchInput]);

  const loadCategories = useCallback(async () => {
    try {
      const data = await apiRequest("/api/inventory/categories");
      setCategories(data);
    } catch {
      // Surfacing load errors via main products banner.
    }
  }, []);

  const loadDashboard = useCallback(async () => {
    try {
      const res = await apiRequest("/api/inventory/dashboard", {
        params: { expiry_days: 30 },
      });
      setDashboard(res);
    } catch {
      // Surfacing load errors cleanly via main products banner.
    }
  }, []);

  const loadAllCatalogProducts = useCallback(async () => {
    try {
      const res = await apiRequest("/api/inventory/products", {
        params: { page: 1, page_size: 100 },
      });
      setAllGoodsCatalog(res.items || []);
    } catch {
      // Non-blocking selector prefetch.
    }
  }, []);

  const loadProducts = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const data = await apiRequest("/api/inventory/products", {
        params: {
          search: appliedSearch || undefined,
          category_id: categoryFilter || undefined,
          stock_status: stockFilter,
          is_active:
            activeFilter === "active"
              ? true
              : activeFilter === "inactive"
                ? false
                : undefined,
          page,
          page_size: pageSize,
        },
      });
      setProducts(data.items);
      setTotal(data.total);
    } catch (err) {
      setError(err.message || "Unable to fetch inventory products.");
    } finally {
      setLoading(false);
    }
  }, [appliedSearch, categoryFilter, stockFilter, activeFilter, page, pageSize]);

  useEffect(() => {
    loadCategories();
    loadDashboard();
    loadAllCatalogProducts();
  }, [loadCategories, loadDashboard, loadAllCatalogProducts]);

  useEffect(() => {
    loadProducts();
  }, [loadProducts]);

  function handleResetFilters() {
    setSearchInput("");
    setAppliedSearch("");
    setCategoryFilter("");
    setStockFilter("all");
    setActiveFilter("all");
    setPage(1);
  }

  function formatPriceValue(val) {
    return Number(val ?? 0).toFixed(2);
  }

  function handleEnterPriceEdit() {
    const initial = {};
    products.forEach((p) => {
      initial[p.id] = {
        default_purchase_price: formatPriceValue(p.default_purchase_price),
        default_sale_price: formatPriceValue(p.default_sale_price),
      };
    });
    setPriceDrafts(initial);
    setEditingPrices(true);
  }

  async function handleSaveInlinePrices() {
    setError("");
    for (const p of products) {
      const draft = priceDrafts[p.id];
      if (!draft) continue;
      const buy = Number(draft.default_purchase_price);
      const sell = Number(draft.default_sale_price);
      if (!Number.isFinite(buy) || buy < 0 || !Number.isFinite(sell) || sell < 0) {
        setError(`Invalid negative or non-numeric price for ${p.name}.`);
        return;
      }
    }

    setSavingPrices(true);
    try {
      const updates = products.filter((p) => {
        const draft = priceDrafts[p.id];
        if (!draft) return false;
        return (
          Number(draft.default_purchase_price) !== Number(p.default_purchase_price) ||
          Number(draft.default_sale_price) !== Number(p.default_sale_price)
        );
      });

      await Promise.all(
        updates.map((p) =>
          apiRequest(`/api/inventory/products/${p.id}`, {
            method: "PATCH",
            body: {
              default_purchase_price: priceDrafts[p.id].default_purchase_price,
              default_sale_price: priceDrafts[p.id].default_sale_price,
            },
          })
        )
      );
      setEditingPrices(false);
      await loadProducts();
    } catch (err) {
      setError(err.message || "Unable to save price updates.");
    } finally {
      setSavingPrices(false);
    }
  }

  async function handleSaveProduct(payload) {
    if (editingProduct) {
      await apiRequest(`/api/inventory/products/${editingProduct.id}`, {
        method: "PATCH",
        body: payload,
      });
    } else {
      await apiRequest("/api/inventory/products", {
        method: "POST",
        body: payload,
      });
    }
    await Promise.all([loadProducts(), loadCategories(), loadDashboard(), loadAllCatalogProducts()]);
  }

  async function handleWizardSave(payload) {
    await apiRequest("/api/inventory/products", {
      method: "POST",
      body: payload,
    });
    await Promise.all([loadProducts(), loadCategories(), loadDashboard(), loadAllCatalogProducts()]);
  }

  async function handleToggleProductStatus(prod) {
    setError("");
    setTogglingId(prod.id);
    try {
      const updated = await apiRequest(`/api/inventory/products/${prod.id}/status`, {
        method: "PATCH",
        body: { is_active: !prod.is_active },
      });
      if (viewingProduct?.id === prod.id) {
        setViewingProduct(updated);
      }
      await Promise.all([loadProducts(), loadDashboard()]);
    } catch (err) {
      setError(err.message || "Unable to change product status.");
    } finally {
      setTogglingId(null);
    }
  }

  async function handleCategoriesChanged() {
    await Promise.all([loadCategories(), loadProducts(), loadDashboard()]);
  }

  function handleExportCsv() {
    const header = [
      "SKU",
      "Product Name",
      "Category",
      "Unit",
      "Current Stock",
      "Purchase Price",
      "Selling Price",
      "Stock Value",
      "Status",
    ];
    const rows = products.map((p) => [
      p.sku,
      p.name,
      p.category_name || "",
      p.base_uom,
      p.quantity_on_hand,
      p.default_purchase_price,
      p.default_sale_price,
      p.total_inventory_value,
      p.is_active ? "Active" : "Inactive",
    ]);
    const csv = [header, ...rows]
      .map((cols) =>
        cols.map((c) => `"${String(c ?? "").replace(/"/g, '""')}"`).join(",")
      )
      .join("\n");
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = "adinath-inventory.csv";
    link.click();
    URL.revokeObjectURL(url);
  }

  const totalPages = Math.max(1, Math.ceil(total / pageSize));
  const startIdx = total === 0 ? 0 : (page - 1) * pageSize + 1;
  const endIdx = Math.min(page * pageSize, total);
  const visiblePages = buildVisiblePages(page, totalPages);

  return (
    <>
      <div className="page-header-row">
        <div>
          <h1 className="page-title">Inventory Management</h1>
          <div className="page-breadcrumb">
            Adinath Agro Service / Inventory Management
          </div>
          <p className="page-subtitle">
            Manage products, categories, unit conversions, pricing and available stock
          </p>
        </div>

        <div className="header-actions">
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => setCategoryModalOpen(true)}
          >
            <FolderPlus size={15} />
            Categories
          </button>

          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => setImportModalOpen(true)}
          >
            <Upload size={15} />
            Import Catalog
          </button>

          <button
            type="button"
            className="btn btn-secondary"
            onClick={handleExportCsv}
            disabled={products.length === 0}
          >
            <Download size={15} />
            Export
          </button>

          <button
            type="button"
            className="btn btn-primary"
            onClick={() => setWizardOpen(true)}
          >
            <Plus size={16} />
            Add Product
          </button>
        </div>
      </div>

      <div className="tab-strip" style={{ marginBottom: 14 }}>
        <button
          type="button"
          className={`tab-btn${activeTab === "dashboard" ? " active" : ""}`}
          onClick={() => setActiveTab("dashboard")}
        >
          Dashboard &amp; Catalog
        </button>
        <button
          type="button"
          className={`tab-btn${activeTab === "import" ? " active" : ""}`}
          onClick={() => setActiveTab("import")}
        >
          Bulk Import
        </button>
        <button
          type="button"
          className={`tab-btn${activeTab === "adjustments" ? " active" : ""}`}
          onClick={() => setActiveTab("adjustments")}
        >
          Stock Adjustments
          {dashboard?.pending_adjustments_count > 0 ? ` (${dashboard.pending_adjustments_count})` : ""}
        </button>
        <button
          type="button"
          className={`tab-btn${activeTab === "low_stock" ? " active" : ""}`}
          onClick={() => setActiveTab("low_stock")}
        >
          Low Stock ({dashboard ? dashboard.low_stock_count + dashboard.out_of_stock_count : "…"})
        </button>
        <button
          type="button"
          className={`tab-btn${activeTab === "history" ? " active" : ""}`}
          onClick={() => setActiveTab("history")}
        >
          Stock History
        </button>
        <button
          type="button"
          className={`tab-btn${activeTab === "expiry" ? " active" : ""}`}
          onClick={() => setActiveTab("expiry")}
        >
          Expiry Management
          {dashboard && dashboard.expired_count + dashboard.near_expiry_count > 0
            ? ` (${dashboard.expired_count + dashboard.near_expiry_count})`
            : ""}
        </button>
      </div>

      {activeTab === "dashboard" && (
        <>
          {dashboard && (
            <div className="kpi-grid" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(190px, 1fr))", marginBottom: 14 }}>
              <div className="kpi-card">
                <div className="kpi-label">Active Products</div>
                <div className="kpi-value num">{dashboard.total_active_products}</div>
                <div className="kpi-sub">
                  {dashboard.total_active_goods} goods · {dashboard.total_inactive_products} inactive
                </div>
              </div>
              <div className="kpi-card">
                <div className="kpi-label">Total Inventory Valuation</div>
                <div className="kpi-value num">₹{formatPrice(dashboard.total_inventory_valuation)}</div>
                <div className="kpi-sub">Weighted Average Cost · {formatQuantity(dashboard.total_stock_units)} units</div>
              </div>
              <div
                className="kpi-card"
                style={{ cursor: "pointer" }}
                onClick={() => setActiveTab("low_stock")}
              >
                <div className="kpi-label">Low-Stock Products</div>
                <div className="kpi-value num" style={{ color: dashboard.low_stock_count > 0 ? "#B45309" : "#123B63" }}>
                  {dashboard.low_stock_count}
                </div>
                <div className="kpi-sub">At or below minimum stock · Click to replenish</div>
              </div>
              <div
                className="kpi-card"
                style={{ cursor: "pointer" }}
                onClick={() => setActiveTab("low_stock")}
              >
                <div className="kpi-label">Out-of-Stock Products</div>
                <div className="kpi-value num" style={{ color: dashboard.out_of_stock_count > 0 ? "#B91C1C" : "#123B63" }}>
                  {dashboard.out_of_stock_count}
                </div>
                <div className="kpi-sub">Zero quantity on hand</div>
              </div>
              <div
                className="kpi-card"
                style={{ cursor: "pointer" }}
                onClick={() => setActiveTab("expiry")}
              >
                <div className="kpi-label">Expiring &amp; Expired Batches</div>
                <div
                  className="kpi-value num"
                  style={{ color: dashboard.expired_count > 0 ? "#B91C1C" : "#123B63" }}
                >
                  {dashboard.expired_count + dashboard.near_expiry_count}
                </div>
                <div className="kpi-sub">
                  {dashboard.expired_count} expired · {dashboard.near_expiry_count} near expiry ({dashboard.expiry_alert_days}d)
                </div>
              </div>
            </div>
          )}

          <div className="quick-actions-bar">
            <div style={{ fontSize: "0.84rem", fontWeight: 600, color: "#123B63" }}>
              Inventory Quick Actions
            </div>
            <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
              <button type="button" className="btn btn-primary btn-sm" onClick={() => setWizardOpen(true)}>
                <Plus size={14} />
                Add Product Wizard
              </button>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => navigate("/purchase?newPo=1")}
              >
                <PackagePlus size={14} />
                Add Stock (Purchase Order)
              </button>
              <button type="button" className="btn btn-secondary btn-sm" onClick={() => setActiveTab("import")}>
                <Upload size={14} />
                Bulk Import (CSV / Excel / PDF)
              </button>
              <button type="button" className="btn btn-secondary btn-sm" onClick={() => setActiveTab("adjustments")}>
                <ArrowLeftRight size={14} />
                Stock Adjustment
              </button>
            </div>
          </div>

          <div className="filter-bar">
        <div className="filter-search">
          <div className="input-icon-wrap">
            <Search size={16} className="input-icon-left" />
            <input
              type="search"
              className="input input-with-icon"
              placeholder="Search by product name or category..."
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
            />
          </div>
        </div>

        <div className="field filter-select">
          <label htmlFor="inv-cat-filter">Category</label>
          <select
            id="inv-cat-filter"
            className="select"
            value={categoryFilter}
            onChange={(e) => {
              setCategoryFilter(e.target.value);
              setPage(1);
            }}
          >
            <option value="">All Categories</option>
            {categories.map((cat) => (
              <option key={cat.id} value={cat.id}>
                {cat.name}
              </option>
            ))}
          </select>
        </div>

        <div className="field filter-select">
          <label htmlFor="inv-stock-filter">Stock Level</label>
          <select
            id="inv-stock-filter"
            className="select"
            value={stockFilter}
            onChange={(e) => {
              setStockFilter(e.target.value);
              setPage(1);
            }}
          >
            <option value="all">All Stock Levels</option>
            <option value="in_stock">In Stock</option>
            <option value="low_stock">Low Stock</option>
            <option value="out_of_stock">Out of Stock</option>
            <option value="service">Services</option>
          </select>
        </div>

        <div className="field filter-select" style={{ width: 145 }}>
          <label htmlFor="inv-status-filter">Status</label>
          <select
            id="inv-status-filter"
            className="select"
            value={activeFilter}
            onChange={(e) => {
              setActiveFilter(e.target.value);
              setPage(1);
            }}
          >
            <option value="all">All Status</option>
            <option value="active">Active Only</option>
            <option value="inactive">Inactive Only</option>
          </select>
        </div>

        <button type="button" className="btn btn-secondary" onClick={handleResetFilters}>
          Reset
        </button>

        <button
          type="button"
          className="btn btn-primary"
          onClick={() => {
            setAppliedSearch(searchInput.trim());
            setPage(1);
          }}
        >
          Search
        </button>
      </div>

      {error && (
        <div className="alert alert-error">
          <AlertCircle size={16} />
          <span>{error}</span>
        </div>
      )}

      <ConfirmDialog
        isOpen={Boolean(confirmToggleProduct)}
        title={
          confirmToggleProduct?.is_active
            ? `Deactivate ${confirmToggleProduct?.name}?`
            : `Activate ${confirmToggleProduct?.name}?`
        }
        message={
          confirmToggleProduct?.is_active
            ? "Deactivated products remain preserved in historical records but cannot be ordered or billed."
            : "This product will become available for purchase orders and counter operations."
        }
        confirmLabel={confirmToggleProduct?.is_active ? "Deactivate" : "Activate"}
        confirmVariant={confirmToggleProduct?.is_active ? "danger" : "primary"}
        busy={togglingId === confirmToggleProduct?.id}
        onCancel={() => setConfirmToggleProduct(null)}
        onConfirm={async () => {
          const target = confirmToggleProduct;
          if (!target) return;
          await handleToggleProductStatus(target);
          setConfirmToggleProduct(null);
        }}
      />

      <div className="card">
        <div className="card-header">
          <h2 className="card-title">Product Inventory</h2>

          <div className="header-actions">
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={handleEnterPriceEdit}
              disabled={products.length === 0 || editingPrices}
            >
              <Edit2 size={14} />
              Edit Prices
            </button>

            <button
              type="button"
              className="btn btn-primary btn-sm"
              onClick={handleSaveInlinePrices}
              disabled={!editingPrices || savingPrices}
            >
              <Save size={14} />
              {savingPrices ? "Saving..." : "Save Changes"}
            </button>

            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={() => setEditingPrices(false)}
              disabled={!editingPrices || savingPrices}
            >
              <X size={14} />
              Cancel
            </button>
          </div>
        </div>

        <div className="table-wrap">
          {loading ? (
            <div className="empty-state">
              <span className="loading-inline">
                <Loader2 size={16} className="spin" />
                Loading inventory products...
              </span>
            </div>
          ) : products.length === 0 ? (
            <div className="empty-state">
              <p style={{ margin: "0 0 12px" }}>
                {appliedSearch || categoryFilter || stockFilter !== "all" || activeFilter !== "all"
                  ? "No products match the current search or filters."
                  : "No products have been added to inventory yet."}
              </p>
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => {
                  setEditingProduct(null);
                  setProductModalOpen(true);
                }}
              >
                <Plus size={15} />
                Add Product
              </button>
            </div>
          ) : (
            <table className="erp-table">
              <thead>
                <tr>
                  <th>SKU</th>
                  <th>Product Name</th>
                  <th>Category</th>
                  <th>Unit</th>
                  <th className="text-right">Current Stock</th>
                  <th className="text-right">Purchase Price (₹)</th>
                  <th className="text-right">Selling Price (₹)</th>
                  <th className="text-right">Stock Value (₹)</th>
                  <th className="text-center">Actions</th>
                </tr>
              </thead>
              <tbody>
                {products.map((prod) => {
                  const draft = priceDrafts[prod.id];
                  const isBusy = togglingId === prod.id;
                  return (
                    <tr key={prod.id}>
                      <td className="num" style={{ fontWeight: 600 }}>
                        {prod.sku}
                      </td>
                      <td>
                        <div style={{ fontWeight: 500 }}>{prod.name}</div>
                        <div
                          style={{
                            fontSize: "0.74rem",
                            color: "var(--text-muted)",
                            display: "flex",
                            flexWrap: "wrap",
                            gap: 6,
                            marginTop: 3,
                          }}
                        >
                          {prod.stock_status === "low_stock" && (
                            <span className="badge badge-warn">Low Stock</span>
                          )}
                          {prod.stock_status === "out_of_stock" && (
                            <span className="badge badge-danger">Out of Stock</span>
                          )}
                          {!prod.is_active && (
                            <span className="badge badge-neutral">Inactive</span>
                          )}
                        </div>
                      </td>
                      <td>{prod.category_name || "—"}</td>
                      <td>{prod.base_uom}</td>
                      <td className="text-right num">
                        {prod.item_type === "service"
                          ? "—"
                          : formatQuantity(prod.quantity_on_hand)}
                      </td>
                      <td className="text-right num">
                        {editingPrices && draft ? (
                          <input
                            type="number"
                            step="0.01"
                            min="0"
                            className="input inline-price-input num"
                            value={draft.default_purchase_price}
                            onChange={(e) =>
                              setPriceDrafts((prev) => ({
                                ...prev,
                                [prod.id]: {
                                  ...prev[prod.id],
                                  default_purchase_price: e.target.value,
                                },
                              }))
                            }
                          />
                        ) : (
                          formatPrice(prod.default_purchase_price)
                        )}
                      </td>
                      <td className="text-right num">
                        {editingPrices && draft ? (
                          <input
                            type="number"
                            step="0.01"
                            min="0"
                            className="input inline-price-input num"
                            value={draft.default_sale_price}
                            onChange={(e) =>
                              setPriceDrafts((prev) => ({
                                ...prev,
                                [prod.id]: {
                                  ...prev[prod.id],
                                  default_sale_price: e.target.value,
                                },
                              }))
                            }
                          />
                        ) : Number(prod.default_sale_price) === 0 &&
                          (prod.description || "").includes("Missing handwritten selling price") ? (
                          <span
                            className="badge badge-warn"
                            title="Missing handwritten selling price in source PDF — set selling price after review"
                          >
                            Blank — Review
                          </span>
                        ) : (
                          formatPrice(prod.default_sale_price)
                        )}
                      </td>
                      <td className="text-right num">
                        {prod.item_type === "service"
                          ? "—"
                          : formatPrice(prod.total_inventory_value)}
                      </td>
                      <td className="text-center">
                        <div className="table-actions-cell">
                          <button
                            type="button"
                            className="icon-btn"
                            title={`View ${prod.name}`}
                            onClick={() => setViewingProduct(prod)}
                          >
                            <Eye size={14} />
                          </button>
                          <button
                            type="button"
                            className="icon-btn"
                            title={`Edit ${prod.name}`}
                            onClick={() => {
                              setEditingProduct(prod);
                              setProductModalOpen(true);
                            }}
                          >
                            <Edit2 size={14} />
                          </button>
                          <button
                            type="button"
                            className={`icon-btn ${
                              prod.is_active ? "icon-btn-danger" : "icon-btn-success"
                            }`}
                            title={
                              prod.is_active
                                ? `Deactivate ${prod.name}`
                                : `Activate ${prod.name}`
                            }
                            disabled={isBusy}
                            onClick={() => setConfirmToggleProduct(prod)}
                          >
                            <Power size={14} />
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>

        <div className="table-footer">
          <div>
            Showing {startIdx} – {endIdx} of {total} products
          </div>

          <div className="pagination-group">
            <select
              className="select"
              style={{ width: 120, padding: "5px 8px", fontSize: "0.8rem" }}
              value={pageSize}
              onChange={(e) => {
                setPageSize(Number(e.target.value));
                setPage(1);
              }}
            >
              <option value={10}>10 per page</option>
              <option value={25}>25 per page</option>
              <option value={50}>50 per page</option>
            </select>

            <button
              type="button"
              className="page-btn"
              disabled={page <= 1}
              onClick={() => setPage((p) => Math.max(1, p - 1))}
            >
              &lt;
            </button>

            {visiblePages.map((num) => (
              <button
                key={num}
                type="button"
                className={`page-btn${page === num ? " active" : ""}`}
                onClick={() => setPage(num)}
              >
                {num}
              </button>
            ))}

            <button
              type="button"
              className="page-btn"
              disabled={page >= totalPages}
              onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
            >
              &gt;
            </button>
          </div>
        </div>
      </div>
        </>
      )}

      {activeTab === "import" && (
        <div className="card">
          <div className="card-header">
            <h2 className="card-title">Bulk Product Catalog Import (CSV, Excel &amp; PDF)</h2>
          </div>
          <div style={{ padding: 16 }}>
            <BulkImportPanel
              onImported={async () => {
                await Promise.all([loadCategories(), loadProducts(), loadDashboard(), loadAllCatalogProducts()]);
              }}
            />
          </div>
        </div>
      )}

      {activeTab === "adjustments" && (
        <StockAdjustmentTab
          products={allGoodsCatalog}
          preselectedRequest={preselectedAdjustment}
          onClearPreselect={() => setPreselectedAdjustment(null)}
          onAdjusted={async () => {
            await Promise.all([loadProducts(), loadDashboard(), loadAllCatalogProducts()]);
          }}
        />
      )}

      {activeTab === "low_stock" && <LowStockTab categories={categories} />}

      {activeTab === "history" && <StockHistoryTab products={allGoodsCatalog} />}

      {activeTab === "expiry" && (
        <ExpiryManagementTab
          onRequestWriteOff={(req) => {
            setPreselectedAdjustment(req);
            setActiveTab("adjustments");
          }}
        />
      )}

      <AddProductWizardModal
        isOpen={wizardOpen}
        onClose={() => setWizardOpen(false)}
        onSave={handleWizardSave}
        categories={categories}
      />

      <ProductModal
        isOpen={productModalOpen}
        onClose={() => setProductModalOpen(false)}
        onSave={handleSaveProduct}
        categories={categories}
        product={editingProduct}
      />

      <ProductDetailModal
        product={viewingProduct}
        onClose={() => setViewingProduct(null)}
        onEdit={(prod) => {
          setEditingProduct(prod);
          setProductModalOpen(true);
        }}
        onToggleStatus={handleToggleProductStatus}
        togglingStatus={togglingId === viewingProduct?.id}
      />

      <CategoryModal
        isOpen={categoryModalOpen}
        onClose={() => setCategoryModalOpen(false)}
        categories={categories}
        onCategoriesChanged={handleCategoriesChanged}
      />

      <ProductImportModal
        isOpen={importModalOpen}
        onClose={() => setImportModalOpen(false)}
        onImported={async () => {
          await Promise.all([loadCategories(), loadProducts(), loadDashboard(), loadAllCatalogProducts()]);
        }}
      />
    </>
  );
}
