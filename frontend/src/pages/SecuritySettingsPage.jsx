import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  AlertCircle,
  CheckCircle2,
  Copy,
  KeyRound,
  LogOut,
  RefreshCw,
  Shield,
  ShieldAlert,
  ShieldCheck,
  User,
} from "lucide-react";
import { apiRequest } from "../api/client";
import ConfirmDialog from "../components/ConfirmDialog";
import DataTable from "../components/DataTable";
import { useAuth } from "../context/AuthContext";
import { describeUserAgent } from "../utils/authHelpers";

export default function SecuritySettingsPage() {
  const { refreshUser } = useAuth();

  const [profile, setProfile] = useState(null);
  const [sessions, setSessions] = useState([]);
  const [activity, setActivity] = useState([]);
  const [loading, setLoading] = useState(true);

  // TOTP Setup & Replacement flow
  const [setupPassword, setSetupPassword] = useState("");
  const [enrollment, setEnrollment] = useState(null); // { secret, otpauth_uri, qr_svg_data_uri, enrollment_token, is_replacement }
  const [initialTotpCode, setInitialTotpCode] = useState("");
  const [newRecoveryCodes, setNewRecoveryCodes] = useState(null);

  // Disable TOTP flow
  const [disableForm, setDisableForm] = useState({ current_password: "", code: "", use_recovery_code: false });

  // Regenerate recovery codes flow
  const [regenForm, setRegenForm] = useState({ current_password: "", totp_code: "" });

  const [confirmLogoutOthers, setConfirmLogoutOthers] = useState(false);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [successMsg, setSuccessMsg] = useState("");

  const loadSecurityData = useCallback(async () => {
    setLoading(true);
    try {
      const [profRes, sessRes, actRes] = await Promise.all([
        apiRequest("/api/account/profile"),
        apiRequest("/api/account/sessions"),
        apiRequest("/api/account/security-activity"),
      ]);
      setProfile(profRes);
      setSessions(sessRes || []);
      setActivity(actRes || []);
    } catch (err) {
      setError(err.message || "Unable to load security settings.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadSecurityData();
  }, [loadSecurityData]);

  async function handleStartTotpSetup(e) {
    e.preventDefault();
    setError("");
    setSuccessMsg("");
    setBusy("start_totp");
    try {
      const res = await apiRequest("/api/account/totp/setup", {
        method: "POST",
        body: { current_password: setupPassword },
      });
      setEnrollment(res);
      setInitialTotpCode("");
      setSetupPassword("");
      setNewRecoveryCodes(null);
    } catch (err) {
      setError(err.message || "Unable to start TOTP authenticator setup.");
    } finally {
      setBusy("");
    }
  }

  async function handleConfirmTotpEnable(e) {
    e.preventDefault();
    if (!enrollment) return;
    setError("");
    setSuccessMsg("");
    setBusy("confirm_totp");
    try {
      const res = await apiRequest("/api/account/totp/enable", {
        method: "POST",
        body: {
          enrollment_token: enrollment.enrollment_token,
          totp_code: initialTotpCode.trim(),
        },
      });
      setNewRecoveryCodes(res.recovery_codes || []);
      setEnrollment(null);
      setInitialTotpCode("");
      setSuccessMsg("Two-factor authentication is active. Save your single-use recovery codes below.");
      await Promise.all([loadSecurityData(), refreshUser()]);
    } catch (err) {
      setError(err.message || "Invalid 6-digit authenticator verification code.");
    } finally {
      setBusy("");
    }
  }

  async function handleDisableTotp(e) {
    e.preventDefault();
    setError("");
    setSuccessMsg("");
    setBusy("disable_totp");
    try {
      await apiRequest("/api/account/totp/disable", {
        method: "POST",
        body: {
          current_password: disableForm.current_password,
          code: disableForm.code.trim(),
          use_recovery_code: disableForm.use_recovery_code,
        },
      });
      setDisableForm({ current_password: "", code: "", use_recovery_code: false });
      setNewRecoveryCodes(null);
      setSuccessMsg("Two-factor authentication has been disabled.");
      await Promise.all([loadSecurityData(), refreshUser()]);
    } catch (err) {
      setError(err.message || "Unable to disable two-factor authentication.");
    } finally {
      setBusy("");
    }
  }

  async function handleRegenerateCodes(e) {
    e.preventDefault();
    setError("");
    setSuccessMsg("");
    setBusy("regen_codes");
    try {
      const res = await apiRequest("/api/account/totp/recovery-codes/regenerate", {
        method: "POST",
        body: {
          current_password: regenForm.current_password,
          totp_code: regenForm.totp_code.trim(),
        },
      });
      setNewRecoveryCodes(res.recovery_codes || []);
      setRegenForm({ current_password: "", totp_code: "" });
      setSuccessMsg("Fresh single-use recovery codes generated. Previous recovery codes are no longer valid.");
      await loadSecurityData();
    } catch (err) {
      setError(err.message || "Unable to regenerate recovery codes.");
    } finally {
      setBusy("");
    }
  }

  async function handleRevokeSession(sessionId) {
    setError("");
    setSuccessMsg("");
    try {
      await apiRequest(`/api/account/sessions/${sessionId}/revoke`, { method: "POST" });
      setSuccessMsg("Session revoked.");
      await loadSecurityData();
    } catch (err) {
      setError(err.message || "Unable to revoke session.");
    }
  }

  async function handleLogoutOthers() {
    setBusy("logout_others");
    setError("");
    setSuccessMsg("");
    try {
      const res = await apiRequest("/api/account/sessions/logout-others", { method: "POST" });
      setConfirmLogoutOthers(false);
      setSuccessMsg(`Signed out ${res?.revoked_sessions || 0} other active session(s).`);
      await loadSecurityData();
    } catch (err) {
      setError(err.message || "Unable to revoke other sessions.");
    } finally {
      setBusy("");
    }
  }

  function copyRecoveryCodes() {
    if (!newRecoveryCodes || !navigator.clipboard) return;
    navigator.clipboard.writeText(newRecoveryCodes.join("\n"));
    setSuccessMsg("Copied recovery codes to clipboard.");
  }

  return (
    <>
      <div className="page-header-row">
        <div>
          <h1 className="page-title">Security Settings</h1>
          <div className="page-breadcrumb">Adinath Agro Service / Account / Security &amp; 2FA</div>
          <p className="page-subtitle">
            Manage Authenticator-App TOTP 2FA, single-use recovery codes, active sessions, and security activity
          </p>
        </div>

        <Link to="/account" className="btn btn-secondary">
          <User size={15} /> Back to My Account
        </Link>
      </div>

      {error && (
        <div className="alert alert-error" style={{ marginBottom: 14 }}>
          <AlertCircle size={16} />
          <span>{error}</span>
        </div>
      )}
      {successMsg && (
        <div className="alert alert-success" style={{ marginBottom: 14 }}>
          <CheckCircle2 size={16} />
          <span>{successMsg}</span>
        </div>
      )}

      {profile?.totp_recommended && !profile?.totp_enabled && (
        <div
          className="alert"
          style={{
            marginBottom: 16,
            background: "var(--warn-bg)",
            color: "var(--warn-text)",
            border: "1px solid #fcd34d",
          }}
        >
          <ShieldAlert size={16} />
          <span>
            <strong>Recommended for Owner &amp; Administrator accounts:</strong> Enable TOTP two-factor authentication below to prevent unauthorized access even if a password is compromised.
          </span>
        </div>
      )}

      {/* TOTP TWO-FACTOR AUTHENTICATION */}
      <div className="card" style={{ marginBottom: 16 }}>
        <div className="card-header">
          <h2 className="card-title">
            <Shield size={16} style={{ verticalAlign: "middle", marginRight: 6 }} />
            Authenticator-App Two-Factor Authentication (TOTP)
          </h2>
          <span className={`badge ${profile?.totp_enabled ? "badge-success" : "badge-neutral"}`}>
            {profile?.totp_enabled ? "TOTP Enabled" : "TOTP Disabled"}
          </span>
        </div>

        <div className="card-body" style={{ display: "grid", gap: 16 }}>
          {newRecoveryCodes && (
            <div
              style={{
                background: "var(--warn-bg)",
                border: "1px solid #f59e0b",
                borderRadius: 8,
                padding: 14,
              }}
            >
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 8 }}>
                <strong style={{ color: "var(--warn-text)" }}>
                  Single-Use Recovery Codes (Save these now — shown only once!)
                </strong>
                <button type="button" className="btn btn-secondary btn-sm" onClick={copyRecoveryCodes}>
                  <Copy size={13} /> Copy Codes
                </button>
              </div>
              <div
                style={{
                  display: "grid",
                  gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))",
                  gap: 6,
                  fontFamily: "monospace",
                  fontSize: "0.88rem",
                }}
              >
                {newRecoveryCodes.map((c) => (
                  <div
                    key={c}
                    style={{
                      background: "#fff",
                      border: "1px solid #D5DDE5",
                      borderRadius: 4,
                      padding: "4px 8px",
                      textAlign: "center",
                    }}
                  >
                    {c}
                  </div>
                ))}
              </div>
            </div>
          )}

          {enrollment ? (
            <div
              style={{
                display: "grid",
                gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))",
                gap: 18,
                alignItems: "center",
                background: "var(--bg-subtle)",
                border: "1px solid var(--border-subtle)",
                borderRadius: 8,
                padding: 16,
              }}
            >
              <div style={{ textAlign: "center" }}>
                <img
                  src={enrollment.qr_svg_data_uri}
                  alt="TOTP Authenticator QR Code"
                  style={{ width: 190, height: 190, background: "#fff", padding: 8, border: "1px solid #D5DDE5", borderRadius: 6 }}
                />
                <div style={{ marginTop: 8, fontSize: "0.78rem", color: "var(--text-muted)" }}>
                  Scan with Google Authenticator, Authy, or Microsoft Authenticator
                </div>
              </div>

              <form onSubmit={handleConfirmTotpEnable} style={{ display: "grid", gap: 12 }}>
                <div>
                  <div style={{ fontWeight: 600, fontSize: "0.88rem", marginBottom: 4 }}>
                    {enrollment.is_replacement ? "Replace Existing Authenticator Secret" : "Manual Setup Secret Key"}
                  </div>
                  <code
                    style={{
                      display: "block",
                      background: "#fff",
                      border: "1px solid #D5DDE5",
                      padding: "8px 10px",
                      borderRadius: 6,
                      wordBreak: "break-all",
                      fontSize: "0.85rem",
                    }}
                  >
                    {enrollment.secret}
                  </code>
                </div>

                <div className="field">
                  <label>Enter Initial 6-Digit Authenticator Code *</label>
                  <input
                    className="input num"
                    maxLength={6}
                    value={initialTotpCode}
                    onChange={(e) => setInitialTotpCode(e.target.value)}
                    placeholder="123456"
                    required
                  />
                </div>

                <div style={{ display: "flex", gap: 8 }}>
                  <button type="submit" className="btn btn-primary btn-sm" disabled={Boolean(busy)}>
                    <ShieldCheck size={14} /> {busy === "confirm_totp" ? "Verifying..." : "Verify & Enable TOTP"}
                  </button>
                  <button type="button" className="btn btn-secondary btn-sm" onClick={() => setEnrollment(null)}>
                    Cancel
                  </button>
                </div>
              </form>
            </div>
          ) : (
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(280px, 1fr))", gap: 16 }}>
              {/* Enroll / Replace Box */}
              <form
                onSubmit={handleStartTotpSetup}
                style={{ border: "1px solid var(--border-subtle)", borderRadius: 8, padding: 14, display: "grid", gap: 10 }}
              >
                <div style={{ fontWeight: 600, fontSize: "0.9rem" }}>
                  {profile?.totp_enabled ? "Replace Authenticator Device" : "Enable Authenticator 2FA"}
                </div>
                <div style={{ fontSize: "0.82rem", color: "var(--text-secondary)" }}>
                  {profile?.totp_enabled
                    ? "Generate a new secret key and QR code to migrate to another authenticator device."
                    : "Reauthenticate with your current password to display an enrollment QR code."}
                </div>
                <div className="field">
                  <label>Current Password *</label>
                  <input
                    type="password"
                    className="input"
                    value={setupPassword}
                    onChange={(e) => setSetupPassword(e.target.value)}
                    placeholder="Enter current password"
                    required
                  />
                </div>
                <button type="submit" className="btn btn-primary btn-sm" disabled={Boolean(busy)}>
                  <KeyRound size={14} /> {profile?.totp_enabled ? "Start TOTP Replacement" : "Set Up TOTP"}
                </button>
              </form>

              {/* Recovery Code Regeneration */}
              {profile?.totp_enabled && (
                <form
                  onSubmit={handleRegenerateCodes}
                  style={{ border: "1px solid var(--border-subtle)", borderRadius: 8, padding: 14, display: "grid", gap: 10 }}
                >
                  <div style={{ fontWeight: 600, fontSize: "0.9rem" }}>
                    Recovery Codes ({profile.remaining_recovery_codes} unused)
                  </div>
                  <div className="field">
                    <label>Current Password *</label>
                    <input
                      type="password"
                      className="input"
                      value={regenForm.current_password}
                      onChange={(e) => setRegenForm((f) => ({ ...f, current_password: e.target.value }))}
                      required
                    />
                  </div>
                  <div className="field">
                    <label>Current 6-Digit TOTP Code *</label>
                    <input
                      className="input num"
                      maxLength={6}
                      value={regenForm.totp_code}
                      onChange={(e) => setRegenForm((f) => ({ ...f, totp_code: e.target.value }))}
                      placeholder="123456"
                      required
                    />
                  </div>
                  <button type="submit" className="btn btn-secondary btn-sm" disabled={Boolean(busy)}>
                    <RefreshCw size={14} /> Regenerate 10 Recovery Codes
                  </button>
                </form>
              )}

              {/* Disable TOTP */}
              {profile?.totp_enabled && (
                <form
                  onSubmit={handleDisableTotp}
                  style={{ border: "1px solid var(--border-subtle)", borderRadius: 8, padding: 14, display: "grid", gap: 10 }}
                >
                  <div style={{ fontWeight: 600, fontSize: "0.9rem", color: "var(--danger-text)" }}>
                    Disable Two-Factor Authentication
                  </div>
                  <div className="field">
                    <label>Current Password *</label>
                    <input
                      type="password"
                      className="input"
                      value={disableForm.current_password}
                      onChange={(e) => setDisableForm((f) => ({ ...f, current_password: e.target.value }))}
                      required
                    />
                  </div>
                  <div className="field">
                    <label>{disableForm.use_recovery_code ? "Recovery Code *" : "Current TOTP Code *"}</label>
                    <input
                      className="input num"
                      value={disableForm.code}
                      onChange={(e) => setDisableForm((f) => ({ ...f, code: e.target.value }))}
                      placeholder={disableForm.use_recovery_code ? "XXXX-XXXX-XXXX" : "123456"}
                      required
                    />
                  </div>
                  <label style={{ display: "flex", alignItems: "center", gap: 6, fontSize: "0.8rem" }}>
                    <input
                      type="checkbox"
                      checked={disableForm.use_recovery_code}
                      onChange={(e) => setDisableForm((f) => ({ ...f, use_recovery_code: e.target.checked, code: "" }))}
                    />
                    Verify using a recovery code instead
                  </label>
                  <button type="submit" className="btn btn-secondary btn-sm" disabled={Boolean(busy)}>
                    Disable 2FA
                  </button>
                </form>
              )}
            </div>
          )}
        </div>
      </div>

      {/* ACTIVE SESSIONS */}
      <div className="card" style={{ marginBottom: 16 }}>
        <div className="card-header">
          <h2 className="card-title">Active Sessions ({sessions.length})</h2>
          {sessions.length > 1 && (
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={() => setConfirmLogoutOthers(true)}
            >
              <LogOut size={14} /> Logout From Other Sessions
            </button>
          )}
        </div>

        <DataTable
          columns={[
            {
              key: "dev",
              label: "Device / Browser",
              render: (s) => (
                <div>
                  <strong>{describeUserAgent(s.user_agent)}</strong>
                  {s.is_current && (
                    <span className="badge badge-success" style={{ marginLeft: 8 }}>
                      Current Session
                    </span>
                  )}
                  {s.remember_device && (
                    <span className="badge badge-info" style={{ marginLeft: 6 }}>
                      Remembered (30d)
                    </span>
                  )}
                </div>
              ),
            },
            { key: "ip", label: "IP Address", cellClassName: "num", render: (s) => s.ip_address || "—" },
            { key: "created", label: "Signed In", render: (s) => new Date(s.created_at).toLocaleString() },
            {
              key: "used",
              label: "Last Activity",
              render: (s) => (s.last_used_at ? new Date(s.last_used_at).toLocaleString() : "—"),
            },
            { key: "exp", label: "Expires", render: (s) => new Date(s.expires_at).toLocaleString() },
            {
              key: "actions",
              label: "Actions",
              render: (s) =>
                s.is_current ? (
                  <span style={{ fontSize: "0.8rem", color: "var(--text-muted)" }}>Active here</span>
                ) : (
                  <button type="button" className="btn btn-secondary btn-sm" onClick={() => handleRevokeSession(s.id)}>
                    Revoke
                  </button>
                ),
            },
          ]}
          rows={sessions}
          rowKey={(s) => s.id}
          loading={loading}
          emptyMessage="No active sessions found."
        />
      </div>

      {/* SECURITY ACTIVITY HISTORY */}
      <div className="card">
        <div className="card-header">
          <h2 className="card-title">Security Activity History</h2>
          <button type="button" className="btn btn-secondary btn-sm" onClick={loadSecurityData} disabled={loading}>
            <RefreshCw size={14} /> Refresh
          </button>
        </div>

        <DataTable
          columns={[
            { key: "ts", label: "Date & Time", cellClassName: "num", render: (a) => new Date(a.created_at).toLocaleString() },
            { key: "act", label: "Security Event", render: (a) => <span className="badge badge-info">{a.action}</span> },
            { key: "ip", label: "IP Address", cellClassName: "num", render: (a) => a.ip_address || "—" },
            {
              key: "det",
              label: "Context",
              render: (a) => (
                <code style={{ fontSize: "0.75rem" }}>
                  {a.after_data ? JSON.stringify(a.after_data) : "—"}
                </code>
              ),
            },
          ]}
          rows={activity}
          rowKey={(a) => a.id}
          loading={loading}
          emptyMessage="No security events recorded yet."
        />
      </div>

      <ConfirmDialog
        isOpen={confirmLogoutOthers}
        title="Logout From Other Sessions?"
        message="All active sessions on other browsers or devices will be revoked immediately. This device stays signed in."
        confirmLabel="Revoke Other Sessions"
        confirmVariant="danger"
        busy={busy === "logout_others"}
        onCancel={() => setConfirmLogoutOthers(false)}
        onConfirm={handleLogoutOthers}
      />
    </>
  );
}
