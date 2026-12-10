import { useCallback, useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import {
  AlertCircle,
  Ban,
  CheckCircle2,
  Edit2,
  Eye,
  Link2,
  PackageCheck,
  Plus,
  Search,
  X,
} from "lucide-react";
import { apiRequest } from "../api/client";
import ConfirmDialog from "../components/ConfirmDialog";
import DataTable from "../components/DataTable";
import GrnModal from "../components/purchasing/GrnModal";
import PurchaseOrderModal from "../components/purchasing/PurchaseOrderModal";
import SupplierDetailModal from "../components/purchasing/SupplierDetailModal";
import SupplierModal from "../components/purchasing/SupplierModal";
import { formatPrice, formatQuantity } from "../utils/formatters";

const PO_BADGES = {
  DRAFT: "badge-neutral",
  APPROVED: "badge-info",
  PARTIALLY_RECEIVED: "badge-warn",
  FULLY_RECEIVED: "badge-success",
  CANCELLED: "badge-danger",
  CLOSED: "badge-neutral",
};

export default function PurchasePage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const [tab, setTab] = useState("orders");
  const [poPrefill, setPoPrefill] = useState(null);
  const [error, setError] = useState("");
  const [successMsg, setSuccessMsg] = useState("");

  // Shared master catalogs for dropdowns
  const [allSuppliers, setAllSuppliers] = useState([]);
  const [allProducts, setAllProducts] = useState([]);

  // Purchase Orders state
  const [poSearch, setPoSearch] = useState("");
  const [poStatus, setPoStatus] = useState("");
  const [poPage, setPoPage] = useState(1);
  const [pos, setPos] = useState([]);
  const [poTotal, setPoTotal] = useState(0);
  const [poLoading, setPoLoading] = useState(true);
  const [poModalOpen, setPoModalOpen] = useState(false);
  const [editingPo, setEditingPo] = useState(null);
  const [viewingPo, setViewingPo] = useState(null);
  const [poConfirm, setPoConfirm] = useState(null); // { mode: 'approve'|'cancel'|'close', po }
  const [poActionBusy, setPoActionBusy] = useState(false);

  // GRNs state
  const [grnPage, setGrnPage] = useState(1);
  const [grns, setGrns] = useState([]);
  const [grnTotal, setGrnTotal] = useState(0);
  const [grnLoading, setGrnLoading] = useState(false);
  const [grnTargetPo, setGrnTargetPo] = useState(null);
  const [viewingGrn, setViewingGrn] = useState(null);

  // Suppliers state
  const [supSearch, setSupSearch] = useState("");
  const [supActiveFilter, setSupActiveFilter] = useState("all");
  const [supPage, setSupPage] = useState(1);
  const [suppliers, setSuppliers] = useState([]);
  const [supTotal, setSupTotal] = useState(0);
  const [supLoading, setSupLoading] = useState(false);
  const [supplierModalOpen, setSupplierModalOpen] = useState(false);
  const [editingSupplier, setEditingSupplier] = useState(null);
  const [detailSupplier, setDetailSupplier] = useState(null);

  const loadMasterData = useCallback(async () => {
    try {
      const [supRes, prodRes] = await Promise.all([
        apiRequest("/api/purchasing/suppliers", { params: { page: 1, page_size: 100 } }),
        apiRequest("/api/inventory/products", { params: { page: 1, page_size: 100 } }),
      ]);
      setAllSuppliers(supRes.items || []);
      setAllProducts(prodRes.items || []);
    } catch {
      // Errors surfaced via active view requests
    }
  }, []);

  const loadPurchaseOrders = useCallback(async () => {
    setPoLoading(true);
    setError("");
    try {
      const data = await apiRequest("/api/purchasing/purchase-orders", {
        params: {
          search: poSearch.trim() || undefined,
          status: poStatus || undefined,
          page: poPage,
          page_size: 20,
        },
      });
      setPos(data.items || []);
      setPoTotal(data.total || 0);
    } catch (err) {
      setError(err.message || "Unable to fetch purchase orders.");
    } finally {
      setPoLoading(false);
    }
  }, [poSearch, poStatus, poPage]);

  const loadGrns = useCallback(async () => {
    setGrnLoading(true);
    setError("");
    try {
      const data = await apiRequest("/api/purchasing/grns", {
        params: { page: grnPage, page_size: 20 },
      });
      setGrns(data.items || []);
      setGrnTotal(data.total || 0);
    } catch (err) {
      setError(err.message || "Unable to fetch goods receipts.");
    } finally {
      setGrnLoading(false);
    }
  }, [grnPage]);

  const loadSuppliers = useCallback(async () => {
    setSupLoading(true);
    setError("");
    try {
      const data = await apiRequest("/api/purchasing/suppliers", {
        params: {
          search: supSearch.trim() || undefined,
          is_active:
            supActiveFilter === "active"
              ? true
              : supActiveFilter === "inactive"
                ? false
                : undefined,
          page: supPage,
          page_size: 20,
        },
      });
      setSuppliers(data.items || []);
      setSupTotal(data.total || 0);
    } catch (err) {
      setError(err.message || "Unable to fetch suppliers.");
    } finally {
      setSupLoading(false);
    }
  }, [supSearch, supActiveFilter, supPage]);

  useEffect(() => {
    loadMasterData();
  }, [loadMasterData]);

  useEffect(() => {
    const newPoFlag = searchParams.get("newPo");
    const prodParam = searchParams.get("newPoProduct");
    if (!newPoFlag && !prodParam) return;
    if (allProducts.length === 0 && allSuppliers.length === 0) return;

    setTab("orders");
    setEditingPo(null);
    setPoPrefill(
      prodParam
        ? {
            productId: prodParam,
            suggestedQty: searchParams.get("suggestedQty") || "1",
            supplierId: searchParams.get("supplierId") || "",
          }
        : null
    );
    setPoModalOpen(true);
    setSearchParams({}, { replace: true });
  }, [searchParams, setSearchParams, allProducts.length, allSuppliers.length]);

  useEffect(() => {
    if (tab === "orders") loadPurchaseOrders();
    else if (tab === "grns") loadGrns();
    else loadSuppliers();
  }, [tab, loadPurchaseOrders, loadGrns, loadSuppliers]);

  async function handleSaveSupplier(payload) {
    if (editingSupplier) {
      await apiRequest(`/api/purchasing/suppliers/${editingSupplier.id}`, {
        method: "PATCH",
        body: payload,
      });
      setSuccessMsg("Supplier updated.");
    } else {
      await apiRequest("/api/purchasing/suppliers", {
        method: "POST",
        body: payload,
      });
      setSuccessMsg("Supplier created.");
    }
    await Promise.all([loadMasterData(), loadSuppliers()]);
  }

  async function handleSavePo(payload) {
    if (editingPo) {
      await apiRequest(`/api/purchasing/purchase-orders/${editingPo.id}`, {
        method: "PATCH",
        body: payload,
      });
      setSuccessMsg(`Updated ${editingPo.po_number}.`);
    } else {
      const created = await apiRequest("/api/purchasing/purchase-orders", {
        method: "POST",
        body: payload,
      });
      setSuccessMsg(`Created Purchase Order ${created.po_number}.`);
    }
    await loadPurchaseOrders();
  }

  async function handlePoConfirmAction(reason) {
    if (!poConfirm) return;
    setPoActionBusy(true);
    setError("");
    try {
      const { mode, po } = poConfirm;
      if (mode === "approve") {
        await apiRequest(`/api/purchasing/purchase-orders/${po.id}/approve`, {
          method: "POST",
        });
        setSuccessMsg(`Approved ${po.po_number}.`);
      } else if (mode === "cancel") {
        await apiRequest(`/api/purchasing/purchase-orders/${po.id}/cancel`, {
          method: "POST",
          body: { reason },
        });
        setSuccessMsg(`Cancelled ${po.po_number}.`);
      } else if (mode === "close") {
        await apiRequest(`/api/purchasing/purchase-orders/${po.id}/close`, {
          method: "POST",
        });
        setSuccessMsg(`Closed ${po.po_number}.`);
      }
      setPoConfirm(null);
      await loadPurchaseOrders();
    } catch (err) {
      setError(err.message || "Purchase order action failed.");
      setPoConfirm(null);
    } finally {
      setPoActionBusy(false);
    }
  }

  async function handlePostGrn(payload, idempotencyKey) {
    const grn = await apiRequest("/api/purchasing/grns", {
      method: "POST",
      body: payload,
      headers: idempotencyKey ? { "Idempotency-Key": idempotencyKey } : undefined,
    });
    setSuccessMsg(
      `Posted ${grn.grn_number} (${grn.journal_entry_number || "GRNI Journal posted"}). Inventory stock & WAC updated.`
    );
    await Promise.all([loadPurchaseOrders(), loadGrns(), loadMasterData()]);
  }

  const poColumns = [
    {
      key: "po_number",
      label: "PO Number",
      cellClassName: "num",
      render: (r) => <strong>{r.po_number}</strong>,
    },
    { key: "supplier", label: "Supplier", render: (r) => r.supplier_name },
    { key: "po_date", label: "PO Date", render: (r) => r.po_date },
    {
      key: "status",
      label: "Status",
      render: (r) => (
        <span className={`badge ${PO_BADGES[r.status] || "badge-neutral"}`}>
          {r.status.replace("_", " ")}
        </span>
      ),
    },
    {
      key: "grand_total",
      label: "Grand Total (₹)",
      headerClassName: "text-right",
      cellClassName: "text-right num",
      render: (r) => formatPrice(r.grand_total),
    },
    {
      key: "actions",
      label: "Actions",
      headerClassName: "text-center",
      cellClassName: "text-center",
      render: (r) => (
        <div className="table-actions-cell">
          <button
            type="button"
            className="icon-btn"
            title={`View ${r.po_number}`}
            onClick={() => setViewingPo(r)}
          >
            <Eye size={14} />
          </button>
          {r.status === "DRAFT" && (
            <>
              <button
                type="button"
                className="icon-btn"
                title={`Edit ${r.po_number}`}
                onClick={() => {
                  setEditingPo(r);
                  setPoModalOpen(true);
                }}
              >
                <Edit2 size={14} />
              </button>
              <button
                type="button"
                className="icon-btn icon-btn-success"
                title={`Approve ${r.po_number}`}
                onClick={() => setPoConfirm({ mode: "approve", po: r })}
              >
                <CheckCircle2 size={14} />
              </button>
            </>
          )}
          {(r.status === "APPROVED" || r.status === "PARTIALLY_RECEIVED") && (
            <button
              type="button"
              className="icon-btn icon-btn-success"
              title={`Receive Goods for ${r.po_number}`}
              onClick={() => setGrnTargetPo(r)}
            >
              <PackageCheck size={14} />
            </button>
          )}
          {(r.status === "DRAFT" || r.status === "APPROVED") && (
            <button
              type="button"
              className="icon-btn icon-btn-danger"
              title={`Cancel ${r.po_number}`}
              onClick={() => setPoConfirm({ mode: "cancel", po: r })}
            >
              <Ban size={14} />
            </button>
          )}
        </div>
      ),
    },
  ];

  const grnColumns = [
    {
      key: "grn_number",
      label: "GRN Number",
      cellClassName: "num",
      render: (r) => <strong>{r.grn_number}</strong>,
    },
    {
      key: "po_number",
      label: "PO Number",
      cellClassName: "num",
      render: (r) => r.po_number,
    },
    { key: "supplier", label: "Supplier", render: (r) => r.supplier_name },
    { key: "receipt_date", label: "Receipt Date", render: (r) => r.receipt_date },
    {
      key: "journal",
      label: "GRNI Journal",
      cellClassName: "num",
      render: (r) =>
        r.journal_entry_number ? (
          <span className="badge badge-info">{r.journal_entry_number}</span>
        ) : (
          "—"
        ),
    },
    {
      key: "total_value",
      label: "Stock Value (₹)",
      headerClassName: "text-right",
      cellClassName: "text-right num",
      render: (r) => formatPrice(r.total_received_value),
    },
    {
      key: "actions",
      label: "Actions",
      headerClassName: "text-center",
      cellClassName: "text-center",
      render: (r) => (
        <button
          type="button"
          className="icon-btn"
          title={`View ${r.grn_number}`}
          onClick={() => setViewingGrn(r)}
        >
          <Eye size={14} />
        </button>
      ),
    },
  ];

  const supplierColumns = [
    {
      key: "supplier_code",
      label: "Code",
      cellClassName: "num",
      render: (s) => <strong>{s.supplier_code}</strong>,
    },
    {
      key: "name",
      label: "Supplier Name",
      render: (s) => (
        <div>
          <div style={{ fontWeight: 500 }}>{s.name}</div>
          {s.business_name && (
            <div style={{ fontSize: "0.75rem", color: "var(--text-muted)" }}>
              {s.business_name}
            </div>
          )}
        </div>
      ),
    },
    { key: "phone", label: "Phone", render: (s) => s.phone || "—" },
    { key: "gstin", label: "GSTIN", cellClassName: "num", render: (s) => s.gstin || "—" },
    { key: "terms", label: "Terms", render: (s) => s.payment_terms || "—" },
    {
      key: "product_count",
      label: "Products",
      headerClassName: "text-right",
      cellClassName: "text-right num",
      render: (s) => s.product_count,
    },
    {
      key: "status",
      label: "Status",
      render: (s) => (
        <span className={`badge ${s.is_active ? "badge-success" : "badge-neutral"}`}>
          {s.is_active ? "Active" : "Inactive"}
        </span>
      ),
    },
    {
      key: "actions",
      label: "Actions",
      headerClassName: "text-center",
      cellClassName: "text-center",
      render: (s) => (
        <div className="table-actions-cell">
          <button
            type="button"
            className="icon-btn"
            title={`Manage products & view ${s.name}`}
            onClick={() => setDetailSupplier(s)}
          >
            <Link2 size={14} />
          </button>
          <button
            type="button"
            className="icon-btn"
            title={`Edit ${s.name}`}
            onClick={() => {
              setEditingSupplier(s);
              setSupplierModalOpen(true);
            }}
          >
            <Edit2 size={14} />
          </button>
        </div>
      ),
    },
  ];

  return (
    <>
      <div className="page-header-row">
        <div>
          <h1 className="page-title">Purchase Management</h1>
          <div className="page-breadcrumb">Adinath Agro Service / Purchase</div>
          <p className="page-subtitle">
            Manage suppliers, purchase orders, and Goods Receipt Notes (WAC stock &amp; GRNI posting)
          </p>
        </div>

        <div className="header-actions">
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => {
              setEditingSupplier(null);
              setSupplierModalOpen(true);
            }}
          >
            <Plus size={15} />
            Add Supplier
          </button>

          <button
            type="button"
            className="btn btn-primary"
            onClick={() => {
              setEditingPo(null);
              setPoModalOpen(true);
            }}
          >
            <Plus size={16} />
            New Purchase Order
          </button>
        </div>
      </div>

      <div className="tab-strip">
        <button
          type="button"
          className={`tab-btn${tab === "orders" ? " active" : ""}`}
          onClick={() => setTab("orders")}
        >
          Purchase Orders
        </button>
        <button
          type="button"
          className={`tab-btn${tab === "grns" ? " active" : ""}`}
          onClick={() => setTab("grns")}
        >
          Goods Receipts (GRN)
        </button>
        <button
          type="button"
          className={`tab-btn${tab === "suppliers" ? " active" : ""}`}
          onClick={() => setTab("suppliers")}
        >
          Suppliers
        </button>
      </div>

      {error && (
        <div className="alert alert-error">
          <AlertCircle size={16} />
          <span>{error}</span>
        </div>
      )}

      {successMsg && (
        <div className="alert alert-success">
          <CheckCircle2 size={16} />
          <span>{successMsg}</span>
        </div>
      )}

      {tab === "orders" && (
        <>
          <div className="filter-bar">
            <div className="filter-search">
              <div className="input-icon-wrap">
                <Search size={16} className="input-icon-left" />
                <input
                  type="search"
                  className="input input-with-icon"
                  placeholder="Search by PO number or supplier..."
                  value={poSearch}
                  onChange={(e) => {
                    setPoSearch(e.target.value);
                    setPoPage(1);
                  }}
                />
              </div>
            </div>

            <div className="field filter-select">
              <label htmlFor="po-status-filter">PO Status</label>
              <select
                id="po-status-filter"
                className="select"
                value={poStatus}
                onChange={(e) => {
                  setPoStatus(e.target.value);
                  setPoPage(1);
                }}
              >
                <option value="">All Statuses</option>
                <option value="DRAFT">Draft</option>
                <option value="APPROVED">Approved</option>
                <option value="PARTIALLY_RECEIVED">Partially Received</option>
                <option value="FULLY_RECEIVED">Fully Received</option>
                <option value="CANCELLED">Cancelled</option>
                <option value="CLOSED">Closed</option>
              </select>
            </div>
          </div>

          <div className="card">
            <div className="card-header">
              <h2 className="card-title">Purchase Orders</h2>
            </div>
            <DataTable
              columns={poColumns}
              rows={pos}
              rowKey={(r) => r.id}
              loading={poLoading}
              loadingMessage="Loading purchase orders..."
              emptyMessage="No purchase orders recorded yet."
              pagination={{
                page: poPage,
                pageSize: 20,
                total: poTotal,
                onPageChange: setPoPage,
              }}
            />
          </div>
        </>
      )}

      {tab === "grns" && (
        <div className="card">
          <div className="card-header">
            <h2 className="card-title">Goods Receipt Notes (GRN)</h2>
          </div>
          <DataTable
            columns={grnColumns}
            rows={grns}
            rowKey={(r) => r.id}
            loading={grnLoading}
            loadingMessage="Loading goods receipts..."
            emptyMessage="No Goods Receipt Notes posted yet. Approve a Purchase Order and receive goods to post inventory."
            pagination={{
              page: grnPage,
              pageSize: 20,
              total: grnTotal,
              onPageChange: setGrnPage,
            }}
          />
        </div>
      )}

      {tab === "suppliers" && (
        <>
          <div className="filter-bar">
            <div className="filter-search">
              <div className="input-icon-wrap">
                <Search size={16} className="input-icon-left" />
                <input
                  type="search"
                  className="input input-with-icon"
                  placeholder="Search supplier by name, code, phone or GSTIN..."
                  value={supSearch}
                  onChange={(e) => {
                    setSupSearch(e.target.value);
                    setSupPage(1);
                  }}
                />
              </div>
            </div>

            <div className="field filter-select">
              <label htmlFor="sup-status-filter">Status</label>
              <select
                id="sup-status-filter"
                className="select"
                value={supActiveFilter}
                onChange={(e) => {
                  setSupActiveFilter(e.target.value);
                  setSupPage(1);
                }}
              >
                <option value="all">All Suppliers</option>
                <option value="active">Active Only</option>
                <option value="inactive">Inactive Only</option>
              </select>
            </div>
          </div>

          <div className="card">
            <div className="card-header">
              <h2 className="card-title">Suppliers</h2>
            </div>
            <DataTable
              columns={supplierColumns}
              rows={suppliers}
              rowKey={(s) => s.id}
              loading={supLoading}
              loadingMessage="Loading suppliers..."
              emptyMessage="No suppliers found."
              pagination={{
                page: supPage,
                pageSize: 20,
                total: supTotal,
                onPageChange: setSupPage,
              }}
            />
          </div>
        </>
      )}

      <SupplierModal
        isOpen={supplierModalOpen}
        onClose={() => setSupplierModalOpen(false)}
        onSave={handleSaveSupplier}
        supplier={editingSupplier}
      />

      <SupplierDetailModal
        supplier={detailSupplier}
        products={allProducts}
        onClose={() => setDetailSupplier(null)}
        onUpdated={loadSuppliers}
      />

      <PurchaseOrderModal
        isOpen={poModalOpen}
        onClose={() => {
          setPoModalOpen(false);
          setPoPrefill(null);
        }}
        onSave={handleSavePo}
        suppliers={allSuppliers}
        products={allProducts}
        po={editingPo}
        prefill={poPrefill}
      />

      <GrnModal
        isOpen={Boolean(grnTargetPo)}
        onClose={() => setGrnTargetPo(null)}
        onSubmitGrn={handlePostGrn}
        purchaseOrder={grnTargetPo}
      />

      <ConfirmDialog
        isOpen={Boolean(poConfirm)}
        title={
          poConfirm?.mode === "approve"
            ? `Approve ${poConfirm?.po?.po_number}?`
            : poConfirm?.mode === "cancel"
              ? `Cancel ${poConfirm?.po?.po_number}?`
              : `Close ${poConfirm?.po?.po_number}?`
        }
        message={
          poConfirm?.mode === "approve"
            ? "Approving authorizes Goods Receipt Notes against this purchase order."
            : poConfirm?.mode === "cancel"
              ? "Cancelling permanently voids this purchase order."
              : "Short-closing marks this partially received PO as complete."
        }
        confirmLabel={
          poConfirm?.mode === "approve"
            ? "Approve PO"
            : poConfirm?.mode === "cancel"
              ? "Cancel PO"
              : "Close PO"
        }
        confirmVariant={poConfirm?.mode === "cancel" ? "danger" : "primary"}
        requireReason={poConfirm?.mode === "cancel"}
        reasonLabel="Cancellation Reason"
        busy={poActionBusy}
        onCancel={() => setPoConfirm(null)}
        onConfirm={handlePoConfirmAction}
      />

      {viewingPo && (
        <div className="modal-backdrop" role="dialog" aria-modal="true">
          <div className="modal-panel" style={{ maxWidth: 820 }}>
            <div className="modal-header">
              <h3>
                {viewingPo.po_number} — {viewingPo.supplier_name}
              </h3>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => setViewingPo(null)}
              >
                <X size={16} />
              </button>
            </div>
            <div className="modal-body">
              <div className="detail-grid">
                <div className="detail-item">
                  <div className="detail-label">Status</div>
                  <div className="detail-value">{viewingPo.status}</div>
                </div>
                <div className="detail-item">
                  <div className="detail-label">PO Date / Expected</div>
                  <div className="detail-value">
                    {viewingPo.po_date} / {viewingPo.expected_delivery_date || "—"}
                  </div>
                </div>
              </div>
              <div className="table-wrap">
                <table className="erp-table">
                  <thead>
                    <tr>
                      <th>Product</th>
                      <th>Ordered</th>
                      <th className="text-right">Base Ordered</th>
                      <th className="text-right">Base Received</th>
                      <th className="text-right">Base Pending</th>
                      <th className="text-right">Line Total (₹)</th>
                    </tr>
                  </thead>
                  <tbody>
                    {viewingPo.items.map((item) => (
                      <tr key={item.id}>
                        <td>{item.product_name}</td>
                        <td className="num">
                          {formatQuantity(item.ordered_qty)} {item.entered_uom}
                        </td>
                        <td className="text-right num">
                          {formatQuantity(item.ordered_base_qty)} {item.base_uom}
                        </td>
                        <td className="text-right num">
                          {formatQuantity(item.received_base_qty)} {item.base_uom}
                        </td>
                        <td className="text-right num">
                          {formatQuantity(item.pending_base_qty)} {item.base_uom}
                        </td>
                        <td className="text-right num">{formatPrice(item.line_total)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
            <div className="modal-footer">
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => setViewingPo(null)}
              >
                Close
              </button>
            </div>
          </div>
        </div>
      )}

      {viewingGrn && (
        <div className="modal-backdrop" role="dialog" aria-modal="true">
          <div className="modal-panel" style={{ maxWidth: 820 }}>
            <div className="modal-header">
              <h3>
                {viewingGrn.grn_number} — {viewingGrn.po_number}
              </h3>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => setViewingGrn(null)}
              >
                <X size={16} />
              </button>
            </div>
            <div className="modal-body">
              <div className="detail-grid">
                <div className="detail-item">
                  <div className="detail-label">Supplier &amp; Receipt Date</div>
                  <div className="detail-value">
                    {viewingGrn.supplier_name} ({viewingGrn.receipt_date})
                  </div>
                </div>
                <div className="detail-item">
                  <div className="detail-label">GRNI Accounting Journal</div>
                  <div className="detail-value num">
                    {viewingGrn.journal_entry_number || "—"} (₹
                    {formatPrice(viewingGrn.total_received_value)})
                  </div>
                </div>
              </div>
              <div className="table-wrap">
                <table className="erp-table">
                  <thead>
                    <tr>
                      <th>Product</th>
                      <th>Batch / Expiry</th>
                      <th>Entered Qty</th>
                      <th className="text-right">Base Qty</th>
                      <th className="text-right">Unit Cost (₹)</th>
                      <th className="text-right">Stock Value (₹)</th>
                    </tr>
                  </thead>
                  <tbody>
                    {viewingGrn.items.map((line) => (
                      <tr key={line.id}>
                        <td>{line.product_name}</td>
                        <td className="num">
                          {line.batch_number || "—"}
                          {line.expiry_date ? ` (${line.expiry_date})` : ""}
                        </td>
                        <td className="num">
                          {formatQuantity(line.received_qty)} {line.entered_uom}
                        </td>
                        <td className="text-right num">
                          {formatQuantity(line.received_base_qty)} {line.base_uom}
                        </td>
                        <td className="text-right num">
                          {formatPrice(line.unit_cost_per_base)}
                        </td>
                        <td className="text-right num">{formatPrice(line.line_value)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
            <div className="modal-footer">
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => setViewingGrn(null)}
              >
                Close
              </button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
