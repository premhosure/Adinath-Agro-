import { useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import {
  AlertCircle,
  ArrowLeft,
  CheckCircle2,
  Eye,
  EyeOff,
  KeyRound,
  Lock,
  ShieldCheck,
  User,
} from "lucide-react";
import { apiRequest } from "../api/client";
import { useAuth } from "../context/AuthContext";

const NOTICE_MESSAGES = {
  setup_complete: "Owner account created successfully. Please sign in to continue.",
  password_reset: "Your password has been reset and previous sessions were signed out. Sign in with your new password.",
  invite_activated: "Your employee account has been activated. Sign in with your credentials.",
};

export default function LoginPage() {
  const { isAuthenticated, login, verifyTotpLogin } = useAuth();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();

  const [checkingSetup, setCheckingSetup] = useState(true);
  const [needsSetup, setNeedsSetup] = useState(false);

  const [identifier, setIdentifier] = useState("");
  const [password, setPassword] = useState("");
  const [rememberDevice, setRememberDevice] = useState(false);
  const [showPassword, setShowPassword] = useState(false);

  // Two-factor authenticator / recovery challenge state
  const [mfaChallenge, setMfaChallenge] = useState(null);
  const [totpCode, setTotpCode] = useState("");
  const [useRecoveryCode, setUseRecoveryCode] = useState(false);

  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");

  const noticeKey = searchParams.get("notice");
  const initialNotice = noticeKey ? NOTICE_MESSAGES[noticeKey] || "" : "";
  const [infoNote, setInfoNote] = useState(initialNotice);

  useEffect(() => {
    if (isAuthenticated) {
      navigate("/", { replace: true });
    }
  }, [isAuthenticated, navigate]);

  useEffect(() => {
    let cancelled = false;
    apiRequest("/api/auth/setup-status", { auth: false })
      .then((res) => {
        if (cancelled) return;
        const setupNeeded = Boolean(res?.needs_setup);
        setNeedsSetup(setupNeeded);
        if (setupNeeded) {
          navigate("/setup", { replace: true });
        }
      })
      .catch(() => {
        if (!cancelled) setNeedsSetup(false);
      })
      .finally(() => {
        if (!cancelled) setCheckingSetup(false);
      });
    return () => {
      cancelled = true;
    };
  }, [navigate]);

  async function handleLoginSubmit(event) {
    event.preventDefault();
    setError("");
    setInfoNote("");
    setSubmitting(true);
    try {
      const result = await login(identifier.trim(), password, rememberDevice);
      if (result?.mfaRequired) {
        setMfaChallenge({
          mfaToken: result.mfaToken,
          rememberDevice: result.rememberDevice,
        });
        setTotpCode("");
        setUseRecoveryCode(false);
      } else {
        navigate("/", { replace: true });
      }
    } catch (err) {
      setError(err.message || "Invalid email/mobile or password.");
    } finally {
      setSubmitting(false);
    }
  }

  async function handleTotpSubmit(event) {
    event.preventDefault();
    if (!mfaChallenge) return;
    setError("");
    setSubmitting(true);
    try {
      await verifyTotpLogin({
        mfaToken: mfaChallenge.mfaToken,
        code: totpCode.trim(),
        useRecoveryCode,
        rememberDevice: mfaChallenge.rememberDevice,
      });
      navigate("/", { replace: true });
    } catch (err) {
      setError(err.message || "Invalid authenticator or recovery code.");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="auth-shell">
      <div className="auth-split-card">
        <div className="auth-logo-panel">
          <img
            src="/adinath-logo.webp"
            alt="Adinath Agro Service"
            className="auth-logo-img"
          />
          <div className="auth-logo-caption">
            Agricultural Products Shop Management
          </div>
        </div>

        <div className="auth-form-panel">
          {checkingSetup ? (
            <p className="auth-subtitle">Loading Adinath Agro Service...</p>
          ) : mfaChallenge ? (
            <>
              <h2>Two-Factor Verification</h2>
              <p className="auth-subtitle" style={{ marginBottom: 16 }}>
                {useRecoveryCode
                  ? "Enter one of your single-use recovery codes (e.g. ABCD-EFGH-JKLM)"
                  : "Enter the 6-digit verification code from your Authenticator app"}
              </p>

              {error && (
                <div className="alert alert-error" style={{ marginBottom: 14 }}>
                  <AlertCircle size={16} />
                  <span>{error}</span>
                </div>
              )}

              <form onSubmit={handleTotpSubmit} style={{ display: "grid", gap: 14 }}>
                <div className="field">
                  <label htmlFor="login-totp-code">
                    {useRecoveryCode ? "Recovery Code" : "6-Digit Authenticator Code"}
                  </label>
                  <div className="input-icon-wrap">
                    <KeyRound size={16} className="input-icon-left" />
                    <input
                      id="login-totp-code"
                      className="input input-with-icon num"
                      value={totpCode}
                      onChange={(e) => setTotpCode(e.target.value)}
                      placeholder={useRecoveryCode ? "XXXX-XXXX-XXXX" : "123456"}
                      maxLength={useRecoveryCode ? 20 : 6}
                      autoFocus
                      required
                    />
                  </div>
                </div>

                <button type="submit" className="btn btn-primary" disabled={submitting}>
                  <ShieldCheck size={16} /> {submitting ? "Verifying..." : "Verify & Sign In"}
                </button>
              </form>

              <div
                style={{
                  marginTop: 14,
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  fontSize: "0.84rem",
                }}
              >
                <button
                  type="button"
                  onClick={() => {
                    setUseRecoveryCode((v) => !v);
                    setTotpCode("");
                    setError("");
                  }}
                  style={{
                    border: "none",
                    background: "transparent",
                    color: "var(--brand-primary)",
                    fontWeight: 500,
                    cursor: "pointer",
                    padding: 0,
                  }}
                >
                  {useRecoveryCode ? "Use Authenticator App Code" : "Use a Recovery Code"}
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setMfaChallenge(null);
                    setError("");
                    setTotpCode("");
                  }}
                  style={{
                    border: "none",
                    background: "transparent",
                    color: "var(--text-secondary)",
                    display: "inline-flex",
                    alignItems: "center",
                    gap: 4,
                    cursor: "pointer",
                    padding: 0,
                  }}
                >
                  <ArrowLeft size={14} /> Back
                </button>
              </div>
            </>
          ) : (
            <>
              <h2>Welcome Back</h2>
              <p className="auth-subtitle">
                Sign in with your registered email or mobile number
              </p>

              {error && (
                <div className="alert alert-error" style={{ marginBottom: 14 }}>
                  <AlertCircle size={16} />
                  <span>{error}</span>
                </div>
              )}

              {infoNote && (
                <div className="alert alert-success" style={{ marginBottom: 14 }}>
                  <CheckCircle2 size={16} />
                  <span>{infoNote}</span>
                </div>
              )}

              <form onSubmit={handleLoginSubmit} style={{ display: "grid", gap: 14 }}>
                <div className="field">
                  <label htmlFor="login-username">Email or Mobile Number (or Username)</label>
                  <div className="input-icon-wrap">
                    <User size={16} className="input-icon-left" />
                    <input
                      id="login-username"
                      className="input input-with-icon"
                      autoComplete="username"
                      value={identifier}
                      onChange={(e) => setIdentifier(e.target.value)}
                      placeholder="owner@adinathagro.com or +919876543210"
                      required
                    />
                  </div>
                </div>

                <div className="field">
                  <label htmlFor="login-password">Password</label>
                  <div className="input-icon-wrap">
                    <Lock size={16} className="input-icon-left" />
                    <input
                      id="login-password"
                      type={showPassword ? "text" : "password"}
                      className="input input-with-icon"
                      autoComplete="current-password"
                      value={password}
                      onChange={(e) => setPassword(e.target.value)}
                      placeholder="Enter password"
                      style={{ paddingRight: 38 }}
                      required
                    />
                    <button
                      type="button"
                      onClick={() => setShowPassword((s) => !s)}
                      aria-label={showPassword ? "Hide password" : "Show password"}
                      style={{
                        position: "absolute",
                        right: 9,
                        top: "50%",
                        transform: "translateY(-50%)",
                        border: "none",
                        background: "transparent",
                        cursor: "pointer",
                        color: "var(--text-muted)",
                        display: "inline-flex",
                      }}
                    >
                      {showPassword ? <EyeOff size={16} /> : <Eye size={16} />}
                    </button>
                  </div>
                </div>

                <div
                  style={{
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                    gap: 8,
                    marginTop: -2,
                    fontSize: "0.83rem",
                  }}
                >
                  <label style={{ display: "inline-flex", alignItems: "center", gap: 6, cursor: "pointer", color: "var(--text-secondary)" }}>
                    <input
                      type="checkbox"
                      checked={rememberDevice}
                      onChange={(e) => setRememberDevice(e.target.checked)}
                    />
                    Remember this device
                  </label>

                  <Link
                    to="/forgot-password"
                    style={{
                      color: "var(--brand-primary)",
                      fontWeight: 500,
                      textDecoration: "none",
                    }}
                  >
                    Forgot Password?
                  </Link>
                </div>

                <button type="submit" className="btn btn-primary" disabled={submitting}>
                  {submitting ? "Signing in..." : "Login"}
                </button>
              </form>

              {needsSetup && (
                <>
                  <div className="auth-or-divider">or</div>
                  <Link to="/setup" className="btn btn-secondary" style={{ textAlign: "center", textDecoration: "none" }}>
                    First-Time Owner Setup
                  </Link>
                </>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}
