import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  Banknote,
  CheckCircle2,
  Edit2,
  Eye,
  FolderCog,
  Plus,
  RotateCcw,
  Search,
  Trash2,
} from "lucide-react";
import { apiRequest } from "../api/client";
import ConfirmDialog from "../components/ConfirmDialog";
import DataTable from "../components/DataTable";
import ExpenseCategoryModal from "../components/expense/ExpenseCategoryModal";
import ExpenseFormModal from "../components/expense/ExpenseFormModal";
import ExpensePaymentModal from "../components/expense/ExpensePaymentModal";
import ExpensePrintModal from "../components/expense/ExpensePrintModal";
import { useAuth } from "../context/AuthContext";
import { formatCurrency, formatPrice } from "../utils/formatters";

const EXP_PAYMENT_BADGES = {
  UNPAID: "badge-danger",
  PARTIAL: "badge-warn",
  PAID: "badge-success",
  REVERSED: "badge-neutral",
};

const EXP_STATUS_BADGES = {
  DRAFT: "badge-neutral",
  POSTED: "badge-info",
  REVERSED: "badge-danger",
};

export default function ExpensesPage() {
  const { user } = useAuth();
  const hasPerm = useCallback(
    (perm) => {
      if (!user) return false;
      const roles = user.roles || [];
      if (roles.includes("owner") || roles.includes("admin")) return true;
      return (user.permissions || []).includes(perm);
    },
    [user]
  );

  const canManageCategories = hasPerm("expenses:category_manage");
  const canCreateExpense = hasPerm("expenses:create");
  const canPostExpense = hasPerm("expenses:post");
  const canApproveExpense = hasPerm("expenses:approve");
  const canPayExpense = hasPerm("expenses:pay");
  const canReverseExpense = hasPerm("expenses:reverse");

  const [tab, setTab] = useState("register");
  const [error, setError] = useState("");
  const [successMsg, setSuccessMsg] = useState("");

  // Shared master data
  const [categories, setCategories] = useState([]);
  const [expenseAccounts, setExpenseAccounts] = useState([]);
  const [bankAccounts, setBankAccounts] = useState([]);
  const [shopSettings, setShopSettings] = useState(null);

  // Filters & Expense Register
  const [fromDate, setFromDate] = useState("");
  const [toDate, setToDate] = useState("");
  const [categoryFilter, setCategoryFilter] = useState("");
  const [modeFilter, setModeFilter] = useState("");
  const [paymentStatusFilter, setPaymentStatusFilter] = useState("");
  const [paidToFilter, setPaidToFilter] = useState("");
  const [searchQuery, setSearchQuery] = useState("");
  const [page, setPage] = useState(1);

  const [expenses, setExpenses] = useState([]);
  const [total, setTotal] = useState(0);
  const [summaryTotals, setSummaryTotals] = useState({
    totalAmount: "0.00",
    paidAmount: "0.00",
    outstandingAmount: "0.00",
  });
  const [loading, setLoading] = useState(true);

  // Modals & action dialogs
  const [formOpen, setFormOpen] = useState(false);
  const [editingExpense, setEditingExpense] = useState(null);
  const [paymentExpense, setPaymentExpense] = useState(null);
  const [printExpenseId, setPrintExpenseId] = useState(null);
  const [catModalOpen, setCatModalOpen] = useState(false);
  const [editingCategory, setEditingCategory] = useState(null);
  const [postConfirmTarget, setPostConfirmTarget] = useState(null);
  const [deleteConfirmTarget, setDeleteConfirmTarget] = useState(null);
  const [reverseTarget, setReverseTarget] = useState(null);
  const [reverseAndReplace, setReverseAndReplace] = useState(false);
  const [actionBusy, setActionBusy] = useState(false);

  const loadMasterData = useCallback(async () => {
    try {
      const [cats, accs, banks, shop] = await Promise.all([
        apiRequest("/api/expenses/categories"),
        apiRequest("/api/accounting/accounts", { params: { is_active: true } }).catch(() => []),
        apiRequest("/api/accounting/bank-accounts").catch(() => []),
        apiRequest("/api/billing/shop-settings").catch(() => null),
      ]);
      setCategories(cats || []);
      setExpenseAccounts((accs || []).filter((a) => a.account_type === "EXPENSE"));
      setBankAccounts(banks || []);
      setShopSettings(shop);
    } catch (err) {
      setError(err.message || "Unable to load expense master configuration.");
    }
  }, []);

  const loadExpenses = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const data = await apiRequest("/api/expenses", {
        params: {
          q: searchQuery.trim() || undefined,
          category_id: categoryFilter || undefined,
          paid_to: paidToFilter.trim() || undefined,
          payment_mode: modeFilter || undefined,
          payment_status: paymentStatusFilter || undefined,
          from_date: fromDate || undefined,
          to_date: toDate || undefined,
          page,
          page_size: 15,
        },
      });
      setExpenses(data?.items || []);
      setTotal(data?.total || 0);
      setSummaryTotals({
        totalAmount: data?.summary_total_amount ?? "0.00",
        paidAmount: data?.summary_paid_amount ?? "0.00",
        outstandingAmount: data?.summary_outstanding_amount ?? "0.00",
      });
    } catch (err) {
      setError(err.message || "Failed to load expenses register.");
    } finally {
      setLoading(false);
    }
  }, [
    categoryFilter,
    fromDate,
    modeFilter,
    page,
    paidToFilter,
    paymentStatusFilter,
    searchQuery,
    toDate,
  ]);

  useEffect(() => {
    loadMasterData();
  }, [loadMasterData]);

  useEffect(() => {
    loadExpenses();
  }, [loadExpenses]);

  const activeCategoryCount = useMemo(
    () => categories.filter((c) => c.is_active).length,
    [categories]
  );

  async function handleOpenEditDraft(exp) {
    setError("");
    try {
      const detail = await apiRequest(`/api/expenses/${exp.id}`);
      setEditingExpense(detail);
      setFormOpen(true);
    } catch (err) {
      setError(err.message || "Unable to load draft expense.");
    }
  }

  async function handleApprove(exp) {
    setError("");
    setSuccessMsg("");
    try {
      const updated = await apiRequest(`/api/expenses/${exp.id}/approve`, { method: "POST" });
      setSuccessMsg(`Approved expense ${updated.expense_number}.`);
      await loadExpenses();
    } catch (err) {
      setError(err.message || "Unable to approve expense.");
    }
  }

  async function handleConfirmPostDraft() {
    if (!postConfirmTarget) return;
    setActionBusy(true);
    setError("");
    try {
      const idemKey =
        typeof crypto !== "undefined" && crypto.randomUUID
          ? `epost-${crypto.randomUUID()}`
          : `epost-${Date.now()}`;
      const posted = await apiRequest(`/api/expenses/${postConfirmTarget.id}/post`, {
        method: "POST",
        headers: { "Idempotency-Key": idemKey },
        body: { idempotency_key: idemKey },
      });
      setPostConfirmTarget(null);
      setSuccessMsg(`Posted expense ${posted.expense_number} to General Ledger.`);
      await loadExpenses();
    } catch (err) {
      setError(err.message || "Unable to post expense.");
      setPostConfirmTarget(null);
    } finally {
      setActionBusy(false);
    }
  }

  async function handleConfirmDeleteDraft() {
    if (!deleteConfirmTarget) return;
    setActionBusy(true);
    setError("");
    setSuccessMsg("");
    try {
      await apiRequest(`/api/expenses/${deleteConfirmTarget.id}`, { method: "DELETE" });
      const deletedNo = deleteConfirmTarget.expense_number;
      setDeleteConfirmTarget(null);
      setSuccessMsg(`Deleted draft expense ${deletedNo}.`);
      await loadExpenses();
    } catch (err) {
      setError(err.message || "Unable to delete draft expense.");
      setDeleteConfirmTarget(null);
    } finally {
      setActionBusy(false);
    }
  }

  async function handleReverseExpense(reason) {
    if (!reverseTarget) return;
    setActionBusy(true);
    setError("");
    try {
      const rev = await apiRequest(`/api/expenses/${reverseTarget.id}/reverse`, {
        method: "POST",
        body: { reason, create_replacement_draft: reverseAndReplace },
      });
      setReverseTarget(null);
      setSuccessMsg(
        rev.reversed_by_expense_id
          ? `Reversed ${rev.expense_number} and created replacement draft.`
          : `Reversed expense ${rev.expense_number}.`
      );
      await loadExpenses();
      if (rev.reversed_by_expense_id) {
        const repl = await apiRequest(`/api/expenses/${rev.reversed_by_expense_id}`);
        setEditingExpense(repl);
        setFormOpen(true);
      }
    } catch (err) {
      setError(err.message || "Unable to reverse expense.");
      setReverseTarget(null);
    } finally {
      setActionBusy(false);
      setReverseAndReplace(false);
    }
  }

  async function handleToggleCategoryStatus(cat) {
    setError("");
    setSuccessMsg("");
    try {
      const upd = await apiRequest(`/api/expenses/categories/${cat.id}`, {
        method: "PATCH",
        body: { is_active: !cat.is_active },
      });
      setSuccessMsg(
        `${upd.name} is now ${upd.is_active ? "Active" : "Inactive"}.`
      );
      await loadMasterData();
    } catch (err) {
      setError(err.message || "Unable to update category status.");
    }
  }

  async function handleDeleteCategory(cat) {
    setError("");
    setSuccessMsg("");
    try {
      await apiRequest(`/api/expenses/categories/${cat.id}`, { method: "DELETE" });
      setSuccessMsg(`Deleted category ${cat.name}.`);
      await loadMasterData();
    } catch (err) {
      setError(err.message || "Unable to delete category.");
    }
  }

  return (
    <>
      <div className="page-header-row">
        <div>
          <h1 className="page-title">Expense Management</h1>
          <div className="page-breadcrumb">Adinath Agro Service / Expenses</div>
          <p className="page-subtitle">
            Track operating costs, GST input tax credit eligibility, payments and expense categories
          </p>
        </div>

        <div className="header-actions">
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => setTab("categories")}
          >
            <FolderCog size={15} /> Expense Categories ({activeCategoryCount})
          </button>
          {canCreateExpense && (
            <button
              type="button"
              className="btn btn-primary"
              onClick={() => {
                setEditingExpense(null);
                setFormOpen(true);
              }}
            >
              <Plus size={15} /> Add Expense
            </button>
          )}
        </div>
      </div>

      <div className="tab-strip">
        <button
          type="button"
          className={`tab-btn${tab === "register" ? " active" : ""}`}
          onClick={() => setTab("register")}
        >
          Expense Register ({total})
        </button>
        <button
          type="button"
          className={`tab-btn${tab === "categories" ? " active" : ""}`}
          onClick={() => setTab("categories")}
        >
          Expense Categories ({categories.length})
        </button>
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

      {tab === "register" && (
        <>
          <section className="kpi-grid" style={{ gridTemplateColumns: "repeat(4, minmax(0, 1fr))" }}>
            <div className="kpi-card">
              <div className="kpi-label">Total Expenses</div>
              <div className="kpi-value num">{formatCurrency(summaryTotals.totalAmount)}</div>
              <div className="kpi-sub">Active &amp; posted vouchers matching filter</div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">Paid Amount</div>
              <div className="kpi-value num">{formatCurrency(summaryTotals.paidAmount)}</div>
              <div className="kpi-sub">Settled across Cash, UPI &amp; Bank</div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">Remaining Balance</div>
              <div className="kpi-value num" style={{ color: "var(--brand-primary)" }}>
                {formatCurrency(summaryTotals.outstandingAmount)}
              </div>
              <div className="kpi-sub">Outstanding Expenses Payable (2120)</div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">Expense Entries</div>
              <div className="kpi-value num">{total}</div>
              <div className="kpi-sub">Total matching vouchers</div>
            </div>
          </section>

          <div className="card">
            <div className="card-header">
              <h2 className="card-title">Expense Register</h2>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => {
                  setFromDate("");
                  setToDate("");
                  setCategoryFilter("");
                  setModeFilter("");
                  setPaymentStatusFilter("");
                  setPaidToFilter("");
                  setSearchQuery("");
                  setPage(1);
                }}
              >
                Reset
              </button>
            </div>

            <div
              className="toolbar"
              style={{ padding: "12px 18px", borderBottom: "1px solid var(--border-subtle)" }}
            >
              <div className="toolbar-group" style={{ flexWrap: "wrap", width: "100%" }}>
                <input
                  type="date"
                  className="input"
                  style={{ maxWidth: 145 }}
                  value={fromDate}
                  onChange={(e) => {
                    setFromDate(e.target.value);
                    setPage(1);
                  }}
                  title="From Date"
                />
                <input
                  type="date"
                  className="input"
                  style={{ maxWidth: 145 }}
                  value={toDate}
                  onChange={(e) => {
                    setToDate(e.target.value);
                    setPage(1);
                  }}
                  title="To Date"
                />
                <select
                  className="select"
                  style={{ maxWidth: 185 }}
                  value={categoryFilter}
                  onChange={(e) => {
                    setCategoryFilter(e.target.value);
                    setPage(1);
                  }}
                >
                  <option value="">All Categories</option>
                  {categories.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name}
                    </option>
                  ))}
                </select>
                <select
                  className="select"
                  style={{ maxWidth: 145 }}
                  value={modeFilter}
                  onChange={(e) => {
                    setModeFilter(e.target.value);
                    setPage(1);
                  }}
                >
                  <option value="">All Modes</option>
                  <option value="CASH">Cash</option>
                  <option value="UPI">UPI</option>
                  <option value="BANK">Bank</option>
                  <option value="CHEQUE">Cheque</option>
                  <option value="OTHER">Other</option>
                </select>
                <select
                  className="select"
                  style={{ maxWidth: 155 }}
                  value={paymentStatusFilter}
                  onChange={(e) => {
                    setPaymentStatusFilter(e.target.value);
                    setPage(1);
                  }}
                >
                  <option value="">All (Paid / Pending)</option>
                  <option value="UNPAID">Unpaid</option>
                  <option value="PARTIAL">Partial</option>
                  <option value="PAID">Paid</option>
                  <option value="REVERSED">Reversed</option>
                </select>
                <input
                  className="input"
                  style={{ maxWidth: 150 }}
                  placeholder="Paid to..."
                  value={paidToFilter}
                  onChange={(e) => {
                    setPaidToFilter(e.target.value);
                    setPage(1);
                  }}
                />
                <div className="input-icon-wrap" style={{ minWidth: 210, flex: "1 1 210px" }}>
                  <Search size={14} className="input-icon-left" />
                  <input
                    className="input input-with-icon"
                    placeholder="Search expense no., description, ref..."
                    value={searchQuery}
                    onChange={(e) => {
                      setSearchQuery(e.target.value);
                      setPage(1);
                    }}
                  />
                </div>
              </div>
            </div>

            <DataTable
              columns={[
                {
                  key: "exp_no",
                  label: "Expense No.",
                  cellClassName: "num",
                  render: (e) => (
                    <div style={{ whiteSpace: "nowrap" }}>
                      <strong>{e.expense_number}</strong>
                      <div>
                        <span
                          className={`badge ${EXP_STATUS_BADGES[e.status] || "badge-neutral"}`}
                          style={{ fontSize: "0.68rem" }}
                        >
                          {e.status}
                        </span>
                      </div>
                    </div>
                  ),
                },
                {
                  key: "date",
                  label: "Date",
                  cellClassName: "num",
                  render: (e) => <span style={{ whiteSpace: "nowrap" }}>{e.expense_date}</span>,
                },
                {
                  key: "cat",
                  label: "Category",
                  render: (e) => (
                    <div>
                      <div>{e.category_name}</div>
                      <div style={{ fontSize: "0.72rem", color: "var(--text-muted)" }}>
                        GL {e.account_code}
                      </div>
                    </div>
                  ),
                },
                {
                  key: "paid_to",
                  label: "Paid To",
                  render: (e) => (
                    <div>
                      <div style={{ fontWeight: 500 }}>{e.paid_to}</div>
                      <div style={{ fontSize: "0.74rem", color: "var(--text-muted)" }}>
                        {e.description}
                        {e.reference_number ? ` · Ref: ${e.reference_number}` : ""}
                      </div>
                    </div>
                  ),
                },
                {
                  key: "amount",
                  label: "Amount (₹)",
                  headerClassName: "text-right",
                  cellClassName: "text-right num",
                  render: (e) => (
                    <div>
                      <strong>{formatPrice(e.total_amount)}</strong>
                      {Number(e.gst_amount || 0) > 0 && (
                        <div style={{ fontSize: "0.71rem", color: "var(--text-muted)" }}>
                          incl. GST {formatPrice(e.gst_amount)}
                        </div>
                      )}
                    </div>
                  ),
                },
                {
                  key: "paid",
                  label: "Paid (₹)",
                  headerClassName: "text-right",
                  cellClassName: "text-right num",
                  render: (e) => {
                    const activeModes = Array.from(
                      new Set(
                        (e.payments || [])
                          .filter((p) => p.status === "POSTED")
                          .map((p) => p.payment_mode)
                      )
                    );
                    return (
                      <div>
                        <div>{formatPrice(e.paid_amount)}</div>
                        {activeModes.length > 0 && (
                          <div style={{ fontSize: "0.71rem", color: "var(--text-muted)" }}>
                            {activeModes.join(", ")}
                          </div>
                        )}
                      </div>
                    );
                  },
                },
                {
                  key: "out",
                  label: "Outstanding (₹)",
                  headerClassName: "text-right",
                  cellClassName: "text-right num",
                  render: (e) => (
                    <span
                      style={{
                        color: Number(e.outstanding_amount) > 0 ? "#b91c1c" : "inherit",
                        fontWeight: Number(e.outstanding_amount) > 0 ? 600 : 400,
                      }}
                    >
                      {formatPrice(e.outstanding_amount)}
                    </span>
                  ),
                },
                {
                  key: "status",
                  label: "Status",
                  render: (e) => (
                    <div>
                      <span
                        className={`badge ${EXP_PAYMENT_BADGES[e.payment_status] || "badge-neutral"}`}
                      >
                        {e.payment_status}
                      </span>
                      {e.approval_status === "APPROVED" && (
                        <div style={{ fontSize: "0.71rem", color: "var(--text-muted)" }}>
                          Approved
                        </div>
                      )}
                    </div>
                  ),
                },
                {
                  key: "actions",
                  label: "Actions",
                  headerClassName: "text-right",
                  cellClassName: "text-right",
                  render: (e) => (
                    <div className="row-actions">
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        onClick={() => setPrintExpenseId(e.id)}
                        title="View Details & Print Expense Voucher"
                      >
                        <Eye size={13} /> Details
                      </button>
                      {e.status === "DRAFT" && canCreateExpense && (
                        <>
                          <button
                            type="button"
                            className="btn btn-secondary btn-sm"
                            onClick={() => handleOpenEditDraft(e)}
                            title="Edit Draft Expense"
                          >
                            <Edit2 size={13} />
                          </button>
                          <button
                            type="button"
                            className="btn btn-secondary btn-sm"
                            onClick={() => setDeleteConfirmTarget(e)}
                            title="Delete Draft Expense"
                          >
                            <Trash2 size={13} />
                          </button>
                        </>
                      )}
                      {e.status === "DRAFT" && canPostExpense && (
                        <button
                          type="button"
                          className="btn btn-primary btn-sm"
                          onClick={() => setPostConfirmTarget(e)}
                          title="Post Expense to GL"
                        >
                          Post
                        </button>
                      )}
                      {e.status === "POSTED" &&
                        e.approval_status !== "APPROVED" &&
                        canApproveExpense && (
                          <button
                            type="button"
                            className="btn btn-secondary btn-sm"
                            onClick={() => handleApprove(e)}
                            title="Approve Expense"
                          >
                            Approve
                          </button>
                        )}
                      {e.status === "POSTED" &&
                        Number(e.outstanding_amount) > 0 &&
                        canPayExpense && (
                          <button
                            type="button"
                            className="btn btn-primary btn-sm"
                            onClick={() => setPaymentExpense(e)}
                            title="Record Expense Payment"
                          >
                            <Banknote size={13} /> Pay
                          </button>
                        )}
                      {e.status === "POSTED" &&
                        canReverseExpense &&
                        Number(e.paid_amount) === 0 && (
                          <button
                            type="button"
                            className="btn btn-secondary btn-sm"
                            onClick={() => {
                              setReverseAndReplace(false);
                              setReverseTarget(e);
                            }}
                            title="Reverse Expense"
                          >
                            <RotateCcw size={13} />
                          </button>
                        )}
                    </div>
                  ),
                },
              ]}
              rows={expenses}
              rowKey={(e) => e.id}
              loading={loading}
              page={page}
              pageSize={15}
              total={total}
              onPageChange={setPage}
              emptyMessage="No expenses recorded matching the current filters."
            />
          </div>
        </>
      )}

      {tab === "categories" && (
        <div className="card">
          <div className="card-header">
            <h2 className="card-title">Configurable Expense Categories &amp; GL Mapping</h2>
            {canManageCategories && (
              <button
                type="button"
                className="btn btn-primary btn-sm"
                onClick={() => {
                  setEditingCategory(null);
                  setCatModalOpen(true);
                }}
              >
                <Plus size={14} /> New Expense Category
              </button>
            )}
          </div>

          <DataTable
            columns={[
              { key: "code", label: "Code", cellClassName: "num", render: (c) => c.code },
              { key: "name", label: "Category Name", render: (c) => <strong>{c.name}</strong> },
              {
                key: "acc",
                label: "Expense Ledger Account",
                render: (c) => (
                  <span className="num">
                    {c.account_code} — {c.account_name}
                  </span>
                ),
              },
              {
                key: "gst",
                label: "Default GST %",
                headerClassName: "text-right",
                cellClassName: "text-right num",
                render: (c) => `${formatPrice(c.default_gst_rate)}%`,
              },
              {
                key: "status",
                label: "Status",
                render: (c) => (
                  <span className={`badge ${c.is_active ? "badge-success" : "badge-neutral"}`}>
                    {c.is_active ? "Active" : "Inactive"}
                  </span>
                ),
              },
              {
                key: "actions",
                label: "Actions",
                headerClassName: "text-right",
                cellClassName: "text-right",
                render: (c) =>
                  canManageCategories ? (
                    <div className="row-actions">
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        onClick={() => {
                          setEditingCategory(c);
                          setCatModalOpen(true);
                        }}
                        title="Edit Category"
                      >
                        <Edit2 size={13} /> Edit
                      </button>
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        onClick={() => handleToggleCategoryStatus(c)}
                      >
                        {c.is_active ? "Deactivate" : "Activate"}
                      </button>
                      {!c.is_system && (
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          onClick={() => handleDeleteCategory(c)}
                          title="Delete unused category"
                        >
                          <Trash2 size={13} />
                        </button>
                      )}
                    </div>
                  ) : (
                    "—"
                  ),
              },
            ]}
            rows={categories}
            rowKey={(c) => c.id}
            loading={false}
          />
        </div>
      )}

      {formOpen && (
        <ExpenseFormModal
          expense={editingExpense}
          categories={categories}
          bankAccounts={bankAccounts}
          shopStateCode={shopSettings?.state_code || ""}
          canPost={canPostExpense}
          canPay={canPayExpense}
          onClose={() => {
            setFormOpen(false);
            setEditingExpense(null);
          }}
          onSaved={async (saved) => {
            setFormOpen(false);
            setEditingExpense(null);
            setSuccessMsg(
              saved.status === "POSTED"
                ? `Posted expense ${saved.expense_number} (${formatCurrency(saved.total_amount)}).`
                : `Saved draft expense ${saved.expense_number}.`
            );
            setTab("register");
            await loadExpenses();
          }}
        />
      )}

      {paymentExpense && (
        <ExpensePaymentModal
          expense={paymentExpense}
          bankAccounts={bankAccounts}
          onClose={() => setPaymentExpense(null)}
          onSaved={async (pay) => {
            setPaymentExpense(null);
            setSuccessMsg(
              `Recorded expense payment ${pay.payment_number} (${formatCurrency(pay.amount)}).`
            );
            await loadExpenses();
          }}
        />
      )}

      {printExpenseId && (
        <ExpensePrintModal
          expenseId={printExpenseId}
          canPay={canPayExpense}
          canReverse={canReverseExpense}
          onClose={() => setPrintExpenseId(null)}
          onRecordPayment={(exp) => {
            setPrintExpenseId(null);
            setPaymentExpense(exp);
          }}
          onChanged={loadExpenses}
        />
      )}

      {catModalOpen && (
        <ExpenseCategoryModal
          category={editingCategory}
          expenseAccounts={expenseAccounts}
          onClose={() => {
            setCatModalOpen(false);
            setEditingCategory(null);
          }}
          onSaved={async (saved) => {
            setCatModalOpen(false);
            setEditingCategory(null);
            setSuccessMsg(`Saved expense category ${saved.name}.`);
            await loadMasterData();
          }}
        />
      )}

      {deleteConfirmTarget && (
        <ConfirmDialog
          isOpen
          title={`Delete Draft ${deleteConfirmTarget.expense_number}`}
          message={`Discard unposted draft expense ${deleteConfirmTarget.expense_number} (${formatCurrency(
            deleteConfirmTarget.total_amount
          )})? Posted expenses can never be deleted.`}
          confirmLabel="Delete Draft"
          busy={actionBusy}
          onCancel={() => setDeleteConfirmTarget(null)}
          onConfirm={handleConfirmDeleteDraft}
        />
      )}

      {postConfirmTarget && (
        <ConfirmDialog
          isOpen
          title={`Post Expense ${postConfirmTarget.expense_number}`}
          message={`Posting records ${formatCurrency(
            postConfirmTarget.total_amount
          )} to General Ledger & Expenses Payable (2120). Posted expenses are immutable. Continue?`}
          confirmLabel="Post Expense"
          busy={actionBusy}
          onCancel={() => setPostConfirmTarget(null)}
          onConfirm={handleConfirmPostDraft}
        />
      )}

      {reverseTarget && (
        <ConfirmDialog
          isOpen
          title={`Reverse Expense ${reverseTarget.expense_number}`}
          message="Reversing creates a balanced GL reversal entry and marks this voucher REVERSED. Enter reason:"
          confirmLabel="Reverse Expense"
          requireReason
          busy={actionBusy}
          onCancel={() => setReverseTarget(null)}
          onConfirm={(r) => handleReverseExpense(r)}
        />
      )}
    </>
  );
}
