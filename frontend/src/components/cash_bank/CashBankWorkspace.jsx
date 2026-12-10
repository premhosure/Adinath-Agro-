import { useCallback } from "react";
import { useSearchParams } from "react-router-dom";
import { Banknote, Building2, FileText, Link2, Lock, Smartphone } from "lucide-react";
import { useAuth } from "../../context/AuthContext";
import DailyClosingPanel from "./DailyClosingPanel";
import CashBookPanel from "./CashBookPanel";
import UpiTransactionsPanel from "./UpiTransactionsPanel";
import BankAccountsBookPanel from "./BankAccountsBookPanel";
import BankReconciliationPanel from "./BankReconciliationPanel";
import PaymentSummaryPanel from "./PaymentSummaryPanel";

const SUB_VIEWS = [
  { key: "closing", label: "Daily Closing", Icon: Lock },
  { key: "cash_book", label: "Cash Book", Icon: Banknote },
  { key: "upi", label: "UPI Transactions", Icon: Smartphone },
  { key: "bank_book", label: "Bank Accounts & Book", Icon: Building2 },
  { key: "reconciliation", label: "Bank Reconciliation", Icon: Link2 },
  { key: "payment_summary", label: "Payment Summary", Icon: FileText },
];

const VALID_VIEWS = new Set(SUB_VIEWS.map((v) => v.key));

export default function CashBankWorkspace() {
  const { user } = useAuth();
  const [searchParams, setSearchParams] = useSearchParams();

  const hasPerm = useCallback(
    (perm) => {
      if (!user) return false;
      const roles = user.roles || [];
      if (roles.includes("owner") || roles.includes("admin")) return true;
      return (user.permissions || []).includes(perm);
    },
    [user]
  );

  const canView = hasPerm("cash_bank:view");
  const canManage = hasPerm("cash_bank:manage");
  const canReconcile = hasPerm("cash_bank:reconcile");
  const canClose = hasPerm("cash_bank:close");
  const canApproveClosing = hasPerm("cash_bank:approve_closing");
  const canExport = hasPerm("cash_bank:export");
  const canConfirmSettlement = hasPerm("billing:confirm_settlement");

  const rawView = searchParams.get("view");
  const activeView = VALID_VIEWS.has(rawView) ? rawView : "closing";

  const handleSelectView = useCallback(
    (nextView) => {
      setSearchParams({ tab: "cash_bank", view: nextView }, { replace: true });
    },
    [setSearchParams]
  );

  if (!canView) {
    return (
      <div className="card">
        <div className="empty-state">
          You do not have permission to view Cash, UPI &amp; Bank Reconciliation reports.
        </div>
      </div>
    );
  }

  return (
    <div>
      <div
        className="card"
        style={{
          marginBottom: 16,
          padding: "10px 14px",
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          flexWrap: "wrap",
          gap: 10,
        }}
      >
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          {SUB_VIEWS.map(({ key, label, Icon }) => {
            const active = activeView === key;
            return (
              <button
                key={key}
                type="button"
                className={`btn btn-sm ${active ? "btn-primary" : "btn-secondary"}`}
                onClick={() => handleSelectView(key)}
              >
                <Icon size={14} /> {label}
              </button>
            );
          })}
        </div>
        <span style={{ fontSize: "0.82rem", color: "var(--text-muted)" }}>
          Live GL-integrated Cash, UPI, Bank Book &amp; Statement Reconciliation
        </span>
      </div>

      {activeView === "closing" && (
        <DailyClosingPanel
          canClose={canClose}
          canApproveClosing={canApproveClosing}
          canExport={canExport}
        />
      )}

      {activeView === "cash_book" && <CashBookPanel canExport={canExport} />}

      {activeView === "upi" && (
        <UpiTransactionsPanel
          canConfirmSettlement={canConfirmSettlement}
          canExport={canExport}
        />
      )}

      {activeView === "bank_book" && (
        <BankAccountsBookPanel
          canManage={canManage}
          canExport={canExport}
          onOpenReconcile={() => handleSelectView("reconciliation")}
        />
      )}

      {activeView === "reconciliation" && (
        <BankReconciliationPanel canReconcile={canReconcile} canExport={canExport} />
      )}

      {activeView === "payment_summary" && <PaymentSummaryPanel canExport={canExport} />}
    </div>
  );
}
