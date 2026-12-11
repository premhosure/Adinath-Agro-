import { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  Download,
  FileSpreadsheet,
  History,
  Loader2,
  Search,
  Upload,
} from "lucide-react";
import { apiDownload, apiRequest } from "../../api/client";
import ConfirmDialog from "../ConfirmDialog";
import { formatPrice, formatQuantity } from "../../utils/formatters";
import { computeCatalogImportEligibility } from "../../utils/inventoryHelpers";

export default function BulkImportPanel({ onImported, initialView = "import" }) {
  const fileInputRef = useRef(null);
  const commitLockRef = useRef(false);
  const [subView, setSubView] = useState(initialView); // 'import' | 'history'
  const [sourceMode, setSourceMode] = useState("pdf_catalog_110"); // 'pdf_catalog_110' | 'custom'
  const [sourceDocument, setSourceDocument] = useState("");
  const [customSourceRows, setCustomSourceRows] = useState(null);

  const [preview, setPreview] = useState(null);
  const [loading, setLoading] = useState(false);
  const [committing, setCommitting] = useState(false);
  const [error, setError] = useState("");
  const [filterMode, setFilterMode] = useState("all");
  const [searchText, setSearchText] = useState("");
  const [includeReviewRows, setIncludeReviewRows] = useState(true);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [commitResult, setCommitResult] = useState(null);

  const [historyItems, setHistoryItems] = useState([]);
  const [historyLoading, setHistoryLoading] = useState(false);

  async function loadPdfPreview() {
    setError("");
    setCommitResult(null);
    setSourceMode("pdf_catalog_110");
    setCustomSourceRows(null);
    setSourceDocument("");
    setLoading(true);
    try {
      const data = await apiRequest("/api/inventory/products/import/preview", {
        method: "POST",
        body: { source: "pdf_catalog_110" },
      });
      setPreview(data);
    } catch (err) {
      setError(err?.message || "Failed to load 110-product PDF catalog preview.");
    } finally {
      setLoading(false);
    }
  }

  async function loadImportHistory() {
    setHistoryLoading(true);
    try {
      const res = await apiRequest("/api/inventory/products/import/history", {
        params: { page: 1, page_size: 25 },
      });
      setHistoryItems(res.items || []);
    } catch (err) {
      setError(err?.message || "Failed to load catalog import history.");
    } finally {
      setHistoryLoading(false);
    }
  }

  useEffect(() => {
    loadPdfPreview();
  }, []);

  useEffect(() => {
    if (subView === "history") {
      loadImportHistory();
    }
  }, [subView]);

  async function handleFileUpload(event) {
    const file = event.target.files?.[0];
    if (!file) return;
    setError("");
    setCommitResult(null);
    setLoading(true);
    try {
      const fd = new FormData();
      fd.append("file", file);
      const data = await apiRequest("/api/inventory/products/import/upload-preview", {
        method: "POST",
        body: fd,
      });
      const extracted = (data.rows || []).map((r) => ({
        source_serial_no: r.source_serial_no,
        requested_sku: r.target_sku,
        original_description: r.original_description,
        hsn_sac: r.hsn_sac,
        gst_rate: r.gst_rate,
        historical_qty: r.historical_qty,
        original_unit: r.original_unit,
        rate_incl_tax: r.rate_incl_tax,
        rate_excl_tax: r.rate_excl_tax,
        source_amount: r.source_amount,
        handwritten_selling_price: r.handwritten_selling_price,
        suggested_category: r.target_category_name,
        is_tax_inclusive: r.is_tax_inclusive,
        validation_errors: r.invalid_reasons || [],
      }));
      setSourceMode("custom");
      setSourceDocument(data.summary?.source_document || file.name);
      setCustomSourceRows(extracted);
      setPreview(data);
      setSubView("import");
    } catch (err) {
      setError(err?.message || "Failed to parse uploaded spreadsheet.");
    } finally {
      setLoading(false);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  }

  const filteredRows = useMemo(() => {
    const rows = preview?.rows || [];
    const q = searchText.trim().toLowerCase();
    return rows.filter((row) => {
      if (filterMode === "create" && row.action !== "CREATE") return false;
      if (filterMode === "review" && !row.review_required) return false;
      if (filterMode === "duplicate" && row.action !== "DUPLICATE") return false;
      if (filterMode === "existing" && row.action !== "SKIP_EXISTING") return false;
      if (filterMode === "invalid" && row.action !== "INVALID") return false;
      if (!q) return true;
      return (
        String(row.source_serial_no).includes(q) ||
        row.original_description.toLowerCase().includes(q) ||
        row.target_sku.toLowerCase().includes(q) ||
        (row.hsn_sac || "").toLowerCase().includes(q) ||
        row.target_category_name.toLowerCase().includes(q)
      );
    });
  }, [preview, filterMode, searchText]);

  const summary = preview?.summary;
  const eligibility = useMemo(
    () => computeCatalogImportEligibility(preview, includeReviewRows),
    [preview, includeReviewRows]
  );
  const eligibleCount = eligibility.eligibleCount;

  async function handleCommit() {
    if (commitLockRef.current || eligibleCount === 0) return;
    commitLockRef.current = true;
    setConfirmOpen(false);
    setCommitting(true);
    setError("");
    try {
      const body =
        sourceMode === "custom" && customSourceRows
          ? {
              source: "custom",
              source_document: sourceDocument || "spreadsheet_upload",
              rows: customSourceRows,
              confirmed: true,
              include_review_rows: includeReviewRows,
            }
          : {
              source: "pdf_catalog_110",
              confirmed: true,
              include_review_rows: includeReviewRows,
            };
      const res = await apiRequest("/api/inventory/products/import/commit", {
        method: "POST",
        body,
      });
      setCommitResult(res);
      const previewBody =
        sourceMode === "custom" && customSourceRows
          ? {
              source: "custom",
              source_document: sourceDocument || "spreadsheet_upload",
              rows: customSourceRows,
            }
          : { source: "pdf_catalog_110" };
      const refreshedPreview = await apiRequest("/api/inventory/products/import/preview", {
        method: "POST",
        body: previewBody,
      });
      setPreview(refreshedPreview);
      if (onImported) await onImported(res);
    } catch (err) {
      setError(err?.message || "Failed to commit catalog import.");
    } finally {
      commitLockRef.current = false;
      setCommitting(false);
    }
  }

  return (
    <div style={{ display: "grid", gap: 14 }}>
      <div style={{ display: "flex", flexWrap: "wrap", justifyContent: "space-between", gap: 10, alignItems: "center" }}>
        <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
          <button
            type="button"
            className={`btn ${subView === "import" ? "btn-primary" : "btn-secondary"} btn-sm`}
            onClick={() => setSubView("import")}
          >
            <FileSpreadsheet size={14} />
            Preview &amp; Import
          </button>
          <button
            type="button"
            className={`btn ${subView === "history" ? "btn-primary" : "btn-secondary"} btn-sm`}
            onClick={() => setSubView("history")}
          >
            <History size={14} />
            Import History
          </button>
        </div>

        <div style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center" }}>
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={() => apiDownload("/api/inventory/products/import/template.csv", {}, "adinath-catalog-import-template.csv")}
          >
            <Download size={14} />
            CSV Template
          </button>
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={() => apiDownload("/api/inventory/products/import/template.xlsx", {}, "adinath-catalog-import-template.xlsx")}
          >
            <Download size={14} />
            Excel Template
          </button>
          <input
            ref={fileInputRef}
            type="file"
            accept=".csv,.xlsx"
            style={{ display: "none" }}
            onChange={handleFileUpload}
          />
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={() => fileInputRef.current?.click()}
          >
            <Upload size={14} />
            Upload CSV / Excel
          </button>
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={loadPdfPreview}
          >
            Load 110-Entry PDF
          </button>
        </div>
      </div>

      {error && (
        <div className="alert alert-error">
          <AlertCircle size={16} />
          <span>{error}</span>
        </div>
      )}

      {commitResult && (
        <div
          style={{
            background: commitResult.failed_count > 0 ? "#FFFBEB" : "#ECFDF5",
            borderColor: commitResult.failed_count > 0 ? "#FDE68A" : "#A7F3D0",
            color: commitResult.failed_count > 0 ? "#92400E" : "#065F46",
            display: "grid",
            gap: 8,
            padding: "10px 12px",
            borderRadius: "var(--radius-sm)",
            border: "1px solid",
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <CheckCircle2 size={16} />
            <span>
              Import summary: <strong>{commitResult.created_count}</strong> created (0.000 opening stock),{" "}
              <strong>{commitResult.skipped_existing_count}</strong> existing preserved,{" "}
              <strong>{commitResult.skipped_duplicate_count}</strong> duplicate skipped,{" "}
              <strong>{commitResult.skipped_review_count}</strong> review skipped,{" "}
              <strong>{commitResult.skipped_invalid_count || 0}</strong> invalid skipped,{" "}
              <strong>{commitResult.failed_count}</strong> failed.
            </span>
          </div>
          {(commitResult.results || []).some((r) =>
            ["FAILED", "SKIPPED_INVALID", "SKIPPED_REVIEW"].includes(r.status)
          ) && (
            <div style={{ fontSize: "0.78rem", background: "#FFFFFF", borderRadius: 4, padding: 8, border: "1px solid var(--border-subtle)" }}>
              <strong>Row-level Outcomes Requiring Attention:</strong>
              <ul style={{ margin: "4px 0 0 18px", padding: 0 }}>
                {commitResult.results
                  .filter((r) => ["FAILED", "SKIPPED_INVALID", "SKIPPED_REVIEW"].includes(r.status))
                  .slice(0, 20)
                  .map((r) => (
                    <li key={`${r.source_serial_no}-${r.target_sku}-${r.status}`}>
                      <span className="num">Sl. #{r.source_serial_no} ({r.target_sku})</span> [{r.status}]: {r.message}
                    </li>
                  ))}
              </ul>
            </div>
          )}
        </div>
      )}

      {subView === "history" ? (
        <div className="table-wrap" style={{ border: "1px solid var(--border-subtle)", borderRadius: "var(--radius-sm)" }}>
          {historyLoading ? (
            <div className="empty-state">
              <span className="loading-inline">
                <Loader2 size={16} className="spin" />
                Loading import history...
              </span>
            </div>
          ) : historyItems.length === 0 ? (
            <div className="empty-state">No catalog import commits have been recorded yet.</div>
          ) : (
            <table className="erp-table">
              <thead>
                <tr>
                  <th>Date &amp; Time</th>
                  <th>Source Document</th>
                  <th>Imported By</th>
                  <th className="text-right">Total</th>
                  <th className="text-right">Created</th>
                  <th className="text-right">Duplicates</th>
                  <th className="text-right">Existing</th>
                  <th className="text-right">Review Flagged</th>
                  <th>Stock Policy</th>
                </tr>
              </thead>
              <tbody>
                {historyItems.map((h) => (
                  <tr key={h.id}>
                    <td className="num">{new Date(h.created_at).toLocaleString()}</td>
                    <td style={{ fontWeight: 500, maxWidth: 260, wordBreak: "break-word" }}>{h.source_document}</td>
                    <td>{h.imported_by_name}</td>
                    <td className="text-right num">{h.total_rows}</td>
                    <td className="text-right num" style={{ fontWeight: 600, color: "#065F46" }}>
                      {h.created_count}
                    </td>
                    <td className="text-right num">{h.skipped_duplicate_count}</td>
                    <td className="text-right num">{h.skipped_existing_count}</td>
                    <td className="text-right num">{h.review_required_created_count}</td>
                    <td>
                      <span className="badge badge-neutral">{h.opening_stock_policy}</span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      ) : loading ? (
        <div className="empty-state">
          <span className="loading-inline">
            <Loader2 size={16} className="spin" />
            Analyzing catalog rows against PostgreSQL...
          </span>
        </div>
      ) : summary ? (
        <>
          <div style={{ fontSize: "0.78rem", color: "var(--text-muted)" }}>
            Active Preview Source: <strong>{summary.source_document}</strong> · Opening Stock Policy:{" "}
            <strong>0.000 (Product Masters Only)</strong>
          </div>

          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fit, minmax(145px, 1fr))",
              gap: 10,
            }}
          >
            <div className="detail-item">
              <div className="detail-label">Source Rows</div>
              <div className="detail-value num">{summary.total_rows}</div>
            </div>
            <div className="detail-item">
              <div className="detail-label">New Eligible</div>
              <div className="detail-value num" style={{ color: "#123B63" }}>
                {eligibleCount} ({eligibility.newCleanCount} clean + {eligibility.newReviewCount} review)
              </div>
            </div>
            <div className="detail-item">
              <div className="detail-label">Duplicates Skipped</div>
              <div className="detail-value num" style={{ color: "#B45309" }}>
                {summary.duplicate_count}
              </div>
            </div>
            <div className="detail-item">
              <div className="detail-label">Invalid Rows</div>
              <div className="detail-value num" style={{ color: eligibility.invalidCount > 0 ? "#B91C1C" : "var(--text-muted)" }}>
                {eligibility.invalidCount}
              </div>
            </div>
            <div className="detail-item">
              <div className="detail-label">Review Notes</div>
              <div className="detail-value num" style={{ color: "#B45309" }}>
                {summary.review_required_count} ({summary.missing_selling_price_count} blank SP)
              </div>
            </div>
            <div className="detail-item">
              <div className="detail-label">Existing Matched</div>
              <div className="detail-value num" style={{ color: "#065F46" }}>
                {summary.matched_existing_count}
              </div>
            </div>
          </div>

          {eligibleCount === 0 && eligibility.zeroEligibleReason && (
            <div
              className="alert"
              style={{
                background: "#F8FAFC",
                border: "1px solid var(--border-subtle)",
                color: "var(--text-primary)",
                display: "flex",
                alignItems: "flex-start",
                gap: 8,
              }}
            >
              <AlertCircle size={16} style={{ marginTop: 2, flexShrink: 0, color: "#2867A5" }} />
              <div style={{ fontSize: "0.84rem" }}>
                <strong>Nothing queued to import:</strong> {eligibility.zeroEligibleReason}
              </div>
            </div>
          )}

          <div style={{ display: "flex", flexWrap: "wrap", gap: 10, alignItems: "center" }}>
            <div className="input-icon-wrap" style={{ flex: "1 1 240px" }}>
              <Search size={15} className="input-icon-left" />
              <input
                type="search"
                className="input input-with-icon"
                placeholder="Filter preview by Sl. No., product name, SKU, HSN, category..."
                value={searchText}
                onChange={(e) => setSearchText(e.target.value)}
              />
            </div>

            <select
              className="select"
              style={{ width: 205 }}
              value={filterMode}
              onChange={(e) => setFilterMode(e.target.value)}
            >
              <option value="all">All Source Rows ({summary.total_rows})</option>
              <option value="create">New Eligible ({summary.to_create_count})</option>
              <option value="review">Review Required ({summary.review_required_count})</option>
              <option value="duplicate">Duplicates ({summary.duplicate_count})</option>
              <option value="existing">Already Exists ({summary.matched_existing_count})</option>
              <option value="invalid">Invalid Rows ({eligibility.invalidCount})</option>
            </select>

            <label style={{ display: "flex", alignItems: "center", gap: 6, fontSize: "0.82rem", cursor: "pointer" }}>
              <input
                type="checkbox"
                checked={includeReviewRows}
                onChange={(e) => setIncludeReviewRows(e.target.checked)}
              />
              Include review-flagged rows ({eligibility.newReviewCount} new)
            </label>

            <button
              type="button"
              className="btn btn-primary btn-sm"
              disabled={loading || committing || eligibleCount === 0}
              onClick={() => setConfirmOpen(true)}
            >
              <Upload size={14} />
              Commit Import ({eligibleCount} Products, Zero Stock)
            </button>
          </div>

          <div className="table-wrap" style={{ maxHeight: 400, overflowY: "auto", border: "1px solid var(--border-subtle)", borderRadius: "var(--radius-sm)" }}>
            <table className="erp-table">
              <thead>
                <tr>
                  <th>Sl.</th>
                  <th>Description &amp; Category</th>
                  <th>SKU / HSN / GST</th>
                  <th>Unit</th>
                  <th className="text-right">Purchase Incl / Excl</th>
                  <th className="text-right">Selling Price</th>
                  <th className="text-right">Hist Qty (Ignored)</th>
                  <th>Import Action &amp; Flags</th>
                </tr>
              </thead>
              <tbody>
                {filteredRows.map((row) => (
                  <tr key={`${row.source_serial_no}-${row.target_sku}`}>
                    <td className="num" style={{ fontWeight: 600 }}>
                      #{row.source_serial_no}
                    </td>
                    <td>
                      <div style={{ fontWeight: 600 }}>{row.original_description}</div>
                      <div style={{ fontSize: "0.74rem", color: "var(--text-muted)" }}>
                        {row.target_category_name}
                      </div>
                    </td>
                    <td className="num">
                      <div style={{ fontWeight: 600 }}>{row.target_sku}</div>
                      <div style={{ fontSize: "0.74rem", color: "var(--text-muted)" }}>
                        HSN {row.hsn_sac || "—"} · {Number(row.gst_rate).toFixed(0)}% GST
                      </div>
                    </td>
                    <td>
                      <div>{row.target_uom}</div>
                      {row.original_unit !== row.target_uom && (
                        <div style={{ fontSize: "0.72rem", color: "var(--text-muted)" }}>
                          Src: {row.original_unit}
                        </div>
                      )}
                    </td>
                    <td className="text-right num">
                      <div>₹{formatPrice(row.rate_incl_tax)}</div>
                      <div style={{ fontSize: "0.72rem", color: "var(--text-muted)" }}>
                        Excl ₹{formatPrice(row.rate_excl_tax)}
                      </div>
                    </td>
                    <td className="text-right num">
                      {row.selling_price_blank ? (
                        <span className="badge badge-warn">Blank</span>
                      ) : (
                        <span>₹{formatPrice(row.handwritten_selling_price)}</span>
                      )}
                    </td>
                    <td className="text-right num" style={{ color: "var(--text-muted)" }}>
                      {formatQuantity(row.historical_qty)} (0 stock)
                    </td>
                    <td>
                      <div style={{ display: "flex", flexWrap: "wrap", gap: 4, alignItems: "center" }}>
                        {row.action === "CREATE" && <span className="badge badge-success">CREATE</span>}
                        {row.action === "DUPLICATE" && <span className="badge badge-warn">DUPLICATE</span>}
                        {row.action === "SKIP_EXISTING" && <span className="badge badge-neutral">EXISTS</span>}
                        {row.action === "INVALID" && <span className="badge badge-danger">INVALID</span>}
                        {row.review_required && <span className="badge badge-warn">REVIEW</span>}
                      </div>
                      {(row.invalid_reasons || []).length > 0 && (
                        <div style={{ fontSize: "0.72rem", color: "#B91C1C", marginTop: 3 }}>
                          {row.invalid_reasons.join(" · ")}
                        </div>
                      )}
                      {row.review_reasons.length > 0 && (
                        <div style={{ fontSize: "0.72rem", color: "var(--text-muted)", marginTop: 3 }}>
                          {row.review_reasons.join(" · ")}
                        </div>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      ) : null}

      <ConfirmDialog
        isOpen={confirmOpen}
        title="Confirm Safe Catalog Import"
        message={`This will create ${eligibleCount} product master record(s) from '${summary?.source_document || "source"}' with opening stock = 0.000. Existing products and historical prices will not be overwritten, duplicates are skipped, and missing selling prices remain blank for review.`}
        confirmLabel={`Confirm & Import ${eligibleCount} Products`}
        confirmVariant="primary"
        busy={committing}
        onCancel={() => setConfirmOpen(false)}
        onConfirm={handleCommit}
      />
    </div>
  );
}

