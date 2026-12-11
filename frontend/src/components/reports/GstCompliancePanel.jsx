import { useCallback, useEffect, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  Download,
  FileSpreadsheet,
  RefreshCw,
  ShieldAlert,
  Upload,
} from "lucide-react";
import { apiDownload, apiRequest } from "../../api/client";
import { useAuth } from "../../context/AuthContext";
import { hasAuthPermission } from "../../utils/authHelpers";
import { formatPrice } from "../../utils/formatters";

const MATCH_BADGE = {
  MATCHED: "badge-success",
  MISMATCHED: "badge-warn",
  MISSING_IN_ERP: "badge-danger",
  MISSING_IN_2B: "badge-danger",
  UNMATCHED: "badge-neutral",
};

const ITC_BADGE = {
  ELIGIBLE: "badge-success",
  PENDING: "badge-warn",
  INELIGIBLE: "badge-neutral",
};

export default function GstCompliancePanel() {
  const { user } = useAuth();
  const canManage2b = hasAuthPermission(user, "accounting:manage");

  const [subtab, setSubtab] = useState("gstr1");
  const [taxPeriod, setTaxPeriod] = useState(() => new Date().toISOString().slice(0, 7));
  const [fiscalYearId, setFiscalYearId] = useState("");
  const [fyCode, setFyCode] = useState("");
  const [supplyType, setSupplyType] = useState("");
  const [gstinFilter, setGstinFilter] = useState("");

  const [overview, setOverview] = useState(null);
  const [loading, setLoading] = useState(true);
  const [exporting, setExporting] = useState("");
  const [uploading, setUploading] = useState(false);
  const [busyEntryId, setBusyEntryId] = useState("");
  const [error, setError] = useState("");
  const [successMsg, setSuccessMsg] = useState("");

  const buildParams = useCallback(
    (overrides = {}) => {
      const effFyId = overrides.fiscalYearId !== undefined ? overrides.fiscalYearId : fiscalYearId;
      const effFyCode = overrides.fyCode !== undefined ? overrides.fyCode : fyCode;
      const effPeriod = overrides.taxPeriod !== undefined ? overrides.taxPeriod : taxPeriod;
      const effSupply = overrides.supplyType !== undefined ? overrides.supplyType : supplyType;
      const effGstin = overrides.gstinFilter !== undefined ? overrides.gstinFilter : gstinFilter;
      const params = {};
      if (effFyId) params.fiscal_year_id = effFyId;
      else if (effFyCode) params.fy_code = effFyCode;
      if (effPeriod) params.tax_period = effPeriod;
      if (effSupply) params.supply_type = effSupply;
      if (effGstin && effGstin.trim()) params.gstin = effGstin.trim().toUpperCase();
      return params;
    },
    [fiscalYearId, fyCode, taxPeriod, supplyType, gstinFilter]
  );

  const loadGst = useCallback(
    async (overrides = {}) => {
      setLoading(true);
      setError("");
      try {
        const res = await apiRequest("/api/reports/gst/summary", {
          params: buildParams(overrides),
        });
        setOverview(res);
      } catch (err) {
        setError(err?.message || "Unable to load GST compliance summary.");
      } finally {
        setLoading(false);
      }
    },
    [buildParams]
  );

  useEffect(() => {
    loadGst();
  }, [loadGst]);

  function handleSelectFy(val) {
    if (!val) {
      setFiscalYearId("");
      setFyCode("");
      loadGst({ fiscalYearId: "", fyCode: "" });
      return;
    }
    const opts = overview?.meta?.selectable_fiscal_years || [];
    const found = opts.find((o) => (o.id || `code:${o.code}`) === val);
    if (found) {
      const nextId = found.id || "";
      const nextCode = found.id ? "" : found.code;
      const curPeriod = taxPeriod;
      let nextPeriod = curPeriod;
      if (found.start_date && found.end_date) {
        const curStart = `${curPeriod}-01`;
        if (curStart < found.start_date || curStart > found.end_date) {
          nextPeriod = found.start_date.slice(0, 7);
        }
      }
      setFiscalYearId(nextId);
      setFyCode(nextCode);
      setTaxPeriod(nextPeriod);
      loadGst({ fiscalYearId: nextId, fyCode: nextCode, taxPeriod: nextPeriod });
    }
  }

  async function handleExport(fmt) {
    if (exporting) return;
    setExporting(fmt);
    setError("");
    try {
      const ext = fmt === "xlsx" ? "xlsx" : "pdf";
      await apiDownload(`/api/reports/gst/export/${ext}`, {
        params: buildParams(),
        defaultFilename: `adinath-gst-return-prep-${taxPeriod || "period"}.${ext}`,
      });
    } catch (err) {
      setError(err?.message || `Failed to export GST ${fmt.toUpperCase()} report.`);
    } finally {
      setExporting("");
    }
  }

  async function handleUpload2b(e) {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file || uploading) return;
    setUploading(true);
    setError("");
    setSuccessMsg("");
    try {
      const fd = new FormData();
      fd.append("file", file);
      const res = await apiRequest("/api/reports/gst/gstr2b/import", {
        method: "POST",
        body: fd,
        params: buildParams(),
      });
      setSuccessMsg(
        `Imported GSTR-2B '${res.file_name}' (${res.total_entries} entries): ${res.matched_count} matched, ${res.mismatched_count} mismatched, ${res.missing_in_erp_count} missing in ERP. Validate entries before claiming ITC.`
      );
      setSubtab("gstr2b");
      await loadGst();
    } catch (err) {
      setError(err?.message || "Failed to import GSTR-2B file.");
    } finally {
      setUploading(false);
    }
  }

  async function handleSetItcStatus(entryId, nextStatus) {
    if (!canManage2b || busyEntryId) return;
    setBusyEntryId(entryId);
    setError("");
    setSuccessMsg("");
    try {
      await apiRequest(`/api/reports/gst/gstr2b/entries/${entryId}/itc-status`, {
        method: "PATCH",
        body: { itc_claim_status: nextStatus },
      });
      setSuccessMsg(`Updated ITC validation status to ${nextStatus}.`);
      await loadGst();
    } catch (err) {
      setError(err?.message || "Unable to update ITC validation status.");
    } finally {
      setBusyEntryId("");
    }
  }

  const meta = overview?.meta;
  const g1 = overview?.gstr1;
  const g2b = overview?.gstr2b;
  const g3b = overview?.gstr3b;
  const rec = overview?.reconciliation;
  const selectedFyVal = fiscalYearId || (fyCode ? `code:${fyCode}` : "");

  return (
    <div style={{ display: "grid", gap: "1rem" }}>
      {/* Filter Header */}
      <div className="card">
        <div className="card-header" style={{ flexWrap: "wrap", gap: "0.75rem", alignItems: "flex-end" }}>
          <div>
            <h2 className="card-title">GST Compliance &amp; Return Preparation</h2>
            <div className="text-muted" style={{ fontSize: "0.8rem" }}>
              {meta?.shop_name || "Adinath Agro Service"} | GSTIN:{" "}
              <strong className="mono">{meta?.shop_gstin || "Not Set in Shop Settings"}</strong>
            </div>
          </div>

          <form
            onSubmit={(e) => {
              e.preventDefault();
              loadGst();
            }}
            style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap", alignItems: "flex-end" }}
          >
            <div className="field" style={{ minWidth: 190 }}>
              <label>Financial Year</label>
              <select
                className="input"
                value={selectedFyVal}
                onChange={(e) => handleSelectFy(e.target.value)}
              >
                <option value="">Auto (Current FY)</option>
                {(meta?.selectable_fiscal_years || []).map((fy) => (
                  <option key={fy.id || fy.code} value={fy.id || `code:${fy.code}`}>
                    {fy.label}
                  </option>
                ))}
              </select>
            </div>
            <div className="field">
              <label>Tax Period (Month)</label>
              <input
                type="month"
                className="input"
                value={taxPeriod}
                onChange={(e) => setTaxPeriod(e.target.value)}
              />
            </div>
            <div className="field">
              <label>Supply Type</label>
              <select
                className="input"
                value={supplyType}
                onChange={(e) => setSupplyType(e.target.value)}
              >
                <option value="">All Supplies</option>
                <option value="INTRA_STATE">Intra-State (CGST/SGST)</option>
                <option value="INTER_STATE">Inter-State (IGST)</option>
              </select>
            </div>
            <div className="field">
              <label>Customer GSTIN</label>
              <input
                className="input"
                placeholder="Filter GSTIN"
                style={{ width: 145 }}
                value={gstinFilter}
                onChange={(e) => setGstinFilter(e.target.value)}
              />
            </div>
            <button type="submit" className="btn btn-primary btn-sm" disabled={loading}>
              <RefreshCw size={14} /> Apply
            </button>
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={() => handleExport("xlsx")}
              disabled={loading || Boolean(exporting) || !overview}
            >
              <FileSpreadsheet size={14} /> {exporting === "xlsx" ? "Exporting..." : "Excel"}
            </button>
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={() => handleExport("pdf")}
              disabled={loading || Boolean(exporting) || !overview}
            >
              <Download size={14} /> {exporting === "pdf" ? "Exporting..." : "PDF"}
            </button>
          </form>
        </div>

        <div
          style={{
            padding: "0.55rem 1rem",
            background: "#F8FAFC",
            borderTop: "1px solid var(--border-subtle)",
            fontSize: "0.8rem",
            color: "var(--text-muted)",
            display: "flex",
            justifyContent: "space-between",
            flexWrap: "wrap",
            gap: "0.5rem",
          }}
        >
          <span>{meta?.preparation_notice}</span>
          <span className="mono">
            Window: {meta?.from_date || "-"} to {meta?.to_date || "-"}
          </span>
        </div>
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

      {/* Subtabs */}
      <div className="tab-strip">
        <button
          type="button"
          className={`tab-btn${subtab === "gstr1" ? " active" : ""}`}
          onClick={() => setSubtab("gstr1")}
        >
          GSTR-1 (Outward Supplies)
        </button>
        <button
          type="button"
          className={`tab-btn${subtab === "gstr2b" ? " active" : ""}`}
          onClick={() => setSubtab("gstr2b")}
        >
          GSTR-2B Reconciliation ({g2b?.entries?.length || 0})
        </button>
        <button
          type="button"
          className={`tab-btn${subtab === "gstr3b" ? " active" : ""}`}
          onClick={() => setSubtab("gstr3b")}
        >
          GSTR-3B Preparation
        </button>
        <button
          type="button"
          className={`tab-btn${subtab === "recon" ? " active" : ""}`}
          onClick={() => setSubtab("recon")}
        >
          GST Control Reconciliation
        </button>
      </div>

      {/* 1. GSTR-1 */}
      {subtab === "gstr1" && g1 && (
        <div style={{ display: "grid", gap: "1rem" }}>
          <div className="kpi-grid">
            {[
              ["B2B Taxable / Tax", g1.b2b_summary],
              ["B2C Taxable / Tax", g1.b2c_summary],
              ["Sales Credit Notes", g1.credit_notes_summary],
              ["Net Outward GST", g1.net_outward_summary],
            ].map(([lbl, blk]) => (
              <div key={lbl} className="kpi-card">
                <div className="kpi-label">{lbl}</div>
                <div className="kpi-value num">₹ {formatPrice(blk.total_tax)}</div>
                <div className="text-muted" style={{ fontSize: "0.78rem" }}>
                  Taxable: ₹ {formatPrice(blk.taxable_value)} | Docs: {blk.document_count}
                </div>
              </div>
            ))}
          </div>

          <div className="card">
            <div className="card-header">
              <h3 className="card-title">GSTR-1 Outward Summary</h3>
            </div>
            <div className="table-wrap">
              <table className="erp-table">
                <thead>
                  <tr>
                    <th>Table / Category</th>
                    <th className="text-right">Docs</th>
                    <th className="text-right">Taxable Value (₹)</th>
                    <th className="text-right">CGST (₹)</th>
                    <th className="text-right">SGST (₹)</th>
                    <th className="text-right">IGST (₹)</th>
                    <th className="text-right">Total Tax (₹)</th>
                    <th className="text-right">Doc Value (₹)</th>
                  </tr>
                </thead>
                <tbody>
                  {[
                    ["4A B2B Supplies (Registered)", g1.b2b_summary],
                    ["5/7 B2C Supplies (Unregistered)", g1.b2c_summary],
                    ["9B Credit Notes (Sales Returns)", g1.credit_notes_summary],
                    ["Purchase Debit Notes (ITC Ref)", g1.debit_notes_summary],
                    ["Net Outward Liability", g1.net_outward_summary],
                  ].map(([title, blk]) => (
                    <tr
                      key={title}
                      style={title === "Net Outward Liability" ? { background: "#EEF4FB", fontWeight: 700 } : undefined}
                    >
                      <td>{title}</td>
                      <td className="text-right num">{blk.document_count}</td>
                      <td className="text-right num">{formatPrice(blk.taxable_value)}</td>
                      <td className="text-right num">{formatPrice(blk.cgst)}</td>
                      <td className="text-right num">{formatPrice(blk.sgst)}</td>
                      <td className="text-right num">{formatPrice(blk.igst)}</td>
                      <td className="text-right num">{formatPrice(blk.total_tax)}</td>
                      <td className="text-right num">{formatPrice(blk.invoice_value)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <div className="card">
            <div className="card-header">
              <h3 className="card-title">Customer GSTIN-wise Summary</h3>
            </div>
            <div className="table-wrap">
              <table className="erp-table">
                <thead>
                  <tr>
                    <th>Customer</th>
                    <th>GSTIN</th>
                    <th>Type</th>
                    <th className="text-right">Invoices</th>
                    <th className="text-right">Credit Notes</th>
                    <th className="text-right">Net Taxable (₹)</th>
                    <th className="text-right">Net Tax (₹)</th>
                    <th className="text-right">Net Value (₹)</th>
                  </tr>
                </thead>
                <tbody>
                  {g1.customer_gstin_summary.length === 0 && (
                    <tr>
                      <td colSpan={8} style={{ textAlign: "center", padding: "1.2rem", color: "var(--text-muted)" }}>
                        No posted outward GST supplies found in this tax period.
                      </td>
                    </tr>
                  )}
                  {g1.customer_gstin_summary.map((c, idx) => (
                    <tr key={`${c.customer_name}-${idx}`}>
                      <td style={{ fontWeight: 500 }}>{c.customer_name}</td>
                      <td className="mono">{c.customer_gstin || "Unregistered"}</td>
                      <td>
                        <span className={`badge ${c.supply_category === "B2B" ? "badge-info" : "badge-neutral"}`}>
                          {c.supply_category}
                        </span>
                      </td>
                      <td className="text-right num">{c.invoice_count}</td>
                      <td className="text-right num">{c.credit_note_count}</td>
                      <td className="text-right num">{formatPrice(c.net_taxable_value)}</td>
                      <td className="text-right num">{formatPrice(c.net_total_tax)}</td>
                      <td className="text-right num">{formatPrice(c.net_value)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <div className="card">
            <div className="card-header">
              <h3 className="card-title">Outward Invoices, Credit Notes &amp; Debit Notes</h3>
            </div>
            <div className="table-wrap">
              <table className="erp-table">
                <thead>
                  <tr>
                    <th>Doc No.</th>
                    <th>Date</th>
                    <th>Category</th>
                    <th>Party</th>
                    <th>GSTIN</th>
                    <th>Supply</th>
                    <th className="text-right">Taxable (₹)</th>
                    <th className="text-right">CGST+SGST+IGST (₹)</th>
                    <th className="text-right">Total (₹)</th>
                  </tr>
                </thead>
                <tbody>
                  {[...g1.b2b_rows, ...g1.b2c_rows, ...g1.credit_note_rows, ...g1.debit_note_rows].length === 0 && (
                    <tr>
                      <td colSpan={9} style={{ textAlign: "center", padding: "1.2rem", color: "var(--text-muted)" }}>
                        No posted documents in this period.
                      </td>
                    </tr>
                  )}
                  {[...g1.b2b_rows, ...g1.b2c_rows, ...g1.credit_note_rows, ...g1.debit_note_rows].map((d) => (
                    <tr key={`${d.document_type}-${d.document_id}`}>
                      <td className="mono" style={{ fontWeight: 600 }}>{d.document_number}</td>
                      <td className="mono">{d.document_date}</td>
                      <td>{d.document_type}</td>
                      <td>{d.party_name}</td>
                      <td className="mono">{d.party_gstin || "-"}</td>
                      <td>{d.supply_type}</td>
                      <td className="text-right num">{formatPrice(d.taxable_value)}</td>
                      <td className="text-right num">
                        {formatPrice(d.cgst)} + {formatPrice(d.sgst)} + {formatPrice(d.igst)}
                      </td>
                      <td className="text-right num">{formatPrice(d.document_value)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {/* 2. GSTR-2B Reconciliation */}
      {subtab === "gstr2b" && g2b && (
        <div style={{ display: "grid", gap: "1rem" }}>
          <div className="card">
            <div className="card-header" style={{ flexWrap: "wrap", gap: "0.6rem" }}>
              <div>
                <h3 className="card-title">GSTR-2B Import &amp; Validation</h3>
                <div className="text-muted" style={{ fontSize: "0.8rem" }}>
                  Upload GST Portal GSTR-2B (.csv, .xlsx, .json) for {meta?.tax_period}. Imported ITC stays PENDING until explicitly validated.
                </div>
              </div>
              {canManage2b && (
                <label className="btn btn-primary btn-sm" style={{ cursor: "pointer" }}>
                  <Upload size={14} /> {uploading ? "Importing..." : "Import GSTR-2B File"}
                  <input
                    type="file"
                    accept=".csv,.xlsx,.xlsm,.json"
                    style={{ display: "none" }}
                    onChange={handleUpload2b}
                    disabled={uploading}
                  />
                </label>
              )}
            </div>
          </div>

          <div className="kpi-grid">
            <div className="kpi-card">
              <div className="kpi-label">Match Summary</div>
              <div style={{ fontSize: "0.88rem", fontWeight: 600 }}>
                Matched: {g2b.matched_count} | Mismatched: {g2b.mismatched_count}
              </div>
              <div className="text-muted" style={{ fontSize: "0.78rem" }}>
                Missing in ERP: {g2b.missing_in_erp_count} | Missing in 2B: {g2b.missing_in_2b_count}
              </div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">Validated Eligible ITC</div>
              <div className="kpi-value num">₹ {formatPrice(g2b.eligible_itc_total)}</div>
              <div className="text-muted" style={{ fontSize: "0.78rem" }}>
                Confirmed after matching
              </div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">Pending ITC Validation</div>
              <div className="kpi-value num">₹ {formatPrice(g2b.pending_itc_total)}</div>
              <div className="text-muted" style={{ fontSize: "0.78rem" }}>
                Never auto-claimed before review
              </div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">Ineligible ITC</div>
              <div className="kpi-value num">₹ {formatPrice(g2b.ineligible_itc_total)}</div>
              <div className="text-muted" style={{ fontSize: "0.78rem" }}>
                Blocked / marked non-creditable
              </div>
            </div>
          </div>

          <div className="card">
            <div className="card-header">
              <h3 className="card-title">Imported GSTR-2B Invoices</h3>
            </div>
            <div className="table-wrap">
              <table className="erp-table">
                <thead>
                  <tr>
                    <th>Supplier GSTIN</th>
                    <th>Supplier</th>
                    <th>Invoice No.</th>
                    <th>Date</th>
                    <th className="text-right">Taxable (₹)</th>
                    <th className="text-right">2B Tax (₹)</th>
                    <th>Match Status</th>
                    <th>ITC Status</th>
                    <th>ERP Match / Mismatch Reasons</th>
                    <th>Validation</th>
                  </tr>
                </thead>
                <tbody>
                  {g2b.entries.length === 0 && (
                    <tr>
                      <td colSpan={10} style={{ textAlign: "center", padding: "1.2rem", color: "var(--text-muted)" }}>
                        No GSTR-2B file imported for tax period {meta?.tax_period} yet.
                      </td>
                    </tr>
                  )}
                  {g2b.entries.map((e) => (
                    <tr key={e.id}>
                      <td className="mono">{e.supplier_gstin}</td>
                      <td>{e.supplier_name}</td>
                      <td className="mono" style={{ fontWeight: 600 }}>{e.invoice_number}</td>
                      <td className="mono">{e.invoice_date}</td>
                      <td className="text-right num">{formatPrice(e.taxable_value)}</td>
                      <td className="text-right num">{formatPrice(e.total_tax)}</td>
                      <td>
                        <span className={`badge ${MATCH_BADGE[e.match_status] || "badge-neutral"}`}>
                          {e.match_status}
                        </span>
                      </td>
                      <td>
                        <span className={`badge ${ITC_BADGE[e.itc_claim_status] || "badge-neutral"}`}>
                          {e.itc_claim_status}
                        </span>
                      </td>
                      <td style={{ fontSize: "0.8rem", maxWidth: 250 }}>
                        {e.matched_bill_number && <div>ERP: {e.matched_bill_number}</div>}
                        {(e.mismatch_reasons || []).map((r, i) => (
                          <div key={i} className="text-muted">{r}</div>
                        ))}
                      </td>
                      <td>
                        {canManage2b && (
                          <div style={{ display: "flex", gap: "0.3rem", flexWrap: "wrap" }}>
                            {e.match_status === "MATCHED" && e.itc_claim_status !== "ELIGIBLE" && (
                              <button
                                type="button"
                                className="btn btn-primary btn-sm"
                                onClick={() => handleSetItcStatus(e.id, "ELIGIBLE")}
                                disabled={Boolean(busyEntryId)}
                              >
                                Approve ITC
                              </button>
                            )}
                            {e.itc_claim_status !== "INELIGIBLE" && (
                              <button
                                type="button"
                                className="btn btn-secondary btn-sm"
                                onClick={() => handleSetItcStatus(e.id, "INELIGIBLE")}
                                disabled={Boolean(busyEntryId)}
                              >
                                Ineligible
                              </button>
                            )}
                          </div>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          {g2b.missing_in_2b_bills.length > 0 && (
            <div className="card">
              <div className="card-header">
                <h3 className="card-title">Posted ERP Supplier Bills Missing in GSTR-2B</h3>
              </div>
              <div className="table-wrap">
                <table className="erp-table">
                  <thead>
                    <tr>
                      <th>Bill No.</th>
                      <th>Supplier Inv</th>
                      <th>Supplier</th>
                      <th>GSTIN</th>
                      <th>Date</th>
                      <th className="text-right">Taxable (₹)</th>
                      <th className="text-right">Total Tax (₹)</th>
                      <th>ITC Book Flag</th>
                    </tr>
                  </thead>
                  <tbody>
                    {g2b.missing_in_2b_bills.map((b) => (
                      <tr key={b.bill_id}>
                        <td className="mono">{b.bill_number}</td>
                        <td className="mono">{b.supplier_invoice_number || "-"}</td>
                        <td>{b.supplier_name}</td>
                        <td className="mono">{b.supplier_gstin || "-"}</td>
                        <td className="mono">{b.bill_date}</td>
                        <td className="text-right num">{formatPrice(b.taxable_value)}</td>
                        <td className="text-right num">{formatPrice(b.total_tax)}</td>
                        <td>
                          <span className={`badge ${b.is_itc_eligible ? "badge-warn" : "badge-neutral"}`}>
                            {b.is_itc_eligible ? "PENDING 2B" : "INELIGIBLE"}
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </div>
      )}

      {/* 3. GSTR-3B */}
      {subtab === "gstr3b" && g3b && (
        <div style={{ display: "grid", gap: "1rem" }}>
          {g3b.warnings.length > 0 && (
            <div
              className="alert"
              style={{ background: "#FFFBEB", border: "1px solid #F59E0B", color: "#92400E" }}
            >
              <ShieldAlert size={16} />
              <div>
                <strong>GSTR-3B Review Warnings</strong>
                <ul style={{ margin: "0.3rem 0 0", paddingLeft: "1.2rem", fontSize: "0.84rem" }}>
                  {g3b.warnings.map((w, i) => (
                    <li key={i}>{w}</li>
                  ))}
                </ul>
              </div>
            </div>
          )}

          <div className="card">
            <div className="card-header">
              <h3 className="card-title">GSTR-3B Summary &amp; Net GST Liability Preparation</h3>
            </div>
            <div className="table-wrap">
              <table className="erp-table">
                <thead>
                  <tr>
                    <th>Tax Head</th>
                    <th className="text-right">Output Liability (₹)</th>
                    <th className="text-right">Books Eligible ITC (₹)</th>
                    <th className="text-right">ITC Reversed (₹)</th>
                    <th className="text-right">Net Eligible ITC (₹)</th>
                    <th className="text-right">Ineligible ITC (₹)</th>
                    <th className="text-right">Validated 2B ITC (₹)</th>
                    <th className="text-right">Net Payable (₹)</th>
                    <th className="text-right">Excess ITC (₹)</th>
                  </tr>
                </thead>
                <tbody>
                  {g3b.tax_head_table.map((row) => (
                    <tr
                      key={row.tax_head}
                      style={row.tax_head === "TOTAL" ? { background: "#EEF4FB", fontWeight: 700 } : undefined}
                    >
                      <td>{row.tax_head}</td>
                      <td className="text-right num">{formatPrice(row.output_tax_liability)}</td>
                      <td className="text-right num">{formatPrice(row.eligible_itc_books)}</td>
                      <td className="text-right num">{formatPrice(row.itc_reversed)}</td>
                      <td className="text-right num">{formatPrice(row.net_eligible_itc)}</td>
                      <td className="text-right num">{formatPrice(row.ineligible_itc_books)}</td>
                      <td className="text-right num">{formatPrice(row.validated_2b_eligible_itc)}</td>
                      <td className="text-right num">{formatPrice(row.net_gst_payable)}</td>
                      <td className="text-right num">{formatPrice(row.excess_itc_credit)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <div className="card">
            <div className="card-header">
              <h3 className="card-title">GST Accounting Ledger Reconciliation</h3>
            </div>
            <div className="table-wrap">
              <table className="erp-table">
                <thead>
                  <tr>
                    <th>GL Account</th>
                    <th>Description</th>
                    <th className="text-right">Register Net (₹)</th>
                    <th className="text-right">GL Net (₹)</th>
                    <th className="text-right">Variance (₹)</th>
                    <th>Status</th>
                  </tr>
                </thead>
                <tbody>
                  {g3b.gl_reconciliation.map((gl) => (
                    <tr key={gl.account_code}>
                      <td className="mono">{gl.account_code} - {gl.account_name}</td>
                      <td className="text-muted" style={{ fontSize: "0.82rem" }}>{gl.note}</td>
                      <td className="text-right num">{formatPrice(gl.register_net_amount)}</td>
                      <td className="text-right num">{formatPrice(gl.gl_net_amount)}</td>
                      <td className="text-right num">{formatPrice(gl.variance)}</td>
                      <td>
                        <span className={`badge ${gl.status === "MATCHED" ? "badge-success" : "badge-danger"}`}>
                          {gl.status}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {/* 4. Control Reconciliation */}
      {subtab === "recon" && rec && (
        <div style={{ display: "grid", gap: "1rem" }}>
          <div className="kpi-grid">
            <div className="kpi-card">
              <div className="kpi-label">Sales vs Output GL (2310..2330)</div>
              <div className="kpi-value num">₹ {formatPrice(rec.sales_vs_gl_variance)}</div>
              <div className="text-muted" style={{ fontSize: "0.78rem" }}>
                GSTR-1: ₹ {formatPrice(rec.gstr1_net_tax)} | GL: ₹ {formatPrice(rec.output_gl_tax)}
              </div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">Purchases vs Input GL (1310..1330)</div>
              <div className="kpi-value num">₹ {formatPrice(rec.purchase_vs_gl_variance)}</div>
              <div className="text-muted" style={{ fontSize: "0.78rem" }}>
                3B Net ITC: ₹ {formatPrice(rec.gstr3b_net_itc)} | GL: ₹ {formatPrice(rec.input_gl_net_itc)}
              </div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">Books vs Validated 2B ITC</div>
              <div className="kpi-value num">₹ {formatPrice(rec.purchase_vs_validated_2b_variance)}</div>
              <div className="text-muted" style={{ fontSize: "0.78rem" }}>
                Validated 2B: ₹ {formatPrice(rec.gstr2b_validated_eligible_tax)}
              </div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">Mismatched / Missing Docs</div>
              <div className="kpi-value num">{rec.missing_and_mismatch_items.length}</div>
              <div className="text-muted" style={{ fontSize: "0.78rem" }}>
                Requires CA / purchase verification
              </div>
            </div>
          </div>

          <div className="card">
            <div className="card-header">
              <h3 className="card-title">Missing Invoices &amp; Tax Mismatches</h3>
            </div>
            <div className="table-wrap">
              <table className="erp-table">
                <thead>
                  <tr>
                    <th>Discrepancy Type</th>
                    <th>Reference No.</th>
                    <th>Party</th>
                    <th>GSTIN</th>
                    <th>Date</th>
                    <th className="text-right">ERP Tax (₹)</th>
                    <th className="text-right">2B Tax (₹)</th>
                    <th className="text-right">Variance (₹)</th>
                    <th>Detail</th>
                  </tr>
                </thead>
                <tbody>
                  {rec.missing_and_mismatch_items.length === 0 && (
                    <tr>
                      <td colSpan={9} style={{ textAlign: "center", padding: "1.2rem", color: "var(--text-muted)" }}>
                        No GST invoice discrepancies found for this period.
                      </td>
                    </tr>
                  )}
                  {rec.missing_and_mismatch_items.map((item, idx) => (
                    <tr key={`${item.category}-${item.reference_number}-${idx}`}>
                      <td>
                        <span className={`badge ${MATCH_BADGE[item.category] || "badge-warn"}`}>
                          {item.category}
                        </span>
                      </td>
                      <td className="mono">{item.reference_number}</td>
                      <td>{item.party_name}</td>
                      <td className="mono">{item.party_gstin || "-"}</td>
                      <td className="mono">{item.document_date || "-"}</td>
                      <td className="text-right num">{formatPrice(item.register_tax)}</td>
                      <td className="text-right num">{formatPrice(item.comparison_tax)}</td>
                      <td className="text-right num">{formatPrice(item.variance)}</td>
                      <td className="text-muted" style={{ fontSize: "0.82rem" }}>{item.detail}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
