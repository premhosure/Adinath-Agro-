import { useCallback, useEffect, useState } from "react";
import {
  AlertCircle,
  ArrowLeftRight,
  Building2,
  CheckCircle2,
  Download,
  FileSpreadsheet,
  Plus,
  RefreshCw,
  Search,
  X,
} from "lucide-react";
import { apiDownload, apiRequest } from "../../api/client";
import DataTable from "../DataTable";
import { formatCurrency, formatPrice } from "../../utils/formatters";
import { getReconBadgeClass, maskAccountDisplay } from "../../utils/cashBankHelpers";

export default function BankAccountsBookPanel({ canManage, canExport, onOpenReconcile }) {
  const today = new Date().toISOString().slice(0, 10);
  const [selectedBankId, setSelectedBankId] = useState("");
  const [fromDate, setFromDate] = useState(`${today.slice(0, 7)}-01`);
  const [toDate, setToDate] = useState(today);
  const [search, setSearch] = useState("");

  const [book, setBook] = useState(null);
  const [accounts, setAccounts] = useState([]);
  const [loading, setLoading] = useState(true);
  const [exporting, setExporting] = useState("");
  const [error, setError] = useState("");
  const [successMsg, setSuccessMsg] = useState("");

  // Modals: Add Bank, Bank Transfer, Cash <-> Bank
  const [addBankOpen, setAddBankOpen] = useState(false);
  const [bankForm, setBankForm] = useState({
    account_name: "",
    bank_name: "",
    account_type: "CURRENT",
    masked_account_number: "",
    ifsc_code: "",
    upi_handle: "",
    opening_balance: "0.00",
    opening_balance_date: today,
  });

  const [transferOpen, setTransferOpen] = useState(false);
  const [trfForm, setTrfForm] = useState({
    from_bank_account_id: "",
    to_bank_account_id: "",
    transfer_date: today,
    amount: "",
    reference_number: "",
    description: "",
  });

  const [cashMoveOpen, setCashMoveOpen] = useState(false);
  const [cashForm, setCashForm] = useState({
    bank_account_id: "",
    transfer_type: "CASH_DEPOSIT",
    transaction_date: today,
    amount: "",
    reference_number: "",
    description: "",
  });

  const [submitting, setSubmitting] = useState(false);

  const loadBankBook = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const [bookRes, glRes] = await Promise.all([
        apiRequest("/api/cash-bank/bank-book", {
          params: {
            bank_account_id: selectedBankId || undefined,
            from_date: fromDate || undefined,
            to_date: toDate || undefined,
            search: search.trim() || undefined,
          },
        }),
        apiRequest("/api/accounting/accounts"),
      ]);
      setBook(bookRes);
      setAccounts(glRes || []);
    } catch (err) {
      setError(err.message || "Unable to load Bank Book.");
    } finally {
      setLoading(false);
    }
  }, [fromDate, search, selectedBankId, toDate]);

  useEffect(() => {
    loadBankBook();
  }, [loadBankBook]);

  async function handleCreateBank(e) {
    e.preventDefault();
    setSubmitting(true);
    setError("");
    try {
      await apiRequest("/api/accounting/bank-accounts", {
        method: "POST",
        body: {
          ...bankForm,
          opening_balance: Number(bankForm.opening_balance || 0).toFixed(2),
        },
      });
      setSuccessMsg(`Created bank account ${bankForm.account_name}.`);
      setAddBankOpen(false);
      setBankForm({
        account_name: "",
        bank_name: "",
        account_type: "CURRENT",
        masked_account_number: "",
        ifsc_code: "",
        upi_handle: "",
        opening_balance: "0.00",
        opening_balance_date: today,
      });
      await loadBankBook();
    } catch (err) {
      setError(err.message || "Unable to create bank account.");
    } finally {
      setSubmitting(false);
    }
  }

  async function handleBankTransfer(e) {
    e.preventDefault();
    setSubmitting(true);
    setError("");
    try {
      const res = await apiRequest("/api/cash-bank/bank-transfers", {
        method: "POST",
        body: {
          ...trfForm,
          amount: Number(trfForm.amount || 0).toFixed(2),
        },
      });
      setSuccessMsg(
        `Transferred ${formatCurrency(res.amount)} from ${res.from_bank_account_name} to ${res.to_bank_account_name} (${res.journal_entry_number}).`
      );
      setTransferOpen(false);
      await loadBankBook();
    } catch (err) {
      setError(err.message || "Bank transfer failed.");
    } finally {
      setSubmitting(false);
    }
  }

  async function handleCashBankMove(e) {
    e.preventDefault();
    setSubmitting(true);
    setError("");
    try {
      const res = await apiRequest("/api/cash-bank/cash-bank-transfer", {
        method: "POST",
        body: {
          ...cashForm,
          amount: Number(cashForm.amount || 0).toFixed(2),
        },
      });
      setSuccessMsg(`Posted ${cashForm.transfer_type === "CASH_DEPOSIT" ? "Cash Deposit" : "Cash Withdrawal"} (${res.journal_entry_number}).`);
      setCashMoveOpen(false);
      await loadBankBook();
    } catch (err) {
      setError(err.message || "Cash-bank movement failed.");
    } finally {
      setSubmitting(false);
    }
  }

  async function handleExport(fmt) {
    setExporting(fmt);
    setError("");
    try {
      await apiDownload(`/api/cash-bank/bank-book/export/${fmt}`, {
        params: {
          bank_account_id: selectedBankId || undefined,
          from_date: fromDate || undefined,
          to_date: toDate || undefined,
          search: search.trim() || undefined,
        },
        defaultFilename: `bank-book-${fromDate}-to-${toDate}.${fmt}`,
      });
    } catch (err) {
      setError(err.message || "Export failed.");
    } finally {
      setExporting("");
    }
  }

  const banks = book?.bank_accounts || [];

  return (
    <div>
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

      <div className="card" style={{ marginBottom: 16 }}>
        <div className="card-header" style={{ flexWrap: "wrap", gap: 10 }}>
          <div>
            <h2 className="card-title">Business Bank Accounts (Masked Display)</h2>
            <div style={{ fontSize: "0.78rem", color: "var(--text-muted)" }}>
              Multi-account balances, cash deposits/withdrawals, inter-bank transfers &amp; statement status
            </div>
          </div>
          {canManage && (
            <div className="toolbar-group" style={{ flexWrap: "wrap" }}>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                disabled={banks.length === 0}
                onClick={() => {
                  setCashForm({
                    bank_account_id: selectedBankId || banks[0]?.id || "",
                    transfer_type: "CASH_DEPOSIT",
                    transaction_date: today,
                    amount: "",
                    reference_number: "",
                    description: "Counter cash deposited to bank",
                  });
                  setCashMoveOpen(true);
                }}
              >
                Cash Deposit / Withdrawal
              </button>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                disabled={banks.length < 2}
                onClick={() => {
                  setTrfForm({
                    from_bank_account_id: banks[0]?.id || "",
                    to_bank_account_id: banks[1]?.id || "",
                    transfer_date: today,
                    amount: "",
                    reference_number: "",
                    description: "Internal bank account transfer",
                  });
                  setTransferOpen(true);
                }}
              >
                <ArrowLeftRight size={14} /> Bank Transfer
              </button>
              <button type="button" className="btn btn-primary btn-sm" onClick={() => setAddBankOpen(true)}>
                <Plus size={14} /> Add Bank Account
              </button>
            </div>
          )}
        </div>

        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(auto-fit, minmax(245px, 1fr))",
            gap: 12,
            padding: "0 16px 16px",
          }}
        >
          {banks.map((b) => {
            const active = selectedBankId === b.id;
            return (
              <div
                key={b.id}
                onClick={() => setSelectedBankId(active ? "" : b.id)}
                style={{
                  border: `1.5px solid ${active ? "#2867A5" : "var(--border)"}`,
                  background: active ? "#F0F6FC" : "#FFFFFF",
                  borderRadius: 8,
                  padding: 12,
                  cursor: "pointer",
                }}
              >
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 6 }}>
                  <div>
                    <div style={{ fontWeight: 700, color: "var(--navy)" }}>{b.account_name}</div>
                    <div style={{ fontSize: "0.76rem", color: "var(--text-muted)" }}>
                      {b.bank_name} · {b.account_type}
                    </div>
                  </div>
                  <Building2 size={16} color="#2867A5" />
                </div>
                <div style={{ fontSize: "0.75rem", color: "var(--text-muted)", marginTop: 6 }} className="num">
                  A/C: {maskAccountDisplay(b.masked_account_number)}
                  {b.ifsc_code ? ` · ${b.ifsc_code}` : ""}
                </div>
                {b.upi_handle && (
                  <div style={{ fontSize: "0.73rem", color: "var(--text-muted)" }}>UPI: {b.upi_handle}</div>
                )}
                <div style={{ marginTop: 8, display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                  <strong className="num" style={{ fontSize: "1.02rem" }}>{formatCurrency(b.current_balance)}</strong>
                  {onOpenReconcile && (
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      onClick={(e) => {
                        e.stopPropagation();
                        onOpenReconcile(b.id);
                      }}
                    >
                      Reconcile ({b.unreconciled_statement_lines})
                    </button>
                  )}
                </div>
              </div>
            );
          })}
          {banks.length === 0 && (
            <div className="empty-state" style={{ padding: 20 }}>
              No bank accounts added yet. Click &quot;Add Bank Account&quot; to begin.
            </div>
          )}
        </div>
      </div>

      {book && (
        <div className="kpi-grid kpi-grid-4" style={{ marginBottom: 16 }}>
          <div className="kpi-card">
            <div className="kpi-label">Book Opening Balance</div>
            <div className="kpi-value num">{formatCurrency(book.opening_balance)}</div>
            <div className="kpi-sub">{book.bank_account ? book.bank_account.account_name : "All Accounts Consolidated"}</div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label">Deposits &amp; Credits</div>
            <div className="kpi-value num" style={{ color: "#15803D" }}>{formatCurrency(book.total_deposits)}</div>
            <div className="kpi-sub">{book.from_date} to {book.to_date}</div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label">Withdrawals &amp; Payments</div>
            <div className="kpi-value num" style={{ color: "#B91C1C" }}>{formatCurrency(book.total_withdrawals)}</div>
            <div className="kpi-sub">Incl. expenses, suppliers, refunds, fees</div>
          </div>
          <div className="kpi-card">
            <div className="kpi-label">Book Closing Balance</div>
            <div className="kpi-value num">{formatCurrency(book.closing_balance)}</div>
            <div className="kpi-sub">
              <span className={`badge ${book.is_reconciled ? "badge-success" : "badge-danger"}`}>
                GL Bank Bal: ₹{formatPrice(book.gl_bank_balance)} (Var: ₹{formatPrice(book.gl_variance)})
              </span>
            </div>
          </div>
        </div>
      )}

      <div className="card">
        <div className="card-header" style={{ flexWrap: "wrap", gap: 10 }}>
          <h2 className="card-title">
            {book?.bank_account ? `Bank Book — ${book.bank_account.account_name}` : "Consolidated Bank Book"}
          </h2>
          <div className="toolbar-group">
            <button type="button" className="btn btn-secondary btn-sm" onClick={loadBankBook} disabled={loading}>
              <RefreshCw size={14} /> Refresh
            </button>
            {canExport && (
              <>
                <button type="button" className="btn btn-secondary btn-sm" onClick={() => handleExport("xlsx")} disabled={!!exporting}>
                  <FileSpreadsheet size={14} /> Excel
                </button>
                <button type="button" className="btn btn-primary btn-sm" onClick={() => handleExport("pdf")} disabled={!!exporting}>
                  <Download size={14} /> PDF
                </button>
              </>
            )}
          </div>
        </div>

        <div className="filter-bar" style={{ padding: "0 16px 12px" }}>
          <div className="filter-search">
            <div className="input-icon-wrap">
              <Search size={15} className="input-icon-left" />
              <input
                type="search"
                className="input input-with-icon"
                placeholder="Search reference, description, journal..."
                value={search}
                onChange={(e) => setSearch(e.target.value)}
              />
            </div>
          </div>
          <select className="select" style={{ width: 210 }} value={selectedBankId} onChange={(e) => setSelectedBankId(e.target.value)}>
            <option value="">All Bank Accounts (Consolidated)</option>
            {banks.map((b) => (
              <option key={b.id} value={b.id}>
                {b.account_name} ({b.bank_name})
              </option>
            ))}
          </select>
          <input type="date" className="input" style={{ width: 145 }} value={fromDate} onChange={(e) => setFromDate(e.target.value)} />
          <input type="date" className="input" style={{ width: 145 }} value={toDate} onChange={(e) => setToDate(e.target.value)} />
        </div>

        <DataTable
          columns={[
            { key: "dt", label: "Date", render: (e) => e.entry_date },
            { key: "acct", label: "Bank Account", render: (e) => <strong>{e.bank_account_name}</strong> },
            { key: "type", label: "Type", render: (e) => <span className="badge badge-neutral">{e.transaction_type}</span> },
            {
              key: "desc",
              label: "Reference / Description",
              render: (e) => (
                <div>
                  <div style={{ fontWeight: 500 }}>{e.document_or_ref}</div>
                  <div style={{ fontSize: "0.73rem", color: "var(--text-muted)" }}>{e.description}</div>
                </div>
              ),
            },
            {
              key: "dep",
              label: "Deposit (₹)",
              headerClassName: "text-right",
              cellClassName: "text-right num",
              render: (e) =>
                Number(e.deposit_amount) > 0 ? <span style={{ color: "#15803D" }}>+{formatPrice(e.deposit_amount)}</span> : "—",
            },
            {
              key: "wd",
              label: "Withdrawal (₹)",
              headerClassName: "text-right",
              cellClassName: "text-right num",
              render: (e) =>
                Number(e.withdrawal_amount) > 0 ? <span style={{ color: "#B91C1C" }}>-{formatPrice(e.withdrawal_amount)}</span> : "—",
            },
            {
              key: "bal",
              label: "Running Bal (₹)",
              headerClassName: "text-right",
              cellClassName: "text-right num",
              render: (e) => <strong>{formatPrice(e.running_balance)}</strong>,
            },
            {
              key: "rec",
              label: "Recon",
              render: (e) => <span className={`badge ${getReconBadgeClass(e.reconciliation_status)}`}>{e.reconciliation_status}</span>,
            },
          ]}
          rows={book?.entries || []}
          rowKey={(e) => e.entry_id}
          loading={loading}
          emptyMessage="No bank book transactions recorded in this date window."
        />
      </div>

      {addBankOpen && (
        <div className="modal-backdrop" role="dialog" aria-modal="true">
          <div className="modal-panel" style={{ maxWidth: 540 }}>
            <div className="modal-header">
              <h3>Add Business Bank Account</h3>
              <button type="button" className="icon-btn" onClick={() => setAddBankOpen(false)}><X size={16} /></button>
            </div>
            <form onSubmit={handleCreateBank}>
              <div className="modal-body">
                <div className="form-grid-2">
                  <div className="field">
                    <label>Account Label *</label>
                    <input className="input" value={bankForm.account_name} onChange={(e) => setBankForm((f) => ({ ...f, account_name: e.target.value }))} placeholder="e.g. HDFC Main Current" required />
                  </div>
                  <div className="field">
                    <label>Bank Name *</label>
                    <input className="input" value={bankForm.bank_name} onChange={(e) => setBankForm((f) => ({ ...f, bank_name: e.target.value }))} placeholder="HDFC Bank" required />
                  </div>
                </div>
                <div className="form-grid-3">
                  <div className="field">
                    <label>Account Type</label>
                    <select className="select" value={bankForm.account_type} onChange={(e) => setBankForm((f) => ({ ...f, account_type: e.target.value }))}>
                      <option value="CURRENT">Current Account</option>
                      <option value="SAVINGS">Savings Account</option>
                      <option value="OD_CC">OD / CC Account</option>
                      <option value="UPI_MERCHANT">UPI Merchant</option>
                    </select>
                  </div>
                  <div className="field">
                    <label>Last 4 / Masked No.</label>
                    <input className="input num" value={bankForm.masked_account_number} onChange={(e) => setBankForm((f) => ({ ...f, masked_account_number: e.target.value }))} placeholder="XXXX4321" />
                  </div>
                  <div className="field">
                    <label>IFSC Code</label>
                    <input className="input num" value={bankForm.ifsc_code} onChange={(e) => setBankForm((f) => ({ ...f, ifsc_code: e.target.value }))} placeholder="HDFC0001234" />
                  </div>
                </div>
                <div className="form-grid-3">
                  <div className="field">
                    <label>Merchant UPI ID (Optional)</label>
                    <input className="input" value={bankForm.upi_handle} onChange={(e) => setBankForm((f) => ({ ...f, upi_handle: e.target.value }))} placeholder="shop@hdfcbank" />
                  </div>
                  <div className="field">
                    <label>Opening Balance (₹)</label>
                    <input type="number" step="0.01" min="0" className="input text-right" value={bankForm.opening_balance} onChange={(e) => setBankForm((f) => ({ ...f, opening_balance: e.target.value }))} />
                  </div>
                  <div className="field">
                    <label>As of Date</label>
                    <input type="date" className="input" value={bankForm.opening_balance_date} onChange={(e) => setBankForm((f) => ({ ...f, opening_balance_date: e.target.value }))} />
                  </div>
                </div>
              </div>
              <div className="modal-footer">
                <button type="button" className="btn btn-secondary" onClick={() => setAddBankOpen(false)}>Cancel</button>
                <button type="submit" className="btn btn-primary" disabled={submitting}>{submitting ? "Creating..." : "Create Bank Account"}</button>
              </div>
            </form>
          </div>
        </div>
      )}

      {transferOpen && (
        <div className="modal-backdrop" role="dialog" aria-modal="true">
          <div className="modal-panel" style={{ maxWidth: 500 }}>
            <div className="modal-header">
              <h3>Transfer Between Bank Accounts</h3>
              <button type="button" className="icon-btn" onClick={() => setTransferOpen(false)}><X size={16} /></button>
            </div>
            <form onSubmit={handleBankTransfer}>
              <div className="modal-body">
                <p style={{ fontSize: "0.8rem", color: "var(--text-muted)", marginTop: 0 }}>
                  Internal bank transfers move funds between accounts cleanly without affecting sales revenue or expenses.
                </p>
                <div className="form-grid-2">
                  <div className="field">
                    <label>From Account *</label>
                    <select className="select" value={trfForm.from_bank_account_id} onChange={(e) => setTrfForm((f) => ({ ...f, from_bank_account_id: e.target.value }))} required>
                      {banks.map((b) => <option key={b.id} value={b.id}>{b.account_name} (₹{formatPrice(b.current_balance)})</option>)}
                    </select>
                  </div>
                  <div className="field">
                    <label>To Account *</label>
                    <select className="select" value={trfForm.to_bank_account_id} onChange={(e) => setTrfForm((f) => ({ ...f, to_bank_account_id: e.target.value }))} required>
                      {banks.map((b) => <option key={b.id} value={b.id}>{b.account_name} (₹{formatPrice(b.current_balance)})</option>)}
                    </select>
                  </div>
                </div>
                <div className="form-grid-2">
                  <div className="field">
                    <label>Transfer Date *</label>
                    <input type="date" className="input" value={trfForm.transfer_date} onChange={(e) => setTrfForm((f) => ({ ...f, transfer_date: e.target.value }))} required />
                  </div>
                  <div className="field">
                    <label>Amount (₹) *</label>
                    <input type="number" step="0.01" min="0.01" className="input text-right" value={trfForm.amount} onChange={(e) => setTrfForm((f) => ({ ...f, amount: e.target.value }))} required />
                  </div>
                </div>
                <div className="form-grid-2">
                  <div className="field">
                    <label>Reference / NEFT / IMPS</label>
                    <input className="input" value={trfForm.reference_number} onChange={(e) => setTrfForm((f) => ({ ...f, reference_number: e.target.value }))} />
                  </div>
                  <div className="field">
                    <label>Description *</label>
                    <input className="input" value={trfForm.description} onChange={(e) => setTrfForm((f) => ({ ...f, description: e.target.value }))} required />
                  </div>
                </div>
              </div>
              <div className="modal-footer">
                <button type="button" className="btn btn-secondary" onClick={() => setTransferOpen(false)}>Cancel</button>
                <button type="submit" className="btn btn-primary" disabled={submitting}>{submitting ? "Posting..." : "Post Bank Transfer"}</button>
              </div>
            </form>
          </div>
        </div>
      )}

      {cashMoveOpen && (
        <div className="modal-backdrop" role="dialog" aria-modal="true">
          <div className="modal-panel" style={{ maxWidth: 480 }}>
            <div className="modal-header">
              <h3>Cash Deposit / Bank Withdrawal (Cash 1010 ↔ Bank)</h3>
              <button type="button" className="icon-btn" onClick={() => setCashMoveOpen(false)}><X size={16} /></button>
            </div>
            <form onSubmit={handleCashBankMove}>
              <div className="modal-body">
                <div className="form-grid-2">
                  <div className="field">
                    <label>Movement Type *</label>
                    <select className="select" value={cashForm.transfer_type} onChange={(e) => setCashForm((f) => ({ ...f, transfer_type: e.target.value }))}>
                      <option value="CASH_DEPOSIT">Cash Deposit (Cash → Bank)</option>
                      <option value="CASH_WITHDRAWAL">Cash Withdrawal (Bank → Cash)</option>
                    </select>
                  </div>
                  <div className="field">
                    <label>Bank Account *</label>
                    <select className="select" value={cashForm.bank_account_id} onChange={(e) => setCashForm((f) => ({ ...f, bank_account_id: e.target.value }))} required>
                      {banks.map((b) => <option key={b.id} value={b.id}>{b.account_name} (₹{formatPrice(b.current_balance)})</option>)}
                    </select>
                  </div>
                </div>
                <div className="form-grid-2">
                  <div className="field">
                    <label>Date *</label>
                    <input type="date" className="input" value={cashForm.transaction_date} onChange={(e) => setCashForm((f) => ({ ...f, transaction_date: e.target.value }))} required />
                  </div>
                  <div className="field">
                    <label>Amount (₹) *</label>
                    <input type="number" step="0.01" min="0.01" className="input text-right" value={cashForm.amount} onChange={(e) => setCashForm((f) => ({ ...f, amount: e.target.value }))} required />
                  </div>
                </div>
                <div className="form-grid-2">
                  <div className="field">
                    <label>Slip / Cheque Ref</label>
                    <input className="input" value={cashForm.reference_number} onChange={(e) => setCashForm((f) => ({ ...f, reference_number: e.target.value }))} />
                  </div>
                  <div className="field">
                    <label>Description *</label>
                    <input className="input" value={cashForm.description} onChange={(e) => setCashForm((f) => ({ ...f, description: e.target.value }))} required />
                  </div>
                </div>
              </div>
              <div className="modal-footer">
                <button type="button" className="btn btn-secondary" onClick={() => setCashMoveOpen(false)}>Cancel</button>
                <button type="submit" className="btn btn-primary" disabled={submitting}>{submitting ? "Posting..." : "Post Cash-Bank Entry"}</button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
