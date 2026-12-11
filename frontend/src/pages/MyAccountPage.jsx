import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  AlertCircle,
  CheckCircle2,
  Eye,
  EyeOff,
  Lock,
  Save,
  Shield,
  ShieldAlert,
  UserCircle2,
} from "lucide-react";
import { apiRequest } from "../api/client";
import { useAuth } from "../context/AuthContext";
import { formatRoleLabel, validatePasswordStrength } from "../utils/authHelpers";

export default function MyAccountPage() {
  const { refreshUser } = useAuth();
  const [profile, setProfile] = useState(null);
  const [fullName, setFullName] = useState("");
  const [loading, setLoading] = useState(true);
  const [savingProfile, setSavingProfile] = useState(false);

  const [pwdForm, setPwdForm] = useState({
    current_password: "",
    new_password: "",
    confirm_password: "",
    revoke_other_sessions: true,
  });
  const [showPwd, setShowPwd] = useState(false);
  const [savingPwd, setSavingPwd] = useState(false);

  const [error, setError] = useState("");
  const [successMsg, setSuccessMsg] = useState("");

  const loadProfile = useCallback(async () => {
    setLoading(true);
    try {
      const res = await apiRequest("/api/account/profile");
      setProfile(res);
      setFullName(res?.full_name || "");
    } catch (err) {
      setError(err.message || "Unable to load account profile.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadProfile();
  }, [loadProfile]);

  async function handleProfileSave(e) {
    e.preventDefault();
    setError("");
    setSuccessMsg("");
    setSavingProfile(true);
    try {
      const updated = await apiRequest("/api/account/profile", {
        method: "PATCH",
        body: { full_name: fullName.trim() },
      });
      setProfile(updated);
      await refreshUser();
      setSuccessMsg("Account profile updated.");
    } catch (err) {
      setError(err.message || "Unable to update profile.");
    } finally {
      setSavingProfile(false);
    }
  }

  async function handlePasswordChange(e) {
    e.preventDefault();
    setError("");
    setSuccessMsg("");

    const pwdErr = validatePasswordStrength(pwdForm.new_password, pwdForm.confirm_password);
    if (pwdErr) {
      setError(pwdErr);
      return;
    }

    setSavingPwd(true);
    try {
      const res = await apiRequest("/api/account/change-password", {
        method: "POST",
        body: pwdForm,
      });
      setPwdForm({
        current_password: "",
        new_password: "",
        confirm_password: "",
        revoke_other_sessions: true,
      });
      setSuccessMsg(
        `Password updated successfully${
          res?.revoked_other_sessions ? ` (${res.revoked_other_sessions} other session(s) signed out)` : ""
        }.`
      );
      await loadProfile();
    } catch (err) {
      setError(err.message || "Password change failed.");
    } finally {
      setSavingPwd(false);
    }
  }

  return (
    <>
      <div className="page-header-row">
        <div>
          <h1 className="page-title">My Account</h1>
          <div className="page-breadcrumb">Adinath Agro Service / Account / Profile &amp; Password</div>
          <p className="page-subtitle">
            View verified contact status, update display name, and manage password security
          </p>
        </div>

        <Link to="/security" className="btn btn-primary">
          <Shield size={15} /> Security Settings (2FA &amp; Sessions)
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
            justifyContent: "space-between",
          }}
        >
          <span style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <ShieldAlert size={16} />
            <span>
              <strong>Security Recommendation:</strong> Enable Authenticator-App TOTP 2FA for Owner and Administrator accounts.
            </span>
          </span>
          <Link to="/security" className="btn btn-primary btn-sm" style={{ textDecoration: "none" }}>
            Enable 2FA
          </Link>
        </div>
      )}

      {loading ? (
        <div className="card">
          <div className="empty-state">Loading account details...</div>
        </div>
      ) : (
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(360px, 1fr))", gap: 16 }}>
          <div className="card">
            <div className="card-header">
              <h2 className="card-title">
                <UserCircle2 size={16} style={{ verticalAlign: "middle", marginRight: 6 }} /> Profile Details
              </h2>
              <span className="badge badge-info">
                {(profile?.roles || []).map(formatRoleLabel).join(", ")}
              </span>
            </div>
            <div className="card-body">
              <form onSubmit={handleProfileSave} style={{ display: "grid", gap: 12 }}>
                <div className="form-grid-2">
                  <div className="field">
                    <label>Full Name *</label>
                    <input
                      className="input"
                      value={fullName}
                      onChange={(e) => setFullName(e.target.value)}
                      required
                    />
                  </div>
                  <div className="field">
                    <label>Username</label>
                    <input className="input" value={profile?.username || ""} disabled />
                  </div>
                </div>

                <div className="field">
                  <label>
                    Registered Email{" "}
                    <span className={`badge ${profile?.email_verified ? "badge-success" : "badge-warn"}`} style={{ marginLeft: 6 }}>
                      {profile?.email_verified ? "Verified" : "Unverified"}
                    </span>
                  </label>
                  <input className="input" value={profile?.email || ""} disabled />
                </div>

                <div className="field">
                  <label>
                    Registered Mobile{" "}
                    <span className={`badge ${profile?.phone_verified ? "badge-success" : "badge-neutral"}`} style={{ marginLeft: 6 }}>
                      {profile?.phone_verified ? "Verified" : profile?.phone ? "Unverified" : "Not Set"}
                    </span>
                  </label>
                  <input className="input num" value={profile?.phone || "—"} disabled />
                </div>

                <div style={{ fontSize: "0.82rem", color: "var(--text-muted)", display: "grid", gap: 4 }}>
                  <div>
                    <strong>Last Login:</strong>{" "}
                    {profile?.last_login_at ? new Date(profile.last_login_at).toLocaleString() : "—"}
                  </div>
                  <div>
                    <strong>Last Password Change:</strong>{" "}
                    {profile?.password_changed_at ? new Date(profile.password_changed_at).toLocaleString() : "Initial setup"}
                  </div>
                  <div>
                    <strong>Two-Factor Auth (TOTP):</strong>{" "}
                    {profile?.totp_enabled
                      ? `Enabled (${profile.remaining_recovery_codes} recovery codes remaining)`
                      : "Disabled"}
                  </div>
                </div>

                <div style={{ display: "flex", justifyContent: "flex-end" }}>
                  <button type="submit" className="btn btn-primary btn-sm" disabled={savingProfile}>
                    <Save size={14} /> {savingProfile ? "Saving..." : "Save Profile"}
                  </button>
                </div>
              </form>
            </div>
          </div>

          <div className="card">
            <div className="card-header">
              <h2 className="card-title">
                <Lock size={16} style={{ verticalAlign: "middle", marginRight: 6 }} /> Change Password
              </h2>
            </div>
            <div className="card-body">
              <form onSubmit={handlePasswordChange} style={{ display: "grid", gap: 12 }}>
                <div className="field">
                  <label>Current Password *</label>
                  <input
                    type={showPwd ? "text" : "password"}
                    className="input"
                    value={pwdForm.current_password}
                    onChange={(e) => setPwdForm((p) => ({ ...p, current_password: e.target.value }))}
                    placeholder="Reauthenticate current password"
                    required
                  />
                </div>

                <div className="field">
                  <label>New Password *</label>
                  <div className="input-icon-wrap">
                    <input
                      type={showPwd ? "text" : "password"}
                      className="input"
                      value={pwdForm.new_password}
                      onChange={(e) => setPwdForm((p) => ({ ...p, new_password: e.target.value }))}
                      placeholder="Min 8 chars, uppercase, lowercase & digit"
                      style={{ paddingRight: 36 }}
                      required
                    />
                    <button
                      type="button"
                      onClick={() => setShowPwd((v) => !v)}
                      style={{
                        position: "absolute",
                        right: 8,
                        top: "50%",
                        transform: "translateY(-50%)",
                        border: "none",
                        background: "transparent",
                        cursor: "pointer",
                        color: "var(--text-muted)",
                      }}
                    >
                      {showPwd ? <EyeOff size={15} /> : <Eye size={15} />}
                    </button>
                  </div>
                </div>

                <div className="field">
                  <label>Confirm New Password *</label>
                  <input
                    type={showPwd ? "text" : "password"}
                    className="input"
                    value={pwdForm.confirm_password}
                    onChange={(e) => setPwdForm((p) => ({ ...p, confirm_password: e.target.value }))}
                    required
                  />
                </div>

                <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: "0.84rem" }}>
                  <input
                    type="checkbox"
                    checked={pwdForm.revoke_other_sessions}
                    onChange={(e) => setPwdForm((p) => ({ ...p, revoke_other_sessions: e.target.checked }))}
                  />
                  Sign out all other active sessions on other devices
                </label>

                <div style={{ display: "flex", justifyContent: "flex-end" }}>
                  <button type="submit" className="btn btn-primary btn-sm" disabled={savingPwd}>
                    {savingPwd ? "Updating..." : "Update Password"}
                  </button>
                </div>
              </form>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
