import { FileSpreadsheet, X } from "lucide-react";
import BulkImportPanel from "./inventory/BulkImportPanel";

export default function ProductImportModal({ isOpen, onClose, onImported }) {
  if (!isOpen) return null;

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label="Import Catalog Preview">
      <div className="modal-panel" style={{ maxWidth: 1080 }}>
        <div className="modal-header">
          <div>
            <h3 style={{ margin: 0, display: "flex", alignItems: "center", gap: 8 }}>
              <FileSpreadsheet size={18} />
              Safe Product Catalog Import — CSV, Excel &amp; 110-Entry PDF
            </h3>
            <div style={{ fontSize: "0.78rem", color: "var(--text-muted)", marginTop: 2 }}>
              Product Masters Only (Opening Stock = 0.000) · Non-Overwriting &amp; Duplicate Protected
            </div>
          </div>
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={onClose}
            aria-label="Close catalog import modal"
          >
            <X size={16} />
          </button>
        </div>

        <div className="modal-body">
          <BulkImportPanel onImported={onImported} />
        </div>

        <div className="modal-footer">
          <button type="button" className="btn btn-secondary" onClick={onClose}>
            Close
          </button>
        </div>
      </div>
    </div>
  );
}
