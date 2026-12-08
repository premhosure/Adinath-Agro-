import { useState } from "react";
import { AlertCircle, X } from "lucide-react";
import { apiRequest } from "../../api/client";

export default function ExpenseCategoryModal({ category, expenseAccounts = [], onClose, onSaved }) {
  const [name, setName] = useState(category?.name || "");
  const [description, setDescription] = useState(category?.description || "");
  const [accountId, setAccountId] = useState(
    category?.account_id || expenseAccounts[0]?.id || ""
  );
  const [defaultGstRate, setDefaultGstRate] = useState(
    category?.default_gst_rate !== undefined ? String(category.default_gst_rate) : "0.00"
  );
  const [defaultItcEligible, setDefaultItcEligible] = useState(
    Boolean(category?.default_itc_eligible)
  );
  const [isActive, setIsActive] = useState(
    category ? Boolean(category.is_active) : true
  );
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  async function handleSubmit(e) {
    e.preventDefault();
    setError("");
    if (!name.trim() || name.trim().length < 2) {
      setError("Category name must be at least 2 characters.");
      return;
    }
    if (!accountId) {
      setError("Select an expense ledger account from the Chart of Accounts.");
      return;
    }
    setSaving(true);
    try {
      const payload = {
        name: name.trim(),
        description: description.trim() || null,
        account_id: accountId,
        default_gst_rate: Number(defaultGstRate || 0).toFixed(2),
        default_itc_eligible: defaultItcEligible,
      };
      let saved;
      if (category) {
        saved = await apiRequest(`/api/expenses/categories/${category.id}`, {
          method: "PATCH",
          body: { ...payload, is_active: isActive },
        });
      } else {
        saved = await apiRequest("/api/expenses/categories", {
          method: "POST",
          body: payload,
        });
      }
      onSaved(saved);
    } catch (err) {
      setError(err.message || "Unable to save expense category.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true">
      <div className="modal-panel" style={{ maxWidth: 560 }}>
        <div className="modal-header">
          <h3>{category ? "Edit Expense Category" : "New Expense Category"}</h3>
          <button type="button" className="btn btn-secondary btn-sm" onClick={onClose}>
            <X size={16} />
          </button>
        </div>

        <form onSubmit={handleSubmit}>
          <div className="modal-body" style={{ gap: 12 }}>
            {error && (
              <div className="alert alert-error">
                <AlertCircle size={16} />
                <span>{error}</span>
              </div>
            )}

            <div className="field">
              <label>Category Name *</label>
              <input
                className="input"
                placeholder="e.g. Cold Storage Maintenance"
                value={name}
                onChange={(e) => setName(e.target.value)}
                required
              />
            </div>

            <div className="field">
              <label>Mapped GL Expense Account *</label>
              <select
                className="select"
                value={accountId}
                onChange={(e) => setAccountId(e.target.value)}
                required
              >
                <option value="">Select expense ledger account...</option>
                {expenseAccounts.map((acc) => (
                  <option key={acc.id} value={acc.id}>
                    {acc.code} — {acc.name}
                  </option>
                ))}
              </select>
            </div>

            <div className="form-grid-2">
              <div className="field">
                <label>Default GST Rate (%)</label>
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  max="100"
                  className="input num"
                  value={defaultGstRate}
                  onChange={(e) => setDefaultGstRate(e.target.value)}
                />
              </div>
              <div className="field" style={{ justifyContent: "flex-end" }}>
                <label className="checkbox-label" style={{ paddingTop: 18 }}>
                  <input
                    type="checkbox"
                    checked={defaultItcEligible}
                    onChange={(e) => setDefaultItcEligible(e.target.checked)}
                  />
                  <span>Default ITC Eligible</span>
                </label>
              </div>
            </div>

            <div className="field">
              <label>Description</label>
              <input
                className="input"
                placeholder="Optional accounting / usage description"
                value={description}
                onChange={(e) => setDescription(e.target.value)}
              />
            </div>

            {category && (
              <label className="checkbox-label">
                <input
                  type="checkbox"
                  checked={isActive}
                  onChange={(e) => setIsActive(e.target.checked)}
                />
                <span>Category Active</span>
              </label>
            )}
          </div>

          <div className="modal-footer">
            <button type="button" className="btn btn-secondary" onClick={onClose} disabled={saving}>
              Cancel
            </button>
            <button type="submit" className="btn btn-primary" disabled={saving}>
              {saving ? "Saving..." : category ? "Update Category" : "Create Category"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
