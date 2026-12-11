import { useCallback, useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import {
  AlertCircle,
  CheckCircle2,
  Eye,
  EyeOff,
  RefreshCw,
  ShieldCheck,
  UserCheck,
} from "lucide-react";
import { apiRequest } from "../api/client";
import { validatePasswordStrength } from "../utils/authHelpers";

export default function AcceptInvitePage() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();

  const [inviteToken, setInviteToken] = useState(searchParams.get("token") || "");
  const [preview, setPreview] = useState(null);
  const [loadingToken, setLoadingToken] = useState(Boolean(searchParams.get("token")));

  const [otp, setOtp] = useState("");
  const [verificationToken, setVerificationToken] = useState("");
  const [cooldown, setCooldown] = useState(0);

  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [showPwd, setShowPwd] = useState(false);

  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [statusMsg, setStatusMsg] = useState("");

  useEffect(() => {
    if (cooldown <= 0) return undefined;
    const t = setInterval(() => setCooldown((s) => (s > 0 ? s - 1 : 0)), 1000);
    return () => clearInterval(t);
  }, [cooldown]);

  const loadTokenPreview = useCallback(async (tok) => {
    const cleaned = String(tok || "").trim();
    if (!cleaned) return;
    setLoadingToken(true);
    setError("");
    try {
      const res = await apiRequest("/api/auth/invitations/verify-token", {
        auth: false,
        params: { token: cleaned },
      });
      setPreview(res);
    } catch (err) {
      setPreview(null);
      setError(err.message || "Invitation link is invalid or expired.");
    } finally {
      setLoadingToken(false);
    }
  }, []);

  useEffect(() => {
    const initial = searchParams.get("token");
    if (initial) {
      setInviteToken(initial);
      loadTokenPreview(initial);
    }
  }, [loadTokenPreview, searchParams]);

  async function handleResendOtp() {
    setError("");
    setStatusMsg("");
    setBusy("resend");
    try {
      const res = await apiRequest("/api/auth/invitations/request-otp", {
        method: "POST",
        auth: false,
        body: { invite_token: inviteToken.trim() },
      });
      setCooldown(Number(res?.cooldown_seconds || 60));
      setStatusMsg(res?.message || "Verification OTP resent.");
    } catch (err) {
      setError(err.message || "Unable to send OTP.");
    } finally {
      setBusy("");
    }
  }

  async function handleVerifyOtp() {
    setError("");
    setStatusMsg("");
    if (otp.trim().length !== 6) {
      setError("Enter the 6-digit invitation verification OTP.");
      return;
    }
    setBusy("verify_otp");
    try {
      const res = await apiRequest("/api/auth/invitations/verify-otp", {
        method: "POST",
        auth: false,
        body: {
          invite_token: inviteToken.trim(),
          otp: otp.trim(),
        },
      });
      setVerificationToken(res.verification_token);
      setPreview((prev) => (prev ? { ...prev, contact_verified: true } : prev));
      setStatusMsg("Contact verified. Set your password to activate your account.");
    } catch (err) {
      setError(err.message || "OTP verification failed.");
    } finally {
      setBusy("");
    }
  }

  async function handleActivateSubmit(e) {
    e.preventDefault();
    setError("");
    const pwdErr = validatePasswordStrength(password, confirmPassword);
    if (pwdErr) {
      setError(pwdErr);
      return;
    }
    if (!preview?.contact_verified && !verificationToken && otp.trim().length !== 6) {
      setError("Please verify your contact OTP code before activating your account.");
      return;
    }

    setBusy("accept");
    try {
      await apiRequest("/api/auth/invitations/accept", {
        method: "POST",
        auth: false,
        body: {
          invite_token: inviteToken.trim(),
          username: username.trim() || null,
          password,
          confirm_password: confirmPassword,
          otp: !preview?.contact_verified && !verificationToken ? otp.trim() : null,
          verification_token: verificationToken || null,
        },
      });
      navigate("/login?notice=invite_activated", { replace: true });
    } catch (err) {
      setError(err.message || "Unable to activate employee account.");
    } finally {
      setBusy("");
    }
  }

  return (
    <div className="auth-shell">
      <div className="auth-split-card" style={{ maxWidth: 900 }}>
        <div className="auth-logo-panel">
          <img src="/adinath-logo.webp" alt="Adinath Agro Service" className="auth-logo-img" />
          <div className="auth-logo-caption">Employee Account Activation</div>
        </div>

        <div className="auth-form-panel">
          <h2>Activate Employee Account</h2>
          <p className="auth-subtitle" style={{ marginBottom: 14 }}>
            Verify your invited contact details and set your password
          </p>

          {error && (
            <div className="alert alert-error" style={{ marginBottom: 12 }}>
              <AlertCircle size={16} />
              <span>{error}</span>
            </div>
          )}

          {statusMsg && (
            <div className="alert alert-success" style={{ marginBottom: 12 }}>
              <CheckCircle2 size={16} />
              <span>{statusMsg}</span>
            </div>
          )}

          {loadingToken ? (
            <p className="auth-subtitle">Validating invitation token...</p>
          ) : !preview ? (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                loadTokenPreview(inviteToken);
              }}
              style={{ display: "grid", gap: 12 }}
            >
              <div className="field">
                <label htmlFor="inv-token">Invitation Token</label>
                <input
                  id="inv-token"
                  className="input"
                  value={inviteToken}
                  onChange={(e) => setInviteToken(e.target.value)}
                  placeholder="Paste your invitation token from email or SMS"
                  required
                />
              </div>
              <button type="submit" className="btn btn-primary">
                Verify Invitation Link
              </button>
            </form>
          ) : (
            <>
              <div
                style={{
                  background: "var(--bg-subtle)",
                  border: "1px solid var(--border-subtle)",
                  borderRadius: 8,
                  padding: "10px 12px",
                  marginBottom: 12,
                  fontSize: "0.84rem",
                }}
              >
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                  <span>
                    <UserCheck size={14} style={{ verticalAlign: "middle", marginRight: 6 }} />
                    <strong>{preview.full_name}</strong>
                  </span>
                  <span className="badge badge-info">Role: {preview.role_display_name}</span>
                </div>
                <div style={{ marginTop: 4, color: "var(--text-secondary)" }}>
                  Contact: {preview.email_masked || preview.phone_masked} · Channel: {preview.verification_channel}
                </div>
              </div>

              {!preview.contact_verified ? (
                <div
                  className="card"
                  style={{ padding: 12, marginBottom: 12, background: "var(--bg-subtle)" }}
                >
                  <div style={{ fontWeight: 600, fontSize: "0.85rem", marginBottom: 8 }}>
                    Step 1: Verify Contact OTP
                  </div>
                  <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                    <input
                      className="input num"
                      style={{ flex: 1, minWidth: 140 }}
                      maxLength={6}
                      placeholder="6-digit OTP code"
                      value={otp}
                      onChange={(e) => setOtp(e.target.value)}
                    />
                    <button
                      type="button"
                      className="btn btn-primary btn-sm"
                      disabled={Boolean(busy)}
                      onClick={handleVerifyOtp}
                    >
                      Verify OTP
                    </button>
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      disabled={Boolean(busy) || cooldown > 0}
                      onClick={handleResendOtp}
                    >
                      <RefreshCw size={13} /> {cooldown > 0 ? `${cooldown}s` : "Resend OTP"}
                    </button>
                  </div>
                </div>
              ) : (
                <div className="alert alert-success" style={{ marginBottom: 12 }}>
                  <ShieldCheck size={16} />
                  <span>Contact verified. Complete password setup below.</span>
                </div>
              )}

              <form onSubmit={handleActivateSubmit} style={{ display: "grid", gap: 11 }}>
                <div className="field">
                  <label htmlFor="acc-username">Username (optional)</label>
                  <input
                    id="acc-username"
                    className="input"
                    value={username}
                    onChange={(e) => setUsername(e.target.value)}
                    placeholder="Auto-generated if left blank"
                  />
                </div>

                <div className="form-grid-2">
                  <div className="field">
                    <label htmlFor="acc-pwd">Password *</label>
                    <div className="input-icon-wrap">
                      <input
                        id="acc-pwd"
                        type={showPwd ? "text" : "password"}
                        className="input"
                        value={password}
                        onChange={(e) => setPassword(e.target.value)}
                        placeholder="Min 8 chars, A-z & 0-9"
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
                    <label htmlFor="acc-confirm-pwd">Confirm Password *</label>
                    <input
                      id="acc-confirm-pwd"
                      type={showPwd ? "text" : "password"}
                      className="input"
                      value={confirmPassword}
                      onChange={(e) => setConfirmPassword(e.target.value)}
                      placeholder="Re-enter password"
                      required
                    />
                  </div>
                </div>

                <button type="submit" className="btn btn-primary" disabled={Boolean(busy)}>
                  {busy === "accept" ? "Activating Account..." : "Activate Account"}
                </button>
              </form>
            </>
          )}

          <div style={{ marginTop: 14, textAlign: "center", fontSize: "0.84rem" }}>
            <Link to="/login" style={{ color: "var(--brand-primary)", fontWeight: 500, textDecoration: "none" }}>
              Back to Sign In
            </Link>
          </div>
        </div>
      </div>
    </div>
  );
}
