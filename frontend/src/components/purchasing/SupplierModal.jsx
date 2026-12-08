import { useEffect, useState } from "react";
import { AlertCircle, X } from "lucide-react";

const GSTIN_REGEX = /^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z]{1}[1-9A-Z]{1}Z[0-9A-Z]{1}$/;

const INITIAL_FORM = {
  supplier_code: "",
  name: "",
  business_name: "",
  contact_person: "",
  phone: "",
  email: "",
  address: "",
  gstin: "",
  state_code: "",
  credit_limit: "0.00",
  payment_terms: "Net 30",
  is_active: true,
};

export default function SupplierModal({ isOpen, onClose, onSave, supplier = null }) {
  const isEditing = Boolean(supplier);
  const [form, setForm] = useState(INITIAL_FORM);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!isOpen) return;
    setError("");
    if (supplier) {
      setForm({
        supplier_code: supplier.supplier_code || "",
        name: supplier.name || "",
        business_name: supplier.business_name || "",
        contact_person: supplier.contact_person || "",
        phone: supplier.phone || "",
        email: supplier.email || "",
        address: supplier.address || "",
        gstin: supplier.gstin || "",
        state_code: supplier.state_code || "",
        credit_limit: String(supplier.credit_limit ?? "0.00"),
        payment_terms: supplier.payment_terms || "",
        is_active: Boolean(supplier.is_active),
      });
    } else {
      setForm(INITIAL_FORM);
    }
  }, [isOpen, supplier]);

  if (!isOpen) return null;

  function handleChange(e) {
    const { name, value, type, checked } = e.target;
    setForm((prev) => {
      if (name === "gstin") {
        const up = value.toUpperCase();
        const inferredState =
          /^[0-9]{2}/.test(up) && (!prev.state_code || prev.state_code === prev.gstin.slice(0, 2))
            ? up.slice(0, 2)
            : prev.state_code;
        return { ...prev, gstin: up, state_code: inferredState };
      }
      return { ...prev, [name]: type === "checkbox" ? checked : value };
    });
  }

  async function handleSubmit(e) {
    e.preventDefault();
    if (!form.name.trim() || form.name.trim().length < 2) {
      setError("Supplier name must be at least 2 characters.");
      return;
    }
    const gstinClean = form.gstin.trim().toUpperCase();
    if (gstinClean && !GSTIN_REGEX.test(gstinClean)) {
      setError("Enter a valid 15-character GSTIN (e.g. 29ABCDE1234F1Z5) or leave blank.");
      return;
    }
    const stateClean = form.state_code.trim();
    if (stateClean && !/^[0-9]{2}$/.test(stateClean)) {
      setError("State code must be a 2-digit GST numeric code.");
      return;
    }
    if (gstinClean && stateClean && gstinClean.slice(0, 2) !== stateClean) {
      setError("State code must match the first 2 digits of GSTIN.");
      return;
    }
    const creditNum = Number(form.credit_limit || 0);
    if (!Number.isFinite(creditNum) || creditNum < 0) {
      setError("Credit limit must be 0 or greater.");
      return;
    }

    setError("");
    setSubmitting(true);
    const payload = {
      name: form.name.trim(),
      business_name: form.business_name.trim() || null,
      contact_person: form.contact_person.trim() || null,
      phone: form.phone.trim() || null,
      email: form.email.trim() || null,
      address: form.address.trim() || null,
      gstin: gstinClean || null,
      state_code: stateClean || null,
      credit_limit: form.credit_limit === "" ? "0.00" : form.credit_limit,
      payment_terms: form.payment_terms.trim() || null,
      is_active: form.is_active,
    };
    if (!isEditing && form.supplier_code.trim()) {
      payload.supplier_code = form.supplier_code.trim().toUpperCase();
    }

    try {
      await onSave(payload);
      onClose();
    } catch (err) {
      setError(err.message || "Unable to save supplier.");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true">
      <div className="modal-panel">
        <div className="modal-header">
          <h3>{isEditing ? `Edit Supplier — ${supplier.supplier_code}` : "Add New Supplier"}</h3>
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={onClose}
            aria-label="Close supplier modal"
          >
            <X size={16} />
          </button>
        </div>

        <form onSubmit={handleSubmit} noValidate>
          <div className="modal-body">
            {error && (
              <div className="alert alert-error">
                <AlertCircle size={16} />
                <span>{error}</span>
              </div>
            )}

            <div className="form-grid-3">
              {!isEditing && (
                <div className="field">
                  <label htmlFor="sup-code">Supplier Code</label>
                  <input
                    id="sup-code"
                    name="supplier_code"
                    className="input"
                    value={form.supplier_code}
                    onChange={handleChange}
                    placeholder="Auto (e.g. SUP-0001)"
                  />
                </div>
              )}

              <div className="field">
                <label htmlFor="sup-name">Supplier Name *</label>
                <input
                  id="sup-name"
                  name="name"
                  className="input"
                  value={form.name}
                  onChange={handleChange}
                  placeholder="e.g. IFFCO Agro Distributors"
                  required
                />
              </div>

              <div className="field">
                <label htmlFor="sup-business">Business / Legal Name</label>
                <input
                  id="sup-business"
                  name="business_name"
                  className="input"
                  value={form.business_name}
                  onChange={handleChange}
                  placeholder="Registered company name"
                />
              </div>
            </div>

            <div className="form-grid-3">
              <div className="field">
                <label htmlFor="sup-contact">Contact Person</label>
                <input
                  id="sup-contact"
                  name="contact_person"
                  className="input"
                  value={form.contact_person}
                  onChange={handleChange}
                  placeholder="Primary contact"
                />
              </div>

              <div className="field">
                <label htmlFor="sup-phone">Phone</label>
                <input
                  id="sup-phone"
                  name="phone"
                  className="input"
                  value={form.phone}
                  onChange={handleChange}
                  placeholder="+91..."
                />
              </div>

              <div className="field">
                <label htmlFor="sup-email">Email</label>
                <input
                  id="sup-email"
                  name="email"
                  type="email"
                  className="input"
                  value={form.email}
                  onChange={handleChange}
                  placeholder="orders@supplier.com"
                />
              </div>
            </div>

            <div className="form-grid-3">
              <div className="field">
                <label htmlFor="sup-gstin">GSTIN</label>
                <input
                  id="sup-gstin"
                  name="gstin"
                  maxLength={15}
                  className="input num"
                  value={form.gstin}
                  onChange={handleChange}
                  placeholder="e.g. 29AABC1234F1Z5"
                />
              </div>

              <div className="field">
                <label htmlFor="sup-state">State Code (2 Digits)</label>
                <input
                  id="sup-state"
                  name="state_code"
                  maxLength={2}
                  className="input num"
                  value={form.state_code}
                  onChange={handleChange}
                  placeholder="e.g. 29"
                />
              </div>

              <div className="field">
                <label htmlFor="sup-credit">Credit Limit (₹)</label>
                <input
                  id="sup-credit"
                  name="credit_limit"
                  type="number"
                  step="0.01"
                  min="0"
                  className="input num"
                  value={form.credit_limit}
                  onChange={handleChange}
                />
              </div>
            </div>

            <div className="form-grid-2">
              <div className="field">
                <label htmlFor="sup-terms">Payment Terms</label>
                <input
                  id="sup-terms"
                  name="payment_terms"
                  className="input"
                  value={form.payment_terms}
                  onChange={handleChange}
                  placeholder="e.g. Net 30 / Cash on Delivery"
                />
              </div>

              <div className="field">
                <label htmlFor="sup-addr">Address</label>
                <input
                  id="sup-addr"
                  name="address"
                  className="input"
                  value={form.address}
                  onChange={handleChange}
                  placeholder="City, State, PIN"
                />
              </div>
            </div>

            <div className="checkbox-row">
              <label className="checkbox-label">
                <input
                  type="checkbox"
                  name="is_active"
                  checked={form.is_active}
                  onChange={handleChange}
                />
                Active supplier
              </label>
            </div>
          </div>

          <div className="modal-footer">
            <button type="button" className="btn btn-secondary" onClick={onClose}>
              Cancel
            </button>
            <button type="submit" className="btn btn-primary" disabled={submitting}>
              {submitting ? "Saving..." : isEditing ? "Save Changes" : "Create Supplier"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
