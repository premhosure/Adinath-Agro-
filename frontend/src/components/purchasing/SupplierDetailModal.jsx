import { useCallback, useEffect, useState } from "react";
import { AlertCircle, Link2, Loader2, X } from "lucide-react";
import { apiRequest } from "../../api/client";
import { formatPrice } from "../../utils/formatters";

export default function SupplierDetailModal({
  supplier,
  products,
  onClose,
  onUpdated,
}) {
  const [tab, setTab] = useState("products");
  const [links, setLinks] = useState([]);
  const [history, setHistory] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const [form, setForm] = useState({
    product_id: "",
    purchase_uom: "",
    agreed_price: "0.00",
    supplier_sku: "",
    lead_time_days: "2",
    is_preferred: true,
  });

  const loadData = useCallback(async () => {
    if (!supplier) return;
    setLoading(true);
    setError("");
    try {
      const [sp, ph] = await Promise.all([
        apiRequest(`/api/purchasing/suppliers/${supplier.id}/products`),
        apiRequest(`/api/purchasing/suppliers/${supplier.id}/price-history`),
      ]);
      setLinks(sp || []);
      setHistory(ph || []);
    } catch (err) {
      setError(err.message || "Unable to load supplier associations.");
    } finally {
      setLoading(false);
    }
  }, [supplier]);

  useEffect(() => {
    if (!supplier) return;
    setTab("products");
    setForm({
      product_id: products[0]?.id || "",
      purchase_uom: products[0]?.default_purchase_uom || products[0]?.base_uom || "",
      agreed_price: products[0]?.default_purchase_price || "0.00",
      supplier_sku: "",
      lead_time_days: "2",
      is_preferred: true,
    });
    loadData();
  }, [supplier, products, loadData]);

  if (!supplier) return null;

  function handleSelectProduct(productId) {
    const prod = products.find((p) => p.id === productId);
    setForm((prev) => ({
      ...prev,
      product_id: productId,
      purchase_uom: prod ? prod.default_purchase_uom || prod.base_uom : "",
      agreed_price: prod ? String(prod.default_purchase_price ?? "0.00") : "0.00",
    }));
  }

  async function handleAssociate(e) {
    e.preventDefault();
    if (!form.product_id) {
      setError("Select a product to associate.");
      return;
    }
    setError("");
    setSubmitting(true);
    try {
      await apiRequest(`/api/purchasing/suppliers/${supplier.id}/products`, {
        method: "POST",
        body: {
          product_id: form.product_id,
          purchase_uom: form.purchase_uom.trim() || null,
          agreed_price: form.agreed_price || "0.00",
          supplier_sku: form.supplier_sku.trim() || null,
          lead_time_days: Number(form.lead_time_days || 0),
          is_preferred: form.is_preferred,
          is_active: true,
        },
      });
      await Promise.all([loadData(), onUpdated?.()]);
    } catch (err) {
      setError(err.message || "Unable to associate product.");
    } finally {
      setSubmitting(false);
    }
  }

  const selectedProduct = products.find((p) => p.id === form.product_id);
  const unitOptions = selectedProduct
    ? Array.from(
        new Set(
          [selectedProduct.base_uom, selectedProduct.purchase_uom, selectedProduct.sales_uom].filter(
            Boolean
          )
        )
      )
    : [];

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true">
      <div className="modal-panel" style={{ maxWidth: 800 }}>
        <div className="modal-header">
          <div>
            <h3>
              {supplier.name} ({supplier.supplier_code})
            </h3>
            <div style={{ fontSize: "0.78rem", color: "var(--text-muted)", marginTop: 2 }}>
              {supplier.business_name || "Supplier Details"} {supplier.gstin ? `• GSTIN: ${supplier.gstin}` : ""}
            </div>
          </div>
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={onClose}
            aria-label="Close supplier details"
          >
            <X size={16} />
          </button>
        </div>

        <div className="modal-body">
          {error && (
            <div className="alert alert-error">
              <AlertCircle size={16} />
              <span>{error}</span>
            </div>
          )}

          <div className="detail-grid">
            <div className="detail-item">
              <div className="detail-label">Contact &amp; Phone</div>
              <div className="detail-value">
                {supplier.contact_person || "—"} {supplier.phone ? `(${supplier.phone})` : ""}
              </div>
            </div>
            <div className="detail-item">
              <div className="detail-label">Payment Terms &amp; Credit Limit</div>
              <div className="detail-value num">
                {supplier.payment_terms || "—"} • Limit ₹{formatPrice(supplier.credit_limit)}
              </div>
            </div>
          </div>

          <div className="tab-strip">
            <button
              type="button"
              className={`tab-btn${tab === "products" ? " active" : ""}`}
              onClick={() => setTab("products")}
            >
              Associated Products ({links.length})
            </button>
            <button
              type="button"
              className={`tab-btn${tab === "history" ? " active" : ""}`}
              onClick={() => setTab("history")}
            >
              Price History ({history.length})
            </button>
          </div>

          {tab === "products" && (
            <>
              <form
                onSubmit={handleAssociate}
                style={{
                  border: "1px solid var(--border-subtle)",
                  borderRadius: "var(--radius-md)",
                  padding: 14,
                  background: "var(--bg-subtle)",
                  display: "grid",
                  gap: 10,
                }}
              >
                <div className="form-grid-3">
                  <div className="field">
                    <label htmlFor="assoc-prod">Product *</label>
                    <select
                      id="assoc-prod"
                      className="select"
                      value={form.product_id}
                      onChange={(e) => handleSelectProduct(e.target.value)}
                    >
                      <option value="">Select product...</option>
                      {products.map((p) => (
                        <option key={p.id} value={p.id}>
                          {p.name} ({p.sku})
                        </option>
                      ))}
                    </select>
                  </div>

                  <div className="field">
                    <label htmlFor="assoc-uom">Purchase Unit</label>
                    <select
                      id="assoc-uom"
                      className="select"
                      value={form.purchase_uom}
                      onChange={(e) => setForm((p) => ({ ...p, purchase_uom: e.target.value }))}
                    >
                      {unitOptions.length === 0 && <option value="">Base unit</option>}
                      {unitOptions.map((u) => (
                        <option key={u} value={u}>
                          {u}
                        </option>
                      ))}
                    </select>
                  </div>

                  <div className="field">
                    <label htmlFor="assoc-price">Agreed Rate (₹)</label>
                    <input
                      id="assoc-price"
                      type="number"
                      step="0.01"
                      min="0"
                      className="input num"
                      value={form.agreed_price}
                      onChange={(e) => setForm((p) => ({ ...p, agreed_price: e.target.value }))}
                    />
                  </div>
                </div>

                <div className="form-grid-3" style={{ alignItems: "end" }}>
                  <div className="field">
                    <label htmlFor="assoc-sku">Supplier SKU</label>
                    <input
                      id="assoc-sku"
                      className="input"
                      value={form.supplier_sku}
                      onChange={(e) => setForm((p) => ({ ...p, supplier_sku: e.target.value }))}
                      placeholder="Optional vendor SKU"
                    />
                  </div>

                  <div className="field">
                    <label htmlFor="assoc-lead">Lead Time (Days)</label>
                    <input
                      id="assoc-lead"
                      type="number"
                      min="0"
                      className="input num"
                      value={form.lead_time_days}
                      onChange={(e) =>
                        setForm((p) => ({ ...p, lead_time_days: e.target.value }))
                      }
                    />
                  </div>

                  <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10 }}>
                    <label className="checkbox-label">
                      <input
                        type="checkbox"
                        checked={form.is_preferred}
                        onChange={(e) =>
                          setForm((p) => ({ ...p, is_preferred: e.target.checked }))
                        }
                      />
                      Preferred
                    </label>
                    <button type="submit" className="btn btn-primary btn-sm" disabled={submitting}>
                      <Link2 size={14} />
                      {submitting ? "Linking..." : "Link Product"}
                    </button>
                  </div>
                </div>
              </form>

              <div className="table-wrap">
                {loading ? (
                  <div className="empty-state">
                    <Loader2 size={16} className="spin" /> Loading products...
                  </div>
                ) : links.length === 0 ? (
                  <div className="empty-state">No products linked to this supplier yet.</div>
                ) : (
                  <table className="erp-table">
                    <thead>
                      <tr>
                        <th>SKU</th>
                        <th>Product</th>
                        <th>Unit</th>
                        <th className="text-right">Agreed Rate (₹)</th>
                        <th className="text-right">Last GRN Rate (₹)</th>
                        <th>Preferred</th>
                      </tr>
                    </thead>
                    <tbody>
                      {links.map((sp) => (
                        <tr key={sp.id}>
                          <td className="num" style={{ fontWeight: 600 }}>{sp.product_sku}</td>
                          <td>{sp.product_name}</td>
                          <td>{sp.purchase_uom || sp.base_uom}</td>
                          <td className="text-right num">{formatPrice(sp.agreed_price)}</td>
                          <td className="text-right num">
                            {sp.last_purchase_price !== null && sp.last_purchase_price !== undefined
                              ? formatPrice(sp.last_purchase_price)
                              : "—"}
                          </td>
                          <td>
                            {sp.is_preferred ? (
                              <span className="badge badge-success">Preferred</span>
                            ) : (
                              <span className="badge badge-neutral">Secondary</span>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>
            </>
          )}

          {tab === "history" && (
            <div className="table-wrap">
              {loading ? (
                <div className="empty-state">Loading price history...</div>
              ) : history.length === 0 ? (
                <div className="empty-state">No price history recorded yet.</div>
              ) : (
                <table className="erp-table">
                  <thead>
                    <tr>
                      <th>Date</th>
                      <th>Source</th>
                      <th>Unit</th>
                      <th className="text-right">Rate (₹)</th>
                    </tr>
                  </thead>
                  <tbody>
                    {history.map((h) => (
                      <tr key={h.id}>
                        <td>{h.created_at.slice(0, 10)}</td>
                        <td>{h.source_type}</td>
                        <td>{h.uom_name}</td>
                        <td className="text-right num">{formatPrice(h.purchase_price)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          )}
        </div>

        <div className="modal-footer">
          <button type="button" className="btn btn-secondary" onClick={onClose}>
            Done
          </button>
        </div>
      </div>
    </div>
  );
}
