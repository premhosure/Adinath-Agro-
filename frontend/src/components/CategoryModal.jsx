import { useEffect, useState } from "react";
import { AlertCircle, Edit2, Power, Trash2, X } from "lucide-react";
import { apiRequest } from "../api/client";

export default function CategoryModal({
  isOpen,
  onClose,
  categories,
  onCategoriesChanged,
}) {
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [editingId, setEditingId] = useState(null);
  const [submitting, setSubmitting] = useState(false);
  const [busyId, setBusyId] = useState(null);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!isOpen) return;
    setError("");
    setName("");
    setDescription("");
    setEditingId(null);
  }, [isOpen]);

  if (!isOpen) return null;

  function startEdit(cat) {
    setError("");
    setEditingId(cat.id);
    setName(cat.name);
    setDescription(cat.description || "");
  }

  function cancelEdit() {
    setError("");
    setEditingId(null);
    setName("");
    setDescription("");
  }

  async function handleSubmit(event) {
    event.preventDefault();
    if (!name.trim()) {
      setError("Category name is required.");
      return;
    }

    setError("");
    setSubmitting(true);
    try {
      const payload = {
        name: name.trim(),
        description: description.trim() || null,
      };
      if (editingId) {
        await apiRequest(`/api/inventory/categories/${editingId}`, {
          method: "PATCH",
          body: payload,
        });
      } else {
        await apiRequest("/api/inventory/categories", {
          method: "POST",
          body: payload,
        });
      }
      cancelEdit();
      await onCategoriesChanged();
    } catch (err) {
      setError(err.message || "Unable to save category.");
    } finally {
      setSubmitting(false);
    }
  }

  async function handleToggleCategory(cat) {
    setError("");
    setBusyId(cat.id);
    try {
      await apiRequest(`/api/inventory/categories/${cat.id}`, {
        method: "PATCH",
        body: { is_active: !cat.is_active },
      });
      await onCategoriesChanged();
    } catch (err) {
      setError(err.message || "Unable to update category status.");
    } finally {
      setBusyId(null);
    }
  }

  async function handleDeleteCategory(cat) {
    setError("");
    setBusyId(cat.id);
    try {
      await apiRequest(`/api/inventory/categories/${cat.id}`, {
        method: "DELETE",
      });
      if (editingId === cat.id) {
        cancelEdit();
      }
      await onCategoriesChanged();
    } catch (err) {
      setError(err.message || "Unable to delete category.");
    } finally {
      setBusyId(null);
    }
  }

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true">
      <div className="modal-panel" style={{ maxWidth: 680 }}>
        <div className="modal-header">
          <h3>Product Categories</h3>
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={onClose}
            aria-label="Close category modal"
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

          <form
            onSubmit={handleSubmit}
            style={{
              border: "1px solid var(--border-subtle)",
              borderRadius: "var(--radius-md)",
              padding: 14,
              background: "var(--bg-subtle)",
              display: "grid",
              gap: 10,
            }}
            noValidate
          >
            <div className="form-grid-2">
              <div className="field">
                <label htmlFor="cat-name">
                  {editingId ? "Edit Category Name *" : "New Category Name *"}
                </label>
                <input
                  id="cat-name"
                  className="input"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="e.g. Fertilizer, Seeds, Pesticide"
                  required
                />
              </div>

              <div className="field">
                <label htmlFor="cat-desc">Description</label>
                <input
                  id="cat-desc"
                  className="input"
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  placeholder="Optional description"
                />
              </div>
            </div>

            <div className="header-actions" style={{ justifyContent: "flex-end" }}>
              {editingId && (
                <button type="button" className="btn btn-secondary btn-sm" onClick={cancelEdit}>
                  Cancel Edit
                </button>
              )}
              <button type="submit" className="btn btn-primary btn-sm" disabled={submitting}>
                {submitting
                  ? "Saving..."
                  : editingId
                    ? "Save Category"
                    : "Add Category"}
              </button>
            </div>
          </form>

          <div className="table-wrap">
            {categories.length === 0 ? (
              <div className="empty-state">No categories created yet.</div>
            ) : (
              <table className="erp-table">
                <thead>
                  <tr>
                    <th>Name</th>
                    <th>Description</th>
                    <th className="text-right">Products</th>
                    <th>Status</th>
                    <th className="text-center">Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {categories.map((cat) => (
                    <tr key={cat.id}>
                      <td style={{ fontWeight: 600 }}>{cat.name}</td>
                      <td style={{ color: "var(--text-muted)" }}>
                        {cat.description || "—"}
                      </td>
                      <td className="text-right num">{cat.product_count ?? 0}</td>
                      <td>
                        <span
                          className={`badge ${
                            cat.is_active ? "badge-success" : "badge-neutral"
                          }`}
                        >
                          {cat.is_active ? "Active" : "Inactive"}
                        </span>
                      </td>
                      <td className="text-center">
                        <div className="table-actions-cell">
                          <button
                            type="button"
                            className="icon-btn"
                            title={`Edit ${cat.name}`}
                            disabled={busyId === cat.id}
                            onClick={() => startEdit(cat)}
                          >
                            <Edit2 size={14} />
                          </button>
                          <button
                            type="button"
                            className={`icon-btn ${
                              cat.is_active ? "icon-btn-danger" : "icon-btn-success"
                            }`}
                            title={
                              cat.is_active
                                ? `Deactivate ${cat.name}`
                                : `Activate ${cat.name}`
                            }
                            disabled={busyId === cat.id}
                            onClick={() => handleToggleCategory(cat)}
                          >
                            <Power size={14} />
                          </button>
                          <button
                            type="button"
                            className="icon-btn icon-btn-danger"
                            title={
                              cat.product_count > 0
                                ? "Categories with products cannot be deleted"
                                : `Delete ${cat.name}`
                            }
                            disabled={busyId === cat.id || (cat.product_count ?? 0) > 0}
                            onClick={() => handleDeleteCategory(cat)}
                          >
                            <Trash2 size={14} />
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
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
