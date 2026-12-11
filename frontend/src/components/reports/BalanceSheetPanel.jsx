import { useCallback, useEffect, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Download,
  FileSpreadsheet,
  RefreshCw,
} from "lucide-react";
import { apiDownload, apiRequest } from "../../api/client";
import { formatPrice } from "../../utils/formatters";

export default function BalanceSheetPanel() {
  const [asOfDate, setAsOfDate] = useState(() => new Date().toISOString().slice(0, 10));
  const [fiscalYearId, setFiscalYearId] = useState("");
  const [fyCode, setFyCode] = useState("");
  const [report, setReport] = useState(null);
  const [loading, setLoading] = useState(true);
  const [exporting, setExporting] = useState("");
  const [error, setError] = useState("");
  const [expandedGroups, setExpandedGroups] = useState({});

  const buildParams = useCallback(
    (overrides = {}) => {
      const effDate = overrides.asOfDate !== undefined ? overrides.asOfDate : asOfDate;
      const effFyId = overrides.fiscalYearId !== undefined ? overrides.fiscalYearId : fiscalYearId;
      const effFyCode = overrides.fyCode !== undefined ? overrides.fyCode : fyCode;
      const params = {};
      if (effDate) params.as_of_date = effDate;
      if (effFyId) params.fiscal_year_id = effFyId;
      else if (effFyCode) params.fy_code = effFyCode;
      return params;
    },
    [asOfDate, fiscalYearId, fyCode]
  );

  const loadBalanceSheet = useCallback(
    async (overrides = {}) => {
      setLoading(true);
      setError("");
      try {
        const res = await apiRequest("/api/reports/balance-sheet", {
          params: buildParams(overrides),
        });
        setReport(res);
        setExpandedGroups((prev) => {
          if (Object.keys(prev).length > 0) return prev;
          const defaults = {};
          [res?.assets, res?.liabilities, res?.equity].forEach((sec) => {
            (sec?.groups || []).forEach((g) => {
              if (Number(g.total) !== 0 || g.key === "CURRENT_YEAR_PROFIT_LOSS") {
                defaults[g.key] = true;
              }
            });
          });
          return defaults;
        });
      } catch (err) {
        setError(err?.message || "Unable to load Balance Sheet report.");
      } finally {
        setLoading(false);
      }
    },
    [buildParams]
  );

  useEffect(() => {
    loadBalanceSheet();
  }, [loadBalanceSheet]);

  function handleSelectFy(val) {
    if (!val) {
      setFiscalYearId("");
      setFyCode("");
      loadBalanceSheet({ fiscalYearId: "", fyCode: "" });
      return;
    }
    const opts = report?.selectable_fiscal_years || [];
    const found = opts.find((o) => (o.id || `code:${o.code}`) === val);
    if (found) {
      const nextId = found.id || "";
      const nextCode = found.id ? "" : found.code;
      const nextDate = found.end_date && found.end_date < new Date().toISOString().slice(0, 10)
        ? found.end_date
        : new Date().toISOString().slice(0, 10);
      setFiscalYearId(nextId);
      setFyCode(nextCode);
      setAsOfDate(nextDate);
      loadBalanceSheet({ fiscalYearId: nextId, fyCode: nextCode, asOfDate: nextDate });
    }
  }

  function toggleGroup(groupKey) {
    setExpandedGroups((prev) => ({ ...prev, [groupKey]: !prev[groupKey] }));
  }

  function setAllExpanded(flag) {
    if (!report) return;
    const next = {};
    [report.assets, report.liabilities, report.equity].forEach((sec) => {
      (sec?.groups || []).forEach((g) => {
        next[g.key] = flag;
      });
    });
    setExpandedGroups(next);
  }

  async function handleExport(fmt) {
    if (exporting) return;
    setExporting(fmt);
    setError("");
    try {
      const ext = fmt === "xlsx" ? "xlsx" : "pdf";
      await apiDownload(`/api/reports/balance-sheet/export/${ext}`, {
        params: buildParams(),
        filename: `adinath-balance-sheet-${report?.as_of_date || asOfDate || "report"}.${ext}`,
      });
    } catch (err) {
      setError(err?.message || `Unable to export ${fmt.toUpperCase()} Balance Sheet.`);
    } finally {
      setExporting("");
    }
  }

  const selectedFyValue = fiscalYearId || (fyCode ? `code:${fyCode}` : "");

  return (
    <div style={{ display: "grid", gap: "1rem" }}>
      {/* Filter & Export Controls */}
      <div className="card">
        <div
          className="card-header"
          style={{ flexWrap: "wrap", gap: "0.75rem", alignItems: "flex-end" }}
        >
          <div>
            <h2 className="card-title">Balance Sheet</h2>
            <div className="text-muted" style={{ fontSize: "0.8rem" }}>
              Statement of financial position generated from posted General Ledger and Chart of Accounts
            </div>
          </div>

          <form
            onSubmit={(e) => {
              e.preventDefault();
              loadBalanceSheet();
            }}
            style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap", alignItems: "flex-end" }}
          >
            <div className="field" style={{ minWidth: 210 }}>
              <label>Financial Year</label>
              <select
                className="input"
                value={selectedFyValue}
                onChange={(e) => handleSelectFy(e.target.value)}
              >
                <option value="">Auto (Matching As-Of Date)</option>
                {(report?.selectable_fiscal_years || []).map((fy) => (
                  <option key={fy.id || fy.code} value={fy.id || `code:${fy.code}`}>
                    {fy.label}
                  </option>
                ))}
              </select>
            </div>
            <div className="field">
              <label>As of Date</label>
              <input
                type="date"
                className="input"
                value={asOfDate}
                onChange={(e) => setAsOfDate(e.target.value)}
              />
            </div>
            <button type="submit" className="btn btn-primary btn-sm" disabled={loading}>
              <RefreshCw size={14} /> Apply
            </button>
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={() => setAllExpanded(true)}
              disabled={!report}
            >
              Expand All
            </button>
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={() => setAllExpanded(false)}
              disabled={!report}
            >
              Collapse All
            </button>
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={() => handleExport("xlsx")}
              disabled={loading || Boolean(exporting) || !report}
            >
              <FileSpreadsheet size={14} /> {exporting === "xlsx" ? "Exporting..." : "Excel"}
            </button>
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={() => handleExport("pdf")}
              disabled={loading || Boolean(exporting) || !report}
            >
              <Download size={14} /> {exporting === "pdf" ? "Exporting..." : "PDF"}
            </button>
          </form>
        </div>
      </div>

      {error && (
        <div className="alert alert-error">
          <AlertCircle size={16} />
          <span>{error}</span>
        </div>
      )}

      {report && (
        <>
          {/* Summary Strip */}
          <div className="kpi-grid">
            <div className="kpi-card">
              <div className="kpi-label">Total Assets</div>
              <div className="kpi-value num">₹ {formatPrice(report.total_assets)}</div>
              <div className="text-muted" style={{ fontSize: "0.78rem" }}>
                As of {report.as_of_date}
              </div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">Total Liabilities</div>
              <div className="kpi-value num">₹ {formatPrice(report.total_liabilities)}</div>
              <div className="text-muted" style={{ fontSize: "0.78rem" }}>
                Payables, Advances, GST &amp; Expenses
              </div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">Total Owner&apos;s Equity</div>
              <div className="kpi-value num">₹ {formatPrice(report.total_equity)}</div>
              <div className="text-muted" style={{ fontSize: "0.78rem" }}>
                Current Yr P&amp;L: ₹ {formatPrice(report.current_year_profit_loss)}
              </div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">Assets = Liabilities + Equity</div>
              <div className="kpi-value" style={{ display: "flex", alignItems: "center", gap: "0.4rem" }}>
                {report.is_balanced ? (
                  <span className="badge badge-success">
                    <CheckCircle2 size={13} style={{ verticalAlign: "middle", marginRight: 4 }} />
                    Balanced
                  </span>
                ) : (
                  <span className="badge badge-danger">Imbalance Detected</span>
                )}
              </div>
              <div className="text-muted" style={{ fontSize: "0.78rem" }}>
                L + E: ₹ {formatPrice(report.total_liabilities_and_equity)} | Diff: ₹{" "}
                {formatPrice(report.balance_difference)}
              </div>
            </div>
          </div>

          {/* Discrepancy Warnings */}
          {report.discrepancies.length > 0 && (
            <div
              className="alert"
              style={{
                background: "#FFFBEB",
                border: "1px solid #F59E0B",
                color: "#92400E",
                alignItems: "flex-start",
              }}
            >
              <AlertCircle size={17} style={{ flexShrink: 0, marginTop: 2 }} />
              <div>
                <strong>Accounting Discrepancy Warnings</strong>
                <ul style={{ margin: "0.35rem 0 0", paddingLeft: "1.2rem", fontSize: "0.85rem" }}>
                  {report.discrepancies.map((msg, idx) => (
                    <li key={idx}>{msg}</li>
                  ))}
                </ul>
              </div>
            </div>
          )}

          {/* Assets Section + Liabilities & Equity Section */}
          <div style={{ display: "grid", gap: "1rem" }}>
            {[report.assets, report.liabilities, report.equity].map((section) => (
              <div key={section.section_key} className="card">
                <div className="card-header">
                  <h3 className="card-title">{section.title}</h3>
                  <strong className="num">
                    Total {section.title}: ₹ {formatPrice(section.total)}
                  </strong>
                </div>
                <div className="table-wrap">
                  <table className="erp-table">
                    <thead>
                      <tr>
                        <th>Group / Ledger Account</th>
                        <th style={{ width: 95 }}>Code</th>
                        <th className="text-right" style={{ width: 140 }}>
                          Debit (₹)
                        </th>
                        <th className="text-right" style={{ width: 140 }}>
                          Credit (₹)
                        </th>
                        <th className="text-right" style={{ width: 155 }}>
                          Net Balance (₹)
                        </th>
                      </tr>
                    </thead>
                    <tbody>
                      {section.groups.map((grp) => {
                        const isOpen = Boolean(expandedGroups[grp.key]);
                        const hasAccounts = grp.accounts && grp.accounts.length > 0;
                        return (
                          <GroupRows
                            key={grp.key}
                            group={grp}
                            isOpen={isOpen}
                            hasAccounts={hasAccounts}
                            onToggle={() => toggleGroup(grp.key)}
                          />
                        );
                      })}
                      <tr style={{ backgroundColor: "#EEF4FB", fontWeight: 700 }}>
                        <td colSpan={4}>Total {section.title}</td>
                        <td className="text-right num">₹ {formatPrice(section.total)}</td>
                      </tr>
                    </tbody>
                  </table>
                </div>
              </div>
            ))}
          </div>

          {/* Grand Equation Verification Card */}
          <div className="card">
            <div className="card-header">
              <h3 className="card-title">Equation &amp; Subledger Reconciliation Summary</h3>
              <span className="text-muted" style={{ fontSize: "0.8rem" }}>
                Draft journals excluded: {report.excluded_draft_journal_count} | Trial Balance DR{" "}
                {formatPrice(report.trial_balance_debit)} = CR {formatPrice(report.trial_balance_credit)}
              </span>
            </div>
            <div className="table-wrap">
              <table className="erp-table">
                <thead>
                  <tr>
                    <th>Reconciliation Check</th>
                    <th className="text-right">GL Balance (₹)</th>
                    <th className="text-right">Subledger Balance (₹)</th>
                    <th className="text-right">Variance (₹)</th>
                    <th>Status</th>
                    <th>Notes</th>
                  </tr>
                </thead>
                <tbody>
                  {report.reconciliations.map((rec) => (
                    <tr key={rec.key}>
                      <td style={{ fontWeight: 600 }}>{rec.label}</td>
                      <td className="text-right num">{formatPrice(rec.gl_balance)}</td>
                      <td className="text-right num">
                        {rec.subledger_balance !== null && rec.subledger_balance !== undefined
                          ? formatPrice(rec.subledger_balance)
                          : "N/A"}
                      </td>
                      <td className="text-right num">{formatPrice(rec.variance)}</td>
                      <td>
                        <span
                          className={`badge ${
                            rec.status === "MATCHED"
                              ? "badge-success"
                              : rec.status === "DISCREPANCY"
                              ? "badge-danger"
                              : "badge-info"
                          }`}
                        >
                          {rec.status}
                        </span>
                      </td>
                      <td className="text-muted" style={{ fontSize: "0.82rem" }}>
                        {rec.note}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </>
      )}
    </div>
  );
}

function GroupRows({ group, isOpen, hasAccounts, onToggle }) {
  return (
    <>
      <tr
        onClick={hasAccounts ? onToggle : undefined}
        style={{
          backgroundColor: "#F8FAFC",
          fontWeight: 600,
          cursor: hasAccounts ? "pointer" : "default",
        }}
      >
        <td colSpan={4}>
          <span style={{ display: "inline-flex", alignItems: "center", gap: "0.4rem" }}>
            {hasAccounts ? (
              isOpen ? (
                <ChevronDown size={14} />
              ) : (
                <ChevronRight size={14} />
              )
            ) : (
              <span style={{ width: 14, display: "inline-block" }} />
            )}
            {group.label}
            <span className="text-muted" style={{ fontWeight: 400, fontSize: "0.78rem" }}>
              ({group.accounts?.length || 0} account{(group.accounts?.length || 0) === 1 ? "" : "s"})
            </span>
          </span>
        </td>
        <td className="text-right num">{formatPrice(group.total)}</td>
      </tr>
      {isOpen &&
        hasAccounts &&
        group.accounts.map((acc) => (
          <tr key={`${group.key}-${acc.account_code}`}>
            <td style={{ paddingLeft: "1.8rem" }}>
              <div>{acc.account_name}</div>
              {acc.note && (
                <div className="text-muted" style={{ fontSize: "0.76rem" }}>
                  {acc.note}
                </div>
              )}
            </td>
            <td className="num text-muted">{acc.account_code}</td>
            <td className="text-right num">{formatPrice(acc.debit_total)}</td>
            <td className="text-right num">{formatPrice(acc.credit_total)}</td>
            <td className="text-right num" style={{ fontWeight: 500 }}>
              {formatPrice(acc.balance)}
            </td>
          </tr>
        ))}
    </>
  );
}
