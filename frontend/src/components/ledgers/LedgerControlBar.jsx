import { CheckCircle2, AlertTriangle } from "lucide-react";
import { formatPrice } from "../../utils/formatters";

export default function LedgerControlBar({ reconciliation = [], title = "GL Control Account Reconciliation" }) {
  if (!reconciliation.length) return null;

  return (
    <div className="card" style={{ marginBottom: 16 }}>
      <div className="card-header" style={{ paddingBottom: 10 }}>
        <h2 className="card-title">{title}</h2>
        <span style={{ fontSize: "0.78rem", color: "var(--text-muted)" }}>
          Live comparison against posted General Ledger journals
        </span>
      </div>
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(250px, 1fr))",
          gap: 12,
          padding: "0 16px 16px",
        }}
      >
        {reconciliation.map((rec) => (
          <div
            key={rec.account_code}
            style={{
              border: `1px solid ${rec.is_reconciled ? "#BCE3C7" : "#F5B7B1"}`,
              background: rec.is_reconciled ? "#F4FBF6" : "#FFF5F5",
              borderRadius: 8,
              padding: "10px 12px",
            }}
          >
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
              <strong style={{ fontSize: "0.84rem", color: "var(--text-main)" }}>
                {rec.account_code} — {rec.account_name}
              </strong>
              <span className={`badge ${rec.is_reconciled ? "badge-success" : "badge-danger"}`}>
                {rec.is_reconciled ? <CheckCircle2 size={11} /> : <AlertTriangle size={11} />}
                {rec.is_reconciled ? "Reconciled" : "Variance"}
              </span>
            </div>
            <div
              style={{
                display: "grid",
                gridTemplateColumns: "1fr 1fr 1fr",
                gap: 6,
                marginTop: 8,
                fontSize: "0.76rem",
              }}
            >
              <div>
                <div style={{ color: "var(--text-muted)" }}>GL Net</div>
                <strong className="num">₹{formatPrice(rec.gl_net_balance)}</strong>
              </div>
              <div>
                <div style={{ color: "var(--text-muted)" }}>Subledger</div>
                <strong className="num">₹{formatPrice(rec.subledger_balance)}</strong>
              </div>
              <div>
                <div style={{ color: "var(--text-muted)" }}>Variance</div>
                <strong className="num">₹{formatPrice(rec.variance)}</strong>
              </div>
            </div>
            {rec.note && (
              <div style={{ marginTop: 6, fontSize: "0.72rem", color: "var(--text-muted)" }}>
                {rec.note}
              </div>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}

