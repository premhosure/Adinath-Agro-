import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import {
  AlertCircle,
  ArrowLeft,
  CheckCircle2,
  Eye,
  EyeOff,
  Mail,
  RefreshCw,
  Smartphone,
} from "lucide-react";
import { apiRequest } from "../api/client";
import {
  normalizeIndianPhoneInput,
  validatePasswordStrength,
} from "../utils/authHelpers";

export default function ForgotPasswordPage() {
  const navigate = useNavigate();

  // Steps: "identify" -> "method" -> "verify_email" | "verify_mobile" -> "reset"
  const [step, setStep] = useState("identify");
  const [identifier, setIdentifier] = useState("");
  const [channel, setChannel] = useState("EMAIL");
  const [providers, setProviders] = useState({
    email_configured: false,
    email_provider: "none",
    sms_configured: false,
    sms_provider: "none",
  });

  const [otp, setOtp] = useState("");
  const [resetToken, setResetToken] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [showPwd, setShowPwd] = useState(false);

  const [cooldownSecs, setCooldownSecs] = useState(0);
  const [expirySecs, setExpirySecs] = useState(0);

  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [statusMsg, setStatusMsg] = useState("");

  useEffect(() => {
    apiRequest("/api/auth/providers/status", { auth: false })
      .then((res) => {
        if (res) setProviders(res);
      })
      .catch(() => {});
  }, []);

  useEffect(() => {
    if (cooldownSecs <= 0 && expirySecs <= 0) return undefined;
    const timer = setInterval(() => {
      setCooldownSecs((s) => (s > 0 ? s - 1 : 0));
      setExpirySecs((s) => (s > 0 ? s - 1 : 0));
    }, 1000);
    return () => clearInterval(timer);
  }, [cooldownSecs, expirySecs]);

  function handleIdentifyContinue(e) {
    e.preventDefault();
    setError("");
    const trimmed = identifier.trim();
    if (!trimmed) {
      setError("Enter your registered email address or 10-digit Indian mobile number.");
      return;
    }
    if (trimmed.includes("@")) {
      setChannel("EMAIL");
    } else {
      const { error: phoneErr } = normalizeIndianPhoneInput(trimmed);
      if (phoneErr) {
        setError("Enter a valid email address or 10-digit Indian mobile number.");
        return;
      }
      setChannel("SMS");
    }
    setStep("method");
  }

  async function sendOtpRequest(selectedChannel) {
    setError("");
    setStatusMsg("");
    if (selectedChannel === "SMS") {
      const { error: phoneErr } = normalizeIndianPhoneInput(identifier);
      if (phoneErr) {
        setError(phoneErr);
        return;
      }
    } else if (!identifier.includes("@")) {
      setError("Enter a registered email address for Email OTP recovery.");
      return;
    }

    setBusy(true);
    try {
      const res = await apiRequest("/api/auth/forgot-password/request-otp", {
        method: "POST",
        auth: false,
        body: {
          identifier: identifier.trim(),
          channel: selectedChannel,
        },
      });
      setChannel(selectedChannel);
      setCooldownSecs(Number(res?.cooldown_seconds || 60));
      setExpirySecs(Number(res?.expires_in_seconds || 300));
      setStatusMsg(res?.message || "Verification OTP sent.");
      setOtp("");
      setStep(selectedChannel === "EMAIL" ? "verify_email" : "verify_mobile");
    } catch (err) {
      setError(err.message || "Unable to deliver verification OTP.");
    } finally {
      setBusy(false);
    }
  }

  async function handleVerifyOtpSubmit(e) {
    e.preventDefault();
    setError("");
    if (otp.trim().length !== 6) {
      setError("Enter the 6-digit verification OTP.");
      return;
    }
    setBusy(true);
    try {
      const res = await apiRequest("/api/auth/forgot-password/verify-otp", {
        method: "POST",
        auth: false,
        body: {
          identifier: identifier.trim(),
          channel,
          otp: otp.trim(),
        },
      });
      setResetToken(res.reset_token);
      setStatusMsg("OTP verified. Choose a strong new password.");
      setStep("reset");
    } catch (err) {
      setError(err.message || "Invalid or expired OTP.");
    } finally {
      setBusy(false);
    }
  }

  async function handleResetPasswordSubmit(e) {
    e.preventDefault();
    setError("");
    const pwdErr = validatePasswordStrength(newPassword, confirmPassword);
    if (pwdErr) {
      setError(pwdErr);
      return;
    }
    setBusy(true);
    try {
      await apiRequest("/api/auth/forgot-password/reset", {
        method: "POST",
        auth: false,
        body: {
          reset_token: resetToken,
          new_password: newPassword,
          confirm_password: confirmPassword,
        },
      });
      navigate("/login?notice=password_reset", { replace: true });
    } catch (err) {
      setError(err.message || "Unable to reset password.");
    } finally {
      setBusy(false);
    }
  }

  const formatTimer = (secs) => {
    const m = Math.floor(secs / 60);
    const s = secs % 60;
    return `${m}:${String(s).padStart(2, "0")}`;
  };

  return (
    <div className="auth-shell">
      <div className="auth-split-card">
        <div className="auth-logo-panel">
          <img src="/adinath-logo.webp" alt="Adinath Agro Service" className="auth-logo-img" />
          <div className="auth-logo-caption">Account Recovery &amp; Password Reset</div>
        </div>

        <div className="auth-form-panel">
          {error && (
            <div className="alert alert-error" style={{ marginBottom: 14 }}>
              <AlertCircle size={16} />
              <span>{error}</span>
            </div>
          )}

          {statusMsg && (
            <div className="alert alert-success" style={{ marginBottom: 14 }}>
              <CheckCircle2 size={16} />
              <span>{statusMsg}</span>
            </div>
          )}

          {step === "identify" && (
            <>
              <h2>Forgot Password</h2>
              <p className="auth-subtitle">
                Enter your registered email address or mobile number to recover access
              </p>

              <form onSubmit={handleIdentifyContinue} style={{ display: "grid", gap: 14 }}>
                <div className="field">
                  <label htmlFor="fp-identifier">Registered Email or Mobile (+91)</label>
                  <input
                    id="fp-identifier"
                    className="input"
                    value={identifier}
                    onChange={(e) => setIdentifier(e.target.value)}
                    placeholder="user@adinathagro.com or +919876543210"
                    required
                  />
                </div>
                <button type="submit" className="btn btn-primary">
                  Choose Verification Method
                </button>
              </form>
            </>
          )}

          {step === "method" && (
            <>
              <h2>Select Verification Method</h2>
              <p className="auth-subtitle">
                Choose how to receive your 6-digit single-use verification OTP
              </p>

              <div style={{ display: "grid", gap: 10 }}>
                <button
                  type="button"
                  className={`btn ${channel === "EMAIL" ? "btn-primary" : "btn-secondary"}`}
                  style={{ justifyContent: "space-between", display: "flex", alignItems: "center" }}
                  disabled={busy || !providers.email_configured}
                  onClick={() => sendOtpRequest("EMAIL")}
                >
                  <span style={{ display: "inline-flex", alignItems: "center", gap: 8 }}>
                    <Mail size={16} /> Send 6-Digit OTP via Email
                  </span>
                  <span style={{ fontSize: "0.76rem", opacity: 0.9 }}>
                    {providers.email_configured ? providers.email_provider.toUpperCase() : "Not Configured"}
                  </span>
                </button>

                <button
                  type="button"
                  className={`btn ${channel === "SMS" ? "btn-primary" : "btn-secondary"}`}
                  style={{ justifyContent: "space-between", display: "flex", alignItems: "center" }}
                  disabled={busy || !providers.sms_configured}
                  onClick={() => sendOtpRequest("SMS")}
                >
                  <span style={{ display: "inline-flex", alignItems: "center", gap: 8 }}>
                    <Smartphone size={16} /> Send 6-Digit OTP via Mobile SMS
                  </span>
                  <span style={{ fontSize: "0.76rem", opacity: 0.9 }}>
                    {providers.sms_configured ? providers.sms_provider.toUpperCase() : "Not Configured"}
                  </span>
                </button>

                {!providers.email_configured && !providers.sms_configured && (
                  <div
                    className="alert"
                    style={{
                      background: "var(--warn-bg)",
                      color: "var(--warn-text)",
                      border: "1px solid #fcd34d",
                      fontSize: "0.82rem",
                    }}
                  >
                    Email SMTP and Indian SMS providers are not configured on this server yet. Contact your Store Owner or configure credentials in backend .env.
                  </div>
                )}

                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={() => {
                    setStep("identify");
                    setError("");
                  }}
                >
                  <ArrowLeft size={14} /> Edit Email / Mobile
                </button>
              </div>
            </>
          )}

          {(step === "verify_email" || step === "verify_mobile") && (
            <>
              <h2>{step === "verify_email" ? "Email OTP Verification" : "Mobile OTP Verification"}</h2>
              <p className="auth-subtitle">
                Enter the 6-digit code sent to <strong>{identifier}</strong>
                {expirySecs > 0 ? ` · Expires in ${formatTimer(expirySecs)}` : " · OTP expired"}
              </p>

              <form onSubmit={handleVerifyOtpSubmit} style={{ display: "grid", gap: 14 }}>
                <div className="field">
                  <label htmlFor="fp-otp">6-Digit OTP Code</label>
                  <input
                    id="fp-otp"
                    className="input num"
                    maxLength={6}
                    value={otp}
                    onChange={(e) => setOtp(e.target.value)}
                    placeholder="Enter 6-digit OTP"
                    style={{ fontSize: "1.15rem", letterSpacing: 4 }}
                    required
                  />
                </div>

                <button type="submit" className="btn btn-primary" disabled={busy || otp.trim().length !== 6}>
                  {busy ? "Verifying..." : "Verify OTP & Continue"}
                </button>
              </form>

              <div
                style={{
                  marginTop: 12,
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  fontSize: "0.83rem",
                }}
              >
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  disabled={busy || cooldownSecs > 0}
                  onClick={() => sendOtpRequest(channel)}
                >
                  <RefreshCw size={13} />{" "}
                  {cooldownSecs > 0 ? `Resend in ${cooldownSecs}s` : "Resend OTP"}
                </button>

                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={() => {
                    setStep("method");
                    setError("");
                    setStatusMsg("");
                  }}
                >
                  Switch Method
                </button>
              </div>
            </>
          )}

          {step === "reset" && (
            <>
              <h2>Reset Password</h2>
              <p className="auth-subtitle">
                Set a new password. Existing sessions on all devices will be signed out.
              </p>

              <form onSubmit={handleResetPasswordSubmit} style={{ display: "grid", gap: 12 }}>
                <div className="field">
                  <label htmlFor="fp-new-pwd">New Password *</label>
                  <div className="input-icon-wrap">
                    <input
                      id="fp-new-pwd"
                      type={showPwd ? "text" : "password"}
                      className="input"
                      value={newPassword}
                      onChange={(e) => setNewPassword(e.target.value)}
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
                  <label htmlFor="fp-confirm-pwd">Confirm New Password *</label>
                  <input
                    id="fp-confirm-pwd"
                    type={showPwd ? "text" : "password"}
                    className="input"
                    value={confirmPassword}
                    onChange={(e) => setConfirmPassword(e.target.value)}
                    placeholder="Re-enter new password"
                    required
                  />
                </div>

                <button type="submit" className="btn btn-primary" disabled={busy}>
                  {busy ? "Resetting Password..." : "Update Password"}
                </button>
              </form>
            </>
          )}

          <div style={{ marginTop: 18, textAlign: "center", fontSize: "0.84rem" }}>
            <Link to="/login" style={{ color: "var(--brand-primary)", fontWeight: 500, textDecoration: "none" }}>
              Back to Sign In
            </Link>
          </div>
        </div>
      </div>
    </div>
  );
}
