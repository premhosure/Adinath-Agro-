import { useCallback, useEffect, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { AlertCircle, CheckCircle2, Eye, Plus, RotateCcw, Save, X } from "lucide-react";
import { apiRequest } from "../api/client";
import ConfirmDialog from "../components/ConfirmDialog";
import DataTable from "../components/DataTable";
import BackupRecoveryPanel from "../components/settings/BackupRecoveryPanel";
import AuditLogsPanel from "../components/settings/AuditLogsPanel";
import ConfigurationChecklistPanel from "../components/settings/ConfigurationChecklistPanel";
import FiscalPeriodsPanel from "../components/settings/FiscalPeriodsPanel";
import SystemHealthPanel from "../components/settings/SystemHealthPanel";
import UserManagementPanel from "../components/users/UserManagementPanel";
import { useAuth } from "../context/AuthContext";
import { canAccessAuditLogs } from "../utils/auditHelpers";
import { canAccessSystemHealth, hasAuthPermission } from "../utils/authHelpers";
import { formatPrice } from "../utils/formatters";

export default function SettingsPage() {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const { user } = useAuth();
  const canViewUsers = hasAuthPermission(user, "users:view");
  const canViewBackup = hasAuthPermission(user, "backup:view");
  const canManageBackup = hasAuthPermission(user, "backup:manage");
  const canViewFiscal = hasAuthPermission(user, "fiscal:view");
  const canViewAudit = canAccessAuditLogs(user);
  const canViewSystemHealth = canAccessSystemHealth(user);
  const canManageSettings = hasAuthPermission(user, "settings:manage");
  const initialTab = searchParams.get("tab");
  const [settingsRefreshKey, setSettingsRefreshKey] = useState(0);
  const validTabs = new Set(["accounts", "shop", "journals", "bank", "petty", "users", "fiscal", "backup", "audit", "health"]);
  const [tab, setTab] = useState(validTabs.has(initialTab) ? initialTab : "accounts");
  const [error, setError] = useState("");
  const [successMsg, setSuccessMsg] = useState("");

  const [accounts, setAccounts] = useState([]);
  const [journals, setJournals] = useState([]);
  const [journalTotal, setJournalTotal] = useState(0);
  const [journalPage, setJournalPage] = useState(1);
  const [bankAccounts, setBankAccounts] = useState([]);
  const [bankTxns, setBankTxns] = useState([]);
  const [funds, setFunds] = useState([]);
  const [pcTxns, setPcTxns] = useState([]);
  const [shopSettings, setShopSettings] = useState(null);
  const [shopForm, setShopForm] = useState({
    shop_name: "ADINATH AGRO SERVICE",
    business_type: "Agricultural Products Shop Management",
    owner_name: "",
    phone: "",
    email: "",
    gstin: "",
    state_code: "",
    address: "",
    financial_year_label: "April to March",
    invoice_prefix: "INV",
    next_invoice_number: "1",
    print_size: "A4",
    print_format: "Standard A4",
    enable_round_off: true,
    authorized_signatory_name: "",
    invoice_footer_note: "Thank you for your business!",
  });
  const [savingShop, setSavingShop] = useState(false);
  const [loading, setLoading] = useState(true);

  const [viewingJournal, setViewingJournal] = useState(null);
  const [reverseTarget, setReverseTarget] = useState(null);
  const [reversing, setReversing] = useState(false);

  // Add account state
  const [accModal, setAccModal] = useState(false);
  const [accForm, setAccForm] = useState({
    code: "",
    name: "",
    account_type: "EXPENSE",
    description: "",
  });

  // Manual journal state
  const [jeModal, setJeModal] = useState(false);
  const [jeForm, setJeForm] = useState({
    entry_date: new Date().toISOString().slice(0, 10),
    reference_number: "",
    description: "",
    debit_account_id: "",
    credit_account_id: "",
    amount: "0.00",
  });

  // Bank & Petty cash forms
  const [bankModal, setBankModal] = useState(false);
  const [bankForm, setBankForm] = useState({
    account_name: "",
    bank_name: "",
    account_type: "CURRENT",
    masked_account_number: "",
    ifsc_code: "",
    upi_handle: "",
    opening_balance: "0.00",
  });
  const [bankTxnModal, setBankTxnModal] = useState(false);
  const [bankTxnForm, setBankTxnForm] = useState({
    bank_account_id: "",
    transaction_date: new Date().toISOString().slice(0, 10),
    transaction_type: "DEPOSIT",
    amount: "0.00",
    counter_account_id: "",
    description: "",
  });

  const [pcModal, setPcModal] = useState(false);
  const [pcForm, setPcForm] = useState({ name: "", float_limit: "5000.00" });
  const [pcTxnModal, setPcTxnModal] = useState(false);
  const [pcTxnForm, setPcTxnForm] = useState({
    fund_id: "",
    transaction_date: new Date().toISOString().slice(0, 10),
    transaction_type: "REPLENISHMENT",
    amount: "0.00",
    counter_account_id: "",
    description: "",
  });

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const [accRes, jeRes, bRes, btRes, pfRes, ptRes, shopRes] = await Promise.all([
        apiRequest("/api/accounting/accounts"),
        apiRequest("/api/accounting/journals", { params: { page: journalPage, page_size: 20 } }),
        apiRequest("/api/accounting/bank-accounts"),
        apiRequest("/api/accounting/bank-transactions"),
        apiRequest("/api/accounting/petty-cash-funds"),
        apiRequest("/api/accounting/petty-cash-transactions"),
        apiRequest("/api/billing/shop-settings").catch(() => null),
      ]);
      setAccounts(accRes || []);
      setJournals(jeRes?.items || []);
      setJournalTotal(jeRes?.total || 0);
      setBankAccounts(bRes || []);
      setBankTxns(btRes || []);
      setFunds(pfRes || []);
      setPcTxns(ptRes || []);
      if (shopRes) {
        setShopSettings(shopRes);
        setShopForm({
          shop_name: shopRes.shop_name || "ADINATH AGRO SERVICE",
          business_type: shopRes.business_type || "",
          owner_name: shopRes.owner_name || "",
          phone: shopRes.phone || "",
          email: shopRes.email || "",
          gstin: shopRes.gstin || "",
          state_code: shopRes.state_code || "",
          address: shopRes.address || "",
          financial_year_label: shopRes.financial_year_label || "April to March",
          invoice_prefix: shopRes.invoice_prefix || "INV",
          next_invoice_number: String(shopRes.next_invoice_number ?? 1),
          print_size: shopRes.print_size || "A4",
          print_format: shopRes.print_format || "Standard A4",
          enable_round_off: Boolean(shopRes.enable_round_off),
          authorized_signatory_name: shopRes.authorized_signatory_name || "",
          invoice_footer_note: shopRes.invoice_footer_note || "",
        });
      }
    } catch (err) {
      setError(err.message || "Unable to load accounting ledger data.");
    } finally {
      setLoading(false);
    }
  }, [journalPage]);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  async function handleCreateAccount(e) {
    e.preventDefault();
    setError("");
    try {
      await apiRequest("/api/accounting/accounts", {
        method: "POST",
        body: {
          code: accForm.code.trim(),
          name: accForm.name.trim(),
          account_type: accForm.account_type,
          description: accForm.description.trim() || null,
        },
      });
      setAccModal(false);
      setAccForm({ code: "", name: "", account_type: "EXPENSE", description: "" });
      setSuccessMsg("Ledger account created.");
      await loadAll();
    } catch (err) {
      setError(err.message || "Unable to create account.");
    }
  }

  async function handleCreateJournal(e) {
    e.preventDefault();
    setError("");
    const amt = Number(jeForm.amount || 0);
    if (!jeForm.debit_account_id || !jeForm.credit_account_id || amt <= 0) {
      setError("Select distinct debit/credit accounts and a positive amount.");
      return;
    }
    try {
      const created = await apiRequest("/api/accounting/journals", {
        method: "POST",
        body: {
          entry_date: jeForm.entry_date,
          reference_number: jeForm.reference_number.trim() || null,
          description: jeForm.description.trim(),
          auto_post: true,
          lines: [
            { account_id: jeForm.debit_account_id, debit_amount: String(amt) },
            { account_id: jeForm.credit_account_id, credit_amount: String(amt) },
          ],
        },
      });
      setJeModal(false);
      setSuccessMsg(`Posted ${created.entry_number}.`);
      await loadAll();
    } catch (err) {
      setError(err.message || "Unable to post journal entry.");
    }
  }

  async function handleReverseJournal(reason) {
    if (!reverseTarget) return;
    setReversing(true);
    setError("");
    try {
      const rev = await apiRequest(`/api/accounting/journals/${reverseTarget.id}/reverse`, {
        method: "POST",
        body: { reason },
      });
      setReverseTarget(null);
      setSuccessMsg(`Posted reversal ${rev.entry_number} for ${reverseTarget.entry_number}.`);
      await loadAll();
    } catch (err) {
      setError(err.message || "Reversal failed.");
      setReverseTarget(null);
    } finally {
      setReversing(false);
    }
  }

  async function handleCreateBank(e) {
    e.preventDefault();
    setError("");
    try {
      await apiRequest("/api/accounting/bank-accounts", {
        method: "POST",
        body: bankForm,
      });
      setBankModal(false);
      setBankForm({
        account_name: "",
        bank_name: "",
        account_type: "CURRENT",
        masked_account_number: "",
        ifsc_code: "",
        upi_handle: "",
        opening_balance: "0.00",
      });
      setSuccessMsg("Bank account created.");
      await loadAll();
    } catch (err) {
      setError(err.message || "Unable to create bank account.");
    }
  }

  async function handleCreateBankTxn(e) {
    e.preventDefault();
    setError("");
    try {
      await apiRequest(
        `/api/accounting/bank-accounts/${bankTxnForm.bank_account_id}/transactions`,
        {
          method: "POST",
          body: {
            transaction_date: bankTxnForm.transaction_date,
            transaction_type: bankTxnForm.transaction_type,
            amount: bankTxnForm.amount,
            counter_account_id: bankTxnForm.counter_account_id,
            description: bankTxnForm.description,
          },
        }
      );
      setBankTxnModal(false);
      setSuccessMsg("Bank transaction recorded and GL journal posted.");
      await loadAll();
    } catch (err) {
      setError(err.message || "Unable to record bank transaction.");
    }
  }

  async function handleCreateFund(e) {
    e.preventDefault();
    setError("");
    try {
      await apiRequest("/api/accounting/petty-cash-funds", {
        method: "POST",
        body: pcForm,
      });
      setPcModal(false);
      setPcForm({ name: "", float_limit: "5000.00" });
      setSuccessMsg("Petty cash fund created.");
      await loadAll();
    } catch (err) {
      setError(err.message || "Unable to create petty cash fund.");
    }
  }

  async function handleCreatePcTxn(e) {
    e.preventDefault();
    setError("");
    try {
      await apiRequest(
        `/api/accounting/petty-cash-funds/${pcTxnForm.fund_id}/transactions`,
        {
          method: "POST",
          body: {
            transaction_date: pcTxnForm.transaction_date,
            transaction_type: pcTxnForm.transaction_type,
            amount: pcTxnForm.amount,
            counter_account_id: pcTxnForm.counter_account_id,
            description: pcTxnForm.description,
          },
        }
      );
      setPcTxnModal(false);
      setSuccessMsg("Petty cash transaction recorded and GL journal posted.");
      await loadAll();
    } catch (err) {
      setError(err.message || "Unable to record petty cash transaction.");
    }
  }

  async function handleSaveShopSettings(e) {
    e.preventDefault();
    setError("");
    setSuccessMsg("");
    setSavingShop(true);
    try {
      const updated = await apiRequest("/api/billing/shop-settings", {
        method: "PUT",
        body: {
          shop_name: shopForm.shop_name.trim(),
          business_type: shopForm.business_type.trim() || null,
          owner_name: shopForm.owner_name.trim() || null,
          phone: shopForm.phone.trim() || null,
          email: shopForm.email.trim() || null,
          gstin: shopForm.gstin.trim() ? shopForm.gstin.trim().toUpperCase() : null,
          state_code: shopForm.state_code.trim() || null,
          address: shopForm.address.trim() || null,
          financial_year_label: shopForm.financial_year_label.trim() || "April to March",
          invoice_prefix: shopForm.invoice_prefix.trim().toUpperCase(),
          next_invoice_number: Number(shopForm.next_invoice_number || 1),
          print_size: shopForm.print_size,
          print_format: shopForm.print_format,
          enable_round_off: Boolean(shopForm.enable_round_off),
          authorized_signatory_name: shopForm.authorized_signatory_name.trim() || null,
          invoice_footer_note: shopForm.invoice_footer_note.trim() || null,
        },
      });
      setShopSettings(updated);
      setSettingsRefreshKey((k) => k + 1);
      setSuccessMsg("Shop profile & invoice preferences saved.");
    } catch (err) {
      setError(err.message || "Unable to save shop settings.");
    } finally {
      setSavingShop(false);
    }
  }

  return (
    <>
      <div className="page-header-row">
        <div>
          <h1 className="page-title">Settings &amp; Accounting Setup</h1>
          <div className="page-breadcrumb">Adinath Agro Service / Settings / Accounting</div>
          <p className="page-subtitle">
            Chart of Accounts, double-entry journal ledger, bank accounts, and petty cash controls
          </p>
        </div>

        <div className="header-actions">
          <button type="button" className="btn btn-secondary" onClick={() => setAccModal(true)}>
            <Plus size={15} /> Add Account
          </button>
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => {
              setJeForm((f) => ({
                ...f,
                debit_account_id: accounts[0]?.id || "",
                credit_account_id: accounts[1]?.id || "",
              }));
              setJeModal(true);
            }}
          >
            <Plus size={15} /> Manual Journal
          </button>
        </div>
      </div>

      <div className="tab-strip">
        <button
          type="button"
          className={`tab-btn${tab === "accounts" ? " active" : ""}`}
          onClick={() => setTab("accounts")}
        >
          Chart of Accounts
        </button>
        <button
          type="button"
          className={`tab-btn${tab === "shop" ? " active" : ""}`}
          onClick={() => setTab("shop")}
        >
          Shop &amp; Invoice Settings
        </button>
        <button
          type="button"
          className={`tab-btn${tab === "journals" ? " active" : ""}`}
          onClick={() => setTab("journals")}
        >
          Journal Entries ({journalTotal})
        </button>
        <button
          type="button"
          className={`tab-btn${tab === "bank" ? " active" : ""}`}
          onClick={() => setTab("bank")}
        >
          Bank Accounts ({bankAccounts.length})
        </button>
        <button
          type="button"
          className={`tab-btn${tab === "petty" ? " active" : ""}`}
          onClick={() => {
            setTab("petty");
            setSearchParams({ tab: "petty" }, { replace: true });
          }}
        >
          Petty Cash ({funds.length})
        </button>
        {canViewUsers && (
          <button
            type="button"
            className={`tab-btn${tab === "users" ? " active" : ""}`}
            onClick={() => {
              setTab("users");
              setSearchParams({ tab: "users" }, { replace: true });
            }}
          >
            Users &amp; Roles
          </button>
        )}
        {canViewFiscal && (
          <button
            type="button"
            className={`tab-btn${tab === "fiscal" ? " active" : ""}`}
            onClick={() => {
              setTab("fiscal");
              setSearchParams({ tab: "fiscal" }, { replace: true });
            }}
          >
            Financial Years &amp; Periods
          </button>
        )}
        {canViewBackup && (
          <button
            type="button"
            className={`tab-btn${tab === "backup" ? " active" : ""}`}
            onClick={() => {
              setTab("backup");
              setSearchParams({ tab: "backup" }, { replace: true });
            }}
          >
            Backup &amp; Recovery
          </button>
        )}
        {canViewAudit && (
          <button
            type="button"
            className={`tab-btn${tab === "audit" ? " active" : ""}`}
            onClick={() => {
              setTab("audit");
              setSearchParams({ tab: "audit" }, { replace: true });
            }}
          >
            Audit Logs
          </button>
        )}
        {canViewSystemHealth && (
          <button
            type="button"
            className={`tab-btn${tab === "health" ? " active" : ""}`}
            onClick={() => {
              setTab("health");
              setSearchParams({ tab: "health" }, { replace: true });
            }}
          >
            System Health
          </button>
        )}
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

      {tab === "users" && canViewUsers && <UserManagementPanel />}

      {tab === "fiscal" && canViewFiscal && <FiscalPeriodsPanel />}

      {tab === "backup" && canViewBackup && <BackupRecoveryPanel canManage={canManageBackup} />}

      {tab === "audit" && canViewAudit && <AuditLogsPanel />}

      {tab === "health" && canViewSystemHealth && <SystemHealthPanel />}

      {tab === "shop" && (
        <>
        <div className="card">
          <div className="card-header">
            <h2 className="card-title">Invoice Settings &amp; Store Identity</h2>
          </div>
          <form onSubmit={handleSaveShopSettings} className="modal-body">
            <div className="form-grid-2">
              <div className="field">
                <label>Shop Name *</label>
                <input
                  className="input"
                  value={shopForm.shop_name}
                  onChange={(e) => setShopForm((f) => ({ ...f, shop_name: e.target.value }))}
                  required
                />
              </div>
              <div className="field">
                <label>Business Type</label>
                <input
                  className="input"
                  value={shopForm.business_type}
                  onChange={(e) => setShopForm((f) => ({ ...f, business_type: e.target.value }))}
                />
              </div>
              <div className="field">
                <label>Owner Name</label>
                <input
                  className="input"
                  value={shopForm.owner_name}
                  onChange={(e) => setShopForm((f) => ({ ...f, owner_name: e.target.value }))}
                  placeholder="Enter proprietor name"
                />
              </div>
              <div className="field">
                <label>Phone Number</label>
                <input
                  className="input"
                  value={shopForm.phone}
                  onChange={(e) => setShopForm((f) => ({ ...f, phone: e.target.value }))}
                  placeholder="Configured store contact number"
                />
              </div>
              <div className="field">
                <label>Email</label>
                <input
                  type="email"
                  className="input"
                  value={shopForm.email}
                  onChange={(e) => setShopForm((f) => ({ ...f, email: e.target.value }))}
                  placeholder="Configured store email"
                />
              </div>
              <div className="form-grid-2">
                <div className="field">
                  <label>GSTIN</label>
                  <input
                    className="input"
                    maxLength={15}
                    value={shopForm.gstin}
                    onChange={(e) =>
                      setShopForm((f) => ({
                        ...f,
                        gstin: e.target.value.toUpperCase(),
                        state_code:
                          e.target.value.length >= 2 && /^[0-9]{2}/.test(e.target.value)
                            ? e.target.value.slice(0, 2)
                            : f.state_code,
                      }))
                    }
                    placeholder="15-char GSTIN (leave blank if unregistered)"
                  />
                </div>
                <div className="field">
                  <label>State Code</label>
                  <input
                    className="input num"
                    maxLength={2}
                    value={shopForm.state_code}
                    onChange={(e) => setShopForm((f) => ({ ...f, state_code: e.target.value }))}
                    placeholder="e.g. 29"
                  />
                </div>
              </div>
            </div>

            <div className="field">
              <label>Address</label>
              <input
                className="input"
                value={shopForm.address}
                onChange={(e) => setShopForm((f) => ({ ...f, address: e.target.value }))}
                placeholder="Configured shop street, city, state, PIN"
              />
            </div>

            <div className="form-grid-2">
              <div className="field">
                <label>Default Currency</label>
                <input className="input" value="INR - Indian Rupee (₹)" readOnly />
              </div>
              <div className="field">
                <label>Financial Year</label>
                <select
                  className="select"
                  value={shopForm.financial_year_label}
                  onChange={(e) =>
                    setShopForm((f) => ({ ...f, financial_year_label: e.target.value }))
                  }
                >
                  <option value="April to March">April to March</option>
                  <option value="January to December">January to December</option>
                </select>
              </div>
            </div>

            <div className="card" style={{ padding: 14, background: "var(--bg-subtle)" }}>
              <div className="card-title" style={{ marginBottom: 10 }}>
                Invoice Preferences &amp; Printing
              </div>
              <div className="form-grid-3">
                <div className="field">
                  <label>Invoice Prefix *</label>
                  <input
                    className="input"
                    maxLength={16}
                    value={shopForm.invoice_prefix}
                    onChange={(e) =>
                      setShopForm((f) => ({ ...f, invoice_prefix: e.target.value.toUpperCase() }))
                    }
                    required
                  />
                </div>
                <div className="field">
                  <label>Next Number *</label>
                  <input
                    type="number"
                    min={1}
                    className="input num"
                    value={shopForm.next_invoice_number}
                    onChange={(e) =>
                      setShopForm((f) => ({ ...f, next_invoice_number: e.target.value }))
                    }
                    required
                  />
                </div>
                <div className="field">
                  <label>Print Size</label>
                  <select
                    className="select"
                    value={shopForm.print_size}
                    onChange={(e) => setShopForm((f) => ({ ...f, print_size: e.target.value }))}
                  >
                    <option value="A4">A4</option>
                    <option value="A5">A5</option>
                    <option value="THERMAL">Thermal</option>
                  </select>
                </div>
                <div className="field">
                  <label>Default Print Format</label>
                  <select
                    className="select"
                    value={shopForm.print_format}
                    onChange={(e) => setShopForm((f) => ({ ...f, print_format: e.target.value }))}
                  >
                    <option value="Standard A4">Standard A4</option>
                    <option value="Compact A5">Compact A5</option>
                    <option value="Thermal 80mm">Thermal 80mm</option>
                  </select>
                </div>
                <div className="field">
                  <label>Authorized Signatory Label</label>
                  <input
                    className="input"
                    value={shopForm.authorized_signatory_name}
                    onChange={(e) =>
                      setShopForm((f) => ({ ...f, authorized_signatory_name: e.target.value }))
                    }
                    placeholder="Optional signatory name"
                  />
                </div>
                <div className="field" style={{ gridColumn: "span 2" }}>
                  <label>Invoice Footer Note</label>
                  <input
                    className="input"
                    value={shopForm.invoice_footer_note}
                    onChange={(e) =>
                      setShopForm((f) => ({ ...f, invoice_footer_note: e.target.value }))
                    }
                  />
                </div>
              </div>

              <div className="checkbox-row" style={{ marginTop: 10 }}>
                <label className="checkbox-label">
                  <input
                    type="checkbox"
                    checked={shopForm.enable_round_off}
                    onChange={(e) =>
                      setShopForm((f) => ({ ...f, enable_round_off: e.target.checked }))
                    }
                  />
                  <span>Enable automatic round-off on invoices</span>
                </label>
              </div>
            </div>

            {shopSettings && (
              <div className="alert" style={{ background: "#eef4fb", color: "var(--navy)" }}>
                <span>
                  Policy Status — Revenue Recognition:{" "}
                  <strong>{shopSettings.revenue_recognition_policy}</strong> · GST Time of Supply:{" "}
                  <strong>{shopSettings.gst_time_of_supply_policy}</strong>
                </span>
              </div>
            )}

            <div className="modal-footer" style={{ padding: "12px 0 0", background: "transparent" }}>
              <button type="submit" className="btn btn-primary" disabled={savingShop}>
                <Save size={15} /> {savingShop ? "Saving..." : "Save Changes"}
              </button>
            </div>
          </form>
        </div>
        {canManageSettings && <ConfigurationChecklistPanel refreshKey={settingsRefreshKey} />}
        </>
      )}

      {tab === "accounts" && (
        <div className="card">
          <div className="card-header">
            <h2 className="card-title">Chart of Accounts</h2>
          </div>
          <DataTable
            columns={[
              { key: "code", label: "Code", cellClassName: "num", render: (a) => <strong>{a.code}</strong> },
              { key: "name", label: "Account Name", render: (a) => a.name },
              { key: "type", label: "Type", render: (a) => a.account_type },
              { key: "normal", label: "Normal", render: (a) => a.normal_balance },
              {
                key: "debit",
                label: "Debit (₹)",
                headerClassName: "text-right",
                cellClassName: "text-right num",
                render: (a) => formatPrice(a.total_debit),
              },
              {
                key: "credit",
                label: "Credit (₹)",
                headerClassName: "text-right",
                cellClassName: "text-right num",
                render: (a) => formatPrice(a.total_credit),
              },
              {
                key: "balance",
                label: "Net Balance (₹)",
                headerClassName: "text-right",
                cellClassName: "text-right num",
                render: (a) => <strong>{formatPrice(a.net_balance)}</strong>,
              },
            ]}
            rows={accounts}
            rowKey={(a) => a.id}
            loading={loading}
          />
        </div>
      )}

      {tab === "journals" && (
        <div className="card">
          <div className="card-header">
            <h2 className="card-title">Double-Entry Journals</h2>
          </div>
          <DataTable
            columns={[
              { key: "num", label: "Entry No.", cellClassName: "num", render: (j) => <strong>{j.entry_number}</strong> },
              { key: "date", label: "Date", render: (j) => j.entry_date },
              { key: "src", label: "Source", render: (j) => j.source_type },
              { key: "desc", label: "Description", render: (j) => j.description },
              {
                key: "amt",
                label: "Amount (₹)",
                headerClassName: "text-right",
                cellClassName: "text-right num",
                render: (j) => formatPrice(j.total_debit),
              },
              {
                key: "status",
                label: "Status",
                render: (j) => (
                  <span
                    className={`badge ${
                      j.status === "POSTED"
                        ? "badge-success"
                        : j.status === "REVERSED"
                          ? "badge-warn"
                          : "badge-neutral"
                    }`}
                  >
                    {j.status}
                  </span>
                ),
              },
              {
                key: "actions",
                label: "Actions",
                headerClassName: "text-center",
                cellClassName: "text-center",
                render: (j) => (
                  <div className="table-actions-cell">
                    <button
                      type="button"
                      className="icon-btn"
                      title={`View ${j.entry_number}`}
                      onClick={() => setViewingJournal(j)}
                    >
                      <Eye size={14} />
                    </button>
                    {j.status === "POSTED" && (
                      <button
                        type="button"
                        className="icon-btn icon-btn-danger"
                        title={`Reverse ${j.entry_number}`}
                        onClick={() => setReverseTarget(j)}
                      >
                        <RotateCcw size={14} />
                      </button>
                    )}
                  </div>
                ),
              },
            ]}
            rows={journals}
            rowKey={(j) => j.id}
            loading={loading}
            emptyMessage="No journal entries posted yet."
            pagination={{
              page: journalPage,
              pageSize: 20,
              total: journalTotal,
              onPageChange: setJournalPage,
            }}
          />
        </div>
      )}

      {tab === "bank" && (
        <div className="card">
          <div className="card-header">
            <h2 className="card-title">Bank Accounts &amp; Transactions</h2>
            <div className="header-actions">
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => {
                  setBankTxnForm((f) => ({
                    ...f,
                    bank_account_id: bankAccounts[0]?.id || "",
                    counter_account_id: accounts[0]?.id || "",
                  }));
                  setBankTxnModal(true);
                }}
                disabled={bankAccounts.length === 0}
              >
                Record Transaction
              </button>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => navigate("/reports?tab=cash_bank&view=reconciliation")}
              >
                Open Cash, UPI &amp; Reconciliation
              </button>
              <button type="button" className="btn btn-primary btn-sm" onClick={() => setBankModal(true)}>
                <Plus size={14} /> Add Bank Account
              </button>
            </div>
          </div>
          <DataTable
            columns={[
              { key: "name", label: "Account Name", render: (b) => <strong>{b.account_name}</strong> },
              { key: "bank", label: "Bank", render: (b) => b.bank_name },
              { key: "acct", label: "Account No.", cellClassName: "num", render: (b) => b.masked_account_number || "—" },
              { key: "ifsc", label: "IFSC", cellClassName: "num", render: (b) => b.ifsc_code || "—" },
              {
                key: "bal",
                label: "Current Balance (₹)",
                headerClassName: "text-right",
                cellClassName: "text-right num",
                render: (b) => <strong>{formatPrice(b.current_balance)}</strong>,
              },
            ]}
            rows={bankAccounts}
            rowKey={(b) => b.id}
            emptyMessage="No bank accounts added yet."
          />
          {bankTxns.length > 0 && (
            <div style={{ padding: 16, borderTop: "1px solid var(--border-subtle)" }}>
              <h4 style={{ margin: "0 0 10px", fontSize: "0.9rem" }}>Recent Bank Transactions</h4>
              <DataTable
                columns={[
                  { key: "date", label: "Date", render: (t) => t.transaction_date },
                  { key: "acct", label: "Bank Account", render: (t) => t.bank_account_name },
                  { key: "type", label: "Type", render: (t) => t.transaction_type },
                  { key: "desc", label: "Description", render: (t) => t.description },
                  {
                    key: "amt",
                    label: "Amount (₹)",
                    headerClassName: "text-right",
                    cellClassName: "text-right num",
                    render: (t) => formatPrice(t.amount),
                  },
                ]}
                rows={bankTxns}
                rowKey={(t) => t.id}
              />
            </div>
          )}
        </div>
      )}

      {tab === "petty" && (
        <div className="card">
          <div className="card-header">
            <h2 className="card-title">Petty Cash Funds</h2>
            <div className="header-actions">
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => {
                  setPcTxnForm((f) => ({
                    ...f,
                    fund_id: funds[0]?.id || "",
                    counter_account_id: accounts[0]?.id || "",
                  }));
                  setPcTxnModal(true);
                }}
                disabled={funds.length === 0}
              >
                Record Entry
              </button>
              <button type="button" className="btn btn-primary btn-sm" onClick={() => setPcModal(true)}>
                <Plus size={14} /> Add Fund
              </button>
            </div>
          </div>
          <DataTable
            columns={[
              { key: "name", label: "Fund Name", render: (f) => <strong>{f.name}</strong> },
              {
                key: "limit",
                label: "Float Limit (₹)",
                headerClassName: "text-right",
                cellClassName: "text-right num",
                render: (f) => formatPrice(f.float_limit),
              },
              {
                key: "bal",
                label: "Available Balance (₹)",
                headerClassName: "text-right",
                cellClassName: "text-right num",
                render: (f) => <strong>{formatPrice(f.current_balance)}</strong>,
              },
            ]}
            rows={funds}
            rowKey={(f) => f.id}
            emptyMessage="No petty cash funds created yet."
          />
          {pcTxns.length > 0 && (
            <div style={{ padding: 16, borderTop: "1px solid var(--border-subtle)" }}>
              <h4 style={{ margin: "0 0 10px", fontSize: "0.9rem" }}>Recent Petty Cash Entries</h4>
              <DataTable
                columns={[
                  { key: "date", label: "Date", render: (t) => t.transaction_date },
                  { key: "fund", label: "Fund", render: (t) => t.fund_name },
                  { key: "type", label: "Type", render: (t) => t.transaction_type },
                  { key: "desc", label: "Description", render: (t) => t.description },
                  {
                    key: "amt",
                    label: "Amount (₹)",
                    headerClassName: "text-right",
                    cellClassName: "text-right num",
                    render: (t) => formatPrice(t.amount),
                  },
                ]}
                rows={pcTxns}
                rowKey={(t) => t.id}
              />
            </div>
          )}
        </div>
      )}

      {viewingJournal && (
        <div className="modal-backdrop" role="dialog" aria-modal="true">
          <div className="modal-panel" style={{ maxWidth: 680 }}>
            <div className="modal-header">
              <h3>{viewingJournal.entry_number} — {viewingJournal.status}</h3>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => setViewingJournal(null)}
              >
                <X size={16} />
              </button>
            </div>
            <div className="modal-body">
              <p style={{ margin: 0, fontSize: "0.88rem" }}>
                <strong>Date:</strong> {viewingJournal.entry_date} | <strong>Source:</strong> {viewingJournal.source_type}
              </p>
              <p style={{ margin: 0, fontSize: "0.88rem", color: "var(--text-secondary)" }}>
                {viewingJournal.description}
              </p>
              <table className="erp-table">
                <thead>
                  <tr>
                    <th>Code</th>
                    <th>Account</th>
                    <th className="text-right">Debit (₹)</th>
                    <th className="text-right">Credit (₹)</th>
                  </tr>
                </thead>
                <tbody>
                  {viewingJournal.lines.map((l) => (
                    <tr key={l.id}>
                      <td className="num">{l.account_code}</td>
                      <td>{l.account_name}</td>
                      <td className="text-right num">{formatPrice(l.debit_amount)}</td>
                      <td className="text-right num">{formatPrice(l.credit_amount)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="modal-footer">
              <button type="button" className="btn btn-secondary" onClick={() => setViewingJournal(null)}>
                Close
              </button>
            </div>
          </div>
        </div>
      )}

      <ConfirmDialog
        isOpen={Boolean(reverseTarget)}
        title={`Reverse Journal ${reverseTarget?.entry_number}?`}
        message="Posted journals are immutable. Reversing creates an offsetting reversal journal entry."
        confirmLabel="Post Reversal"
        confirmVariant="danger"
        requireReason
        reasonLabel="Reversal Reason"
        busy={reversing}
        onCancel={() => setReverseTarget(null)}
        onConfirm={handleReverseJournal}
      />

      {accModal && (
        <div className="modal-backdrop" role="dialog" aria-modal="true">
          <div className="modal-panel" style={{ maxWidth: 480 }}>
            <div className="modal-header">
              <h3>New Ledger Account</h3>
              <button type="button" className="btn btn-secondary btn-sm" onClick={() => setAccModal(false)}>
                <X size={16} />
              </button>
            </div>
            <form onSubmit={handleCreateAccount}>
              <div className="modal-body">
                <div className="form-grid-2">
                  <div className="field">
                    <label>Account Code *</label>
                    <input className="input num" value={accForm.code} onChange={(e) => setAccForm((f) => ({ ...f, code: e.target.value }))} required />
                  </div>
                  <div className="field">
                    <label>Account Type *</label>
                    <select className="select" value={accForm.account_type} onChange={(e) => setAccForm((f) => ({ ...f, account_type: e.target.value }))}>
                      <option value="ASSET">Asset</option>
                      <option value="LIABILITY">Liability</option>
                      <option value="EQUITY">Equity</option>
                      <option value="REVENUE">Revenue</option>
                      <option value="EXPENSE">Expense</option>
                    </select>
                  </div>
                </div>
                <div className="field">
                  <label>Account Name *</label>
                  <input className="input" value={accForm.name} onChange={(e) => setAccForm((f) => ({ ...f, name: e.target.value }))} required />
                </div>
                <div className="field">
                  <label>Description</label>
                  <input className="input" value={accForm.description} onChange={(e) => setAccForm((f) => ({ ...f, description: e.target.value }))} />
                </div>
              </div>
              <div className="modal-footer">
                <button type="button" className="btn btn-secondary" onClick={() => setAccModal(false)}>Cancel</button>
                <button type="submit" className="btn btn-primary">Create Account</button>
              </div>
            </form>
          </div>
        </div>
      )}

      {jeModal && (
        <div className="modal-backdrop" role="dialog" aria-modal="true">
          <div className="modal-panel" style={{ maxWidth: 540 }}>
            <div className="modal-header">
              <h3>Post Manual Journal Entry</h3>
              <button type="button" className="btn btn-secondary btn-sm" onClick={() => setJeModal(false)}>
                <X size={16} />
              </button>
            </div>
            <form onSubmit={handleCreateJournal}>
              <div className="modal-body">
                <div className="form-grid-2">
                  <div className="field">
                    <label>Date *</label>
                    <input type="date" className="input" value={jeForm.entry_date} onChange={(e) => setJeForm((f) => ({ ...f, entry_date: e.target.value }))} required />
                  </div>
                  <div className="field">
                    <label>Amount (₹) *</label>
                    <input type="number" step="0.01" min="0.01" className="input num" value={jeForm.amount} onChange={(e) => setJeForm((f) => ({ ...f, amount: e.target.value }))} required />
                  </div>
                </div>
                <div className="form-grid-2">
                  <div className="field">
                    <label>Debit Account *</label>
                    <select className="select" value={jeForm.debit_account_id} onChange={(e) => setJeForm((f) => ({ ...f, debit_account_id: e.target.value }))}>
                      {accounts.map((a) => (
                        <option key={a.id} value={a.id}>{a.code} — {a.name}</option>
                      ))}
                    </select>
                  </div>
                  <div className="field">
                    <label>Credit Account *</label>
                    <select className="select" value={jeForm.credit_account_id} onChange={(e) => setJeForm((f) => ({ ...f, credit_account_id: e.target.value }))}>
                      {accounts.map((a) => (
                        <option key={a.id} value={a.id}>{a.code} — {a.name}</option>
                      ))}
                    </select>
                  </div>
                </div>
                <div className="field">
                  <label>Description *</label>
                  <input className="input" value={jeForm.description} onChange={(e) => setJeForm((f) => ({ ...f, description: e.target.value }))} required />
                </div>
              </div>
              <div className="modal-footer">
                <button type="button" className="btn btn-secondary" onClick={() => setJeModal(false)}>Cancel</button>
                <button type="submit" className="btn btn-primary">Post Journal</button>
              </div>
            </form>
          </div>
        </div>
      )}

      {bankModal && (
        <div className="modal-backdrop" role="dialog" aria-modal="true">
          <div className="modal-panel" style={{ maxWidth: 480 }}>
            <div className="modal-header">
              <h3>Add Bank Account</h3>
              <button type="button" className="btn btn-secondary btn-sm" onClick={() => setBankModal(false)}><X size={16} /></button>
            </div>
            <form onSubmit={handleCreateBank}>
              <div className="modal-body">
                <div className="field">
                  <label>Account Label *</label>
                  <input className="input" value={bankForm.account_name} onChange={(e) => setBankForm((f) => ({ ...f, account_name: e.target.value }))} placeholder="e.g. SBI Current Account" required />
                </div>
                <div className="form-grid-2">
                  <div className="field">
                    <label>Bank Name *</label>
                    <input className="input" value={bankForm.bank_name} onChange={(e) => setBankForm((f) => ({ ...f, bank_name: e.target.value }))} placeholder="State Bank of India" required />
                  </div>
                  <div className="field">
                    <label>Account Type</label>
                    <select className="select" value={bankForm.account_type} onChange={(e) => setBankForm((f) => ({ ...f, account_type: e.target.value }))}>
                      <option value="CURRENT">Current</option>
                      <option value="SAVINGS">Savings</option>
                      <option value="CC_OD">CC / Overdraft</option>
                      <option value="UPI_MERCHANT">UPI Merchant</option>
                    </select>
                  </div>
                </div>
                <div className="form-grid-3">
                  <div className="field">
                    <label>Last 4 / Masked No.</label>
                    <input className="input num" value={bankForm.masked_account_number} onChange={(e) => setBankForm((f) => ({ ...f, masked_account_number: e.target.value }))} placeholder="XXXX4321" />
                  </div>
                  <div className="field">
                    <label>IFSC</label>
                    <input className="input num" value={bankForm.ifsc_code} onChange={(e) => setBankForm((f) => ({ ...f, ifsc_code: e.target.value }))} placeholder="SBIN0001234" />
                  </div>
                  <div className="field">
                    <label>Opening Balance (₹)</label>
                    <input type="number" step="0.01" min="0" className="input num" value={bankForm.opening_balance} onChange={(e) => setBankForm((f) => ({ ...f, opening_balance: e.target.value }))} />
                  </div>
                </div>
                <div className="field">
                  <label>UPI Handle / VPA (optional)</label>
                  <input className="input" value={bankForm.upi_handle} onChange={(e) => setBankForm((f) => ({ ...f, upi_handle: e.target.value }))} placeholder="e.g. adinathagro@sbi" />
                </div>
              </div>
              <div className="modal-footer">
                <button type="button" className="btn btn-secondary" onClick={() => setBankModal(false)}>Cancel</button>
                <button type="submit" className="btn btn-primary">Create Bank Account</button>
              </div>
            </form>
          </div>
        </div>
      )}

      {bankTxnModal && (
        <div className="modal-backdrop" role="dialog" aria-modal="true">
          <div className="modal-panel" style={{ maxWidth: 480 }}>
            <div className="modal-header">
              <h3>Record Bank Transaction</h3>
              <button type="button" className="btn btn-secondary btn-sm" onClick={() => setBankTxnModal(false)}><X size={16} /></button>
            </div>
            <form onSubmit={handleCreateBankTxn}>
              <div className="modal-body">
                <div className="form-grid-2">
                  <div className="field">
                    <label>Bank Account *</label>
                    <select className="select" value={bankTxnForm.bank_account_id} onChange={(e) => setBankTxnForm((f) => ({ ...f, bank_account_id: e.target.value }))}>
                      {bankAccounts.map((b) => <option key={b.id} value={b.id}>{b.account_name}</option>)}
                    </select>
                  </div>
                  <div className="field">
                    <label>Type *</label>
                    <select className="select" value={bankTxnForm.transaction_type} onChange={(e) => setBankTxnForm((f) => ({ ...f, transaction_type: e.target.value }))}>
                      <option value="DEPOSIT">Deposit</option>
                      <option value="WITHDRAWAL">Withdrawal</option>
                      <option value="FEE">Bank Fee</option>
                    </select>
                  </div>
                </div>
                <div className="form-grid-2">
                  <div className="field">
                    <label>Date *</label>
                    <input type="date" className="input" value={bankTxnForm.transaction_date} onChange={(e) => setBankTxnForm((f) => ({ ...f, transaction_date: e.target.value }))} required />
                  </div>
                  <div className="field">
                    <label>Amount (₹) *</label>
                    <input type="number" step="0.01" min="0.01" className="input num" value={bankTxnForm.amount} onChange={(e) => setBankTxnForm((f) => ({ ...f, amount: e.target.value }))} required />
                  </div>
                </div>
                <div className="field">
                  <label>Counter GL Account *</label>
                  <select className="select" value={bankTxnForm.counter_account_id} onChange={(e) => setBankTxnForm((f) => ({ ...f, counter_account_id: e.target.value }))}>
                    {accounts.map((a) => <option key={a.id} value={a.id}>{a.code} — {a.name}</option>)}
                  </select>
                </div>
                <div className="field">
                  <label>Description *</label>
                  <input className="input" value={bankTxnForm.description} onChange={(e) => setBankTxnForm((f) => ({ ...f, description: e.target.value }))} required />
                </div>
              </div>
              <div className="modal-footer">
                <button type="button" className="btn btn-secondary" onClick={() => setBankTxnModal(false)}>Cancel</button>
                <button type="submit" className="btn btn-primary">Record &amp; Post</button>
              </div>
            </form>
          </div>
        </div>
      )}

      {pcModal && (
        <div className="modal-backdrop" role="dialog" aria-modal="true">
          <div className="modal-panel" style={{ maxWidth: 420 }}>
            <div className="modal-header">
              <h3>Add Petty Cash Fund</h3>
              <button type="button" className="btn btn-secondary btn-sm" onClick={() => setPcModal(false)}><X size={16} /></button>
            </div>
            <form onSubmit={handleCreateFund}>
              <div className="modal-body">
                <div className="field">
                  <label>Fund Name *</label>
                  <input className="input" value={pcForm.name} onChange={(e) => setPcForm((f) => ({ ...f, name: e.target.value }))} placeholder="Counter Petty Cash" required />
                </div>
                <div className="field">
                  <label>Float Limit (₹)</label>
                  <input type="number" step="0.01" min="0" className="input num" value={pcForm.float_limit} onChange={(e) => setPcForm((f) => ({ ...f, float_limit: e.target.value }))} />
                </div>
              </div>
              <div className="modal-footer">
                <button type="button" className="btn btn-secondary" onClick={() => setPcModal(false)}>Cancel</button>
                <button type="submit" className="btn btn-primary">Create Fund</button>
              </div>
            </form>
          </div>
        </div>
      )}

      {pcTxnModal && (
        <div className="modal-backdrop" role="dialog" aria-modal="true">
          <div className="modal-panel" style={{ maxWidth: 480 }}>
            <div className="modal-header">
              <h3>Record Petty Cash Entry</h3>
              <button type="button" className="btn btn-secondary btn-sm" onClick={() => setPcTxnModal(false)}><X size={16} /></button>
            </div>
            <form onSubmit={handleCreatePcTxn}>
              <div className="modal-body">
                <div className="form-grid-2">
                  <div className="field">
                    <label>Fund *</label>
                    <select className="select" value={pcTxnForm.fund_id} onChange={(e) => setPcTxnForm((f) => ({ ...f, fund_id: e.target.value }))}>
                      {funds.map((pf) => <option key={pf.id} value={pf.id}>{pf.name}</option>)}
                    </select>
                  </div>
                  <div className="field">
                    <label>Type *</label>
                    <select className="select" value={pcTxnForm.transaction_type} onChange={(e) => setPcTxnForm((f) => ({ ...f, transaction_type: e.target.value }))}>
                      <option value="REPLENISHMENT">Replenishment</option>
                      <option value="DISBURSEMENT">Disbursement</option>
                    </select>
                  </div>
                </div>
                <div className="form-grid-2">
                  <div className="field">
                    <label>Date *</label>
                    <input type="date" className="input" value={pcTxnForm.transaction_date} onChange={(e) => setPcTxnForm((f) => ({ ...f, transaction_date: e.target.value }))} required />
                  </div>
                  <div className="field">
                    <label>Amount (₹) *</label>
                    <input type="number" step="0.01" min="0.01" className="input num" value={pcTxnForm.amount} onChange={(e) => setPcTxnForm((f) => ({ ...f, amount: e.target.value }))} required />
                  </div>
                </div>
                <div className="field">
                  <label>Counter GL Account *</label>
                  <select className="select" value={pcTxnForm.counter_account_id} onChange={(e) => setPcTxnForm((f) => ({ ...f, counter_account_id: e.target.value }))}>
                    {accounts.map((a) => <option key={a.id} value={a.id}>{a.code} — {a.name}</option>)}
                  </select>
                </div>
                <div className="field">
                  <label>Description *</label>
                  <input className="input" value={pcTxnForm.description} onChange={(e) => setPcTxnForm((f) => ({ ...f, description: e.target.value }))} required />
                </div>
              </div>
              <div className="modal-footer">
                <button type="button" className="btn btn-secondary" onClick={() => setPcTxnModal(false)}>Cancel</button>
                <button type="submit" className="btn btn-primary">Record &amp; Post</button>
              </div>
            </form>
          </div>
        </div>
      )}
    </>
  );
}
