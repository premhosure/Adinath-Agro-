import { useEffect, useState } from "react";
import { AlertCircle, X } from "lucide-react";
import { apiRequest } from "../../api/client";

const EMPTY = {
  customer_code: "",
  name: "",
  phone: "",
  email: "",
  business_name: "",
  gstin: "",
  state_code: "",
  customer_category: "RETAIL",
  credit_limit: "0.00",
  payment_terms: "",
  address: "",
  is_active: true,
};

export default function CustomerModal({ customer, onClose, onSaved }) {
  const isEdit = Boolean(customer?.id);
  const [form, setForm] = useState(EMPTY);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (customer) {
      setForm({
        customer_code: customer.customer_code || "",
        name: customer.name || "",
        phone: customer.phone || "",
        email: customer.email || "",
        business_name: customer.business_name || "",
        gstin: customer.gstin || "",
        state_code: customer.state_code || "",
        customer_category: customer.customer_category || "RETAIL",
        credit_limit: String(customer.credit_limit ?? "0.00"),
        payment_terms: customer.payment_terms || "",
        address: customer.address || "",
        is_active: customer.is_active ?? true,
      });
    } else {
      setForm(EMPTY);
    }
    setError("");
  }, [customer]);

  async function handleSubmit(e) {
    e.preventDefault();
    setError("");
    if (!form.name.trim()) {
      setError("Customer name is required.");
      return;
    }
    const gstClean = form.gstin.trim().toUpperCase();
    const stateClean = form.state_code.trim();
    if (gstClean && gstClean.length !== 15) {
      setError("GSTIN must be 15 characters when specified.");
      return;
    }

    const payload = {
      name: form.name.trim(),
      phone: form.phone.trim() || null,
      email: form.email.trim() || null,
      business_name: form.business_name.trim() || null,
      gstin: gstClean || null,
      state_code: stateClean || null,
      customer_category: form.customer_category,
      credit_limit: Number(form.credit_limit || 0).toFixed(2),
      payment_terms: form.payment_terms.trim() || null,
      address: form.address.trim() || null,
      is_active: Boolean(form.is_active),
    };
    if (!isEdit && form.customer_code.trim()) {
      payload.customer_code = form.customer_code.trim().toUpperCase();
    }

    setSaving(true);
    try {
      const saved = isEdit
        ? await apiRequest(`/api/billing/customers/${customer.id}`, {
            method: "PATCH",
            body: payload,
          })
        : await apiRequest("/api/billing/customers", {
            method: "POST",
            body: payload,
          });
      onSaved(saved);
    } catch (err) {
      setError(err.message || "Unable to save customer.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true">
      <div className="modal-panel" style={{ maxWidth: 640 }}>
        <div className="modal-header">
          <h3>{isEdit ? `Edit Customer (${customer.customer_code})` : "Add New Customer"}</h3>
          <button type="button" className="btn btn-secondary btn-sm" onClick={onClose}>
            <X size={16} />
          </button>
        </div>

        <form onSubmit={handleSubmit}>
          <div className="modal-body">
            {error && (
              <div className="alert alert-error">
                <AlertCircle size={16} />
                <span>{error}</span>
              </div>
            )}

            <div className="form-grid-2">
              <div className="field">
                <label>Customer Name *</label>
                <input
                  className="input"
                  value={form.name}
                  onChange={(e) => setForm((f) => ({ ...f, name: e.target.value }))}
                  placeholder="e.g. Ramesh Patil"
                  required
                />
              </div>
              <div className="field">
                <label>Business / Farm Name</label>
                <input
                  className="input"
                  value={form.business_name}
                  onChange={(e) => setForm((f) => ({ ...f, business_name: e.target.value }))}
                  placeholder="Optional trade name"
                />
              </div>

              <div className="field">
                <label>Phone</label>
                <input
                  className="input"
                  value={form.phone}
                  onChange={(e) => setForm((f) => ({ ...f, phone: e.target.value }))}
                  placeholder="+91 ..."
                />
              </div>
              <div className="field">
                <label>Email</label>
                <input
                  type="email"
                  className="input"
                  value={form.email}
                  onChange={(e) => setForm((f) => ({ ...f, email: e.target.value }))}
                  placeholder="Optional email"
                />
              </div>

              <div className="field">
                <label>GSTIN</label>
                <input
                  className="input"
                  maxLength={15}
                  value={form.gstin}
                  onChange={(e) => {
                    const g = e.target.value.toUpperCase();
                    setForm((f) => ({
                      ...f,
                      gstin: g,
                      state_code:
                        g.length >= 2 && /^[0-9]{2}/.test(g) ? g.slice(0, 2) : f.state_code,
                    }));
                  }}
                  placeholder="15-character GSTIN"
                />
              </div>
              <div className="form-grid-2">
                <div className="field">
                  <label>State Code</label>
                  <input
                    className="input num"
                    maxLength={2}
                    value={form.state_code}
                    onChange={(e) => setForm((f) => ({ ...f, state_code: e.target.value }))}
                    placeholder="e.g. 29"
                  />
                </div>
                <div className="field">
                  <label>Category *</label>
                  <select
                    className="select"
                    value={form.customer_category}
                    onChange={(e) =>
                      setForm((f) => ({ ...f, customer_category: e.target.value }))
                    }
                  >
                    <option value="RETAIL">Retail / Farmer</option>
                    <option value="WHOLESALE">Wholesale</option>
                    <option value="DEALER">Sub-Dealer</option>
                    <option value="INSTITUTIONAL">Institutional</option>
                  </select>
                </div>
              </div>

              <div className="field">
                <label>Credit Limit (₹)</label>
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  className="input num"
                  value={form.credit_limit}
                  onChange={(e) => setForm((f) => ({ ...f, credit_limit: e.target.value }))}
                />
              </div>
              <div className="field">
                <label>Payment Terms</label>
                <input
                  className="input"
                  value={form.payment_terms}
                  onChange={(e) => setForm((f) => ({ ...f, payment_terms: e.target.value }))}
                  placeholder="e.g. Cash or Net 15 Days"
                />
              </div>
            </div>

            <div className="field">
              <label>Address</label>
              <input
                className="input"
                value={form.address}
                onChange={(e) => setForm((f) => ({ ...f, address: e.target.value }))}
                placeholder="Village, Taluka, District, State"
              />
            </div>

            <div className="checkbox-row">
              <label className="checkbox-label">
                <input
                  type="checkbox"
                  checked={form.is_active}
                  onChange={(e) => setForm((f) => ({ ...f, is_active: e.target.checked }))}
                />
                <span>Customer account is active</span>
              </label>
            </div>
          </div>

          <div className="modal-footer">
            <button type="button" className="btn btn-secondary" onClick={onClose} disabled={saving}>
              Cancel
            </button>
            <button type="submit" className="btn btn-primary" disabled={saving}>
              {saving ? "Saving..." : isEdit ? "Update Customer" : "Create Customer"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
