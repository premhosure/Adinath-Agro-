import { useState } from "react";
import { AlertCircle, X } from "lucide-react";

export default function ConfirmDialog({
  isOpen,
  title,
  message,
  confirmLabel = "Confirm",
  confirmVariant = "primary",
  requireReason = false,
  reasonLabel = "Reason",
  busy = false,
  onCancel,
  onConfirm,
}) {
  const [reason, setReason] = useState("");
  const [localError, setLocalError] = useState("");

  if (!isOpen) return null;

  function handleConfirm() {
    if (requireReason && reason.trim().length < 2) {
      setLocalError(`Please enter a valid ${reasonLabel.toLowerCase()}.`);
      return;
    }
    setLocalError("");
    onConfirm(reason.trim());
    setReason("");
  }

  function handleClose() {
    setLocalError("");
    setReason("");
    onCancel();
  }

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true">
      <div className="modal-panel" style={{ maxWidth: 460 }}>
        <div className="modal-header">
          <h3>{title}</h3>
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={handleClose}
            aria-label="Close dialog"
          >
            <X size={16} />
          </button>
        </div>

        <div className="modal-body">
          <p style={{ margin: 0, fontSize: "0.9rem", color: "var(--text-primary)", lineHeight: 1.5 }}>
            {message}
          </p>

          {localError && (
            <div className="alert alert-error">
              <AlertCircle size={16} />
              <span>{localError}</span>
            </div>
          )}

          {requireReason && (
            <div className="field">
              <label htmlFor="confirm-reason">{reasonLabel} *</label>
              <input
                id="confirm-reason"
                className="input"
                value={reason}
                onChange={(e) => setReason(e.target.value)}
                placeholder={`Enter ${reasonLabel.toLowerCase()}...`}
              />
            </div>
          )}
        </div>

        <div className="modal-footer">
          <button type="button" className="btn btn-secondary" onClick={handleClose} disabled={busy}>
            Cancel
          </button>
          <button
            type="button"
            className={`btn ${confirmVariant === "danger" ? "btn-danger" : "btn-primary"}`}
            onClick={handleConfirm}
            disabled={busy}
          >
            {busy ? "Processing..." : confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}
