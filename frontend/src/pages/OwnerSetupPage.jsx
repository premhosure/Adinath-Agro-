import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import {
  AlertCircle,
  CheckCircle2,
  Eye,
  EyeOff,
  Mail,
  ShieldCheck,
  Smartphone,
} from "lucide-react";
import { apiRequest } from "../api/client";
import { useAuth } from "../context/AuthContext";
import {
  normalizeIndianPhoneInput,
  validatePasswordStrength,
} from "../utils/authHelpers";

export default function OwnerSetupPage() {
  const { isAuthenticated, setupInitialOwner } = useAuth();
  const navigate = useNavigate();

  const [checking, setChecking] = useState(true);
  const [needsSetup, setNeedsSetup] = useState(false);
  const [providers, setProviders] = useState({
    email_configured: false,
    email_provider: "none",
    sms_configured: false,
    sms_provider: "none",
  });

  const [form, setForm] = useState({
    full_name: "",
    username: "",
    email: "",
    phone: "",
    password: "",
    confirm_password: "",
  });
  const [showPassword, setShowPassword] = useState(false);
  const [showConfirm, setShowConfirm] = useState(false);

  // Optional live OTP verification states when Email / SMS providers are configured
  const [emailOtp, setEmailOtp] = useState("");
  const [emailOtpSent, setEmailOtpSent] = useState(false);
  const [emailToken, setEmailToken] = useState("");
  const [smsOtp, setSmsOtp] = useState("");
  const [smsOtpSent, setSmsOtpSent] = useState(false);
  const [smsToken, setSmsToken] = useState("");

  const [otpBusy, setOtpBusy] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");
  const [infoNote, setInfoNote] = useState("");

  useEffect(() => {
    if (isAuthenticated) {
      navigate("/", { replace: true });
    }
  }, [isAuthenticated, navigate]);

  useEffect(() => {
    let cancelled = false;
    Promise.all([
      apiRequest("/api/auth/setup-status", { auth: false }),
      apiRequest("/api/auth/providers/status", { auth: false }),
    ])
      .then(([statusRes, provRes]) => {
        if (cancelled) return;
        const needed = Boolean(statusRes?.needs_setup);
        setNeedsSetup(needed);
        if (provRes) setProviders(provRes);
        if (!needed) {
          navigate("/login", { replace: true });
        }
      })
      .catch(() => {
        if (!cancelled) navigate("/login", { replace: true });
      })
      .finally(() => {
        if (!cancelled) setChecking(false);
      });
    return () => {
      cancelled = true;
    };
  }, [navigate]);

  async function handleSendOtp(channel) {
    setError("");
    setInfoNote("");
    if (channel === "EMAIL") {
      if (!form.email.trim()) {
        setError("Enter your email address before requesting an Email OTP.");
        return;
      }
    } else {
      const { error: phoneErr } = normalizeIndianPhoneInput(form.phone);
      if (phoneErr) {
        setError(phoneErr);
        return;
      }
    }

    setOtpBusy(`send_${channel}`);
    try {
      const res = await apiRequest("/api/auth/setup/send-otp", {
        method: "POST",
        auth: false,
        body: {
          channel,
          email: channel === "EMAIL" ? form.email.trim() : null,
          phone: channel === "SMS" ? form.phone.trim() : null,
        },
      });
      if (channel === "EMAIL") setEmailOtpSent(true);
      else setSmsOtpSent(true);
      setInfoNote(res?.message || `Verification OTP sent via ${channel}.`);
    } catch (err) {
      setError(err.message || `Unable to send ${channel} verification OTP.`);
    } finally {
      setOtpBusy("");
    }
  }

  async function handleVerifyOtp(channel) {
    setError("");
    setInfoNote("");
    const code = channel === "EMAIL" ? emailOtp.trim() : smsOtp.trim();
    const identifier = channel === "EMAIL" ? form.email.trim() : form.phone.trim();
    if (code.length !== 6) {
      setError("Enter the 6-digit verification code.");
      return;
    }

    setOtpBusy(`verify_${channel}`);
    try {
      const res = await apiRequest("/api/auth/setup/verify-otp", {
        method: "POST",
        auth: false,
        body: { channel, identifier, otp: code },
      });
      if (channel === "EMAIL") setEmailToken(res.verification_token);
      else setSmsToken(res.verification_token);
      setInfoNote(`${channel === "EMAIL" ? "Email" : "Mobile"} contact verified.`);
    } catch (err) {
      setError(err.message || "OTP verification failed.");
    } finally {
      setOtpBusy("");
    }
  }

  async function handleSubmit(event) {
    event.preventDefault();
    setError("");
    setInfoNote("");

    const pwdErr = validatePasswordStrength(form.password, form.confirm_password);
    if (pwdErr) {
      setError(pwdErr);
      return;
    }

    let normalizedPhone = null;
    if (form.phone.trim()) {
      const phoneRes = normalizeIndianPhoneInput(form.phone);
      if (phoneRes.error) {
        setError(phoneRes.error);
        return;
      }
      normalizedPhone = phoneRes.normalized;
    }

    if (providers.email_configured && !emailToken) {
      setError("Please verify your email address via OTP before completing Owner setup.");
      return;
    }
    if (normalizedPhone && providers.sms_configured && !smsToken) {
      setError("Please verify your mobile number via SMS OTP before completing Owner setup.");
      return;
    }

    setSubmitting(true);
    try {
      await setupInitialOwner(
        {
          full_name: form.full_name.trim(),
          username: form.username.trim() || null,
          email: form.email.trim(),
          phone: normalizedPhone,
          password: form.password,
          confirm_password: form.confirm_password,
          email_verification_token: emailToken || null,
          sms_verification_token: smsToken || null,
        },
        { autoSignIn: false }
      );
      navigate("/login?notice=setup_complete", { replace: true });
    } catch (err) {
      setError(err.message || "Unable to complete Owner registration.");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="auth-shell">
      <div className="auth-split-card" style={{ maxWidth: 920 }}>
        <div className="auth-logo-panel">
          <img
            src="/adinath-logo.webp"
            alt="Adinath Agro Service"
            className="auth-logo-img"
          />
          <div className="auth-logo-caption">
            Agricultural Products Shop Management
          </div>
          <div
            style={{
              marginTop: 18,
              padding: "10px 14px",
              borderRadius: 8,
              background: "var(--brand-soft)",
              color: "var(--brand-soft-text)",
              fontSize: "0.8rem",
              lineHeight: 1.45,
              textAlign: "left",
            }}
          >
            <strong>Initial Store Owner Registration</strong>
            <div>
              Available only before the first Owner account is created. Public signup closes permanently immediately afterward.
            </div>
          </div>
        </div>

        <div className="auth-form-panel">
          {checking ? (
            <p className="auth-subtitle">Checking installation setup status...</p>
          ) : !needsSetup ? (
            <p className="auth-subtitle">Owner setup already completed. Redirecting to Sign In...</p>
          ) : (
            <>
              <h2>First-Time Owner Setup</h2>
              <p className="auth-subtitle" style={{ marginBottom: 16 }}>
                Register the verified Store Owner account for Adinath Agro Service
              </p>

              {error && (
                <div className="alert alert-error" style={{ marginBottom: 12 }}>
                  <AlertCircle size={16} />
                  <span>{error}</span>
                </div>
              )}

              {infoNote && (
                <div className="alert alert-success" style={{ marginBottom: 12 }}>
                  <CheckCircle2 size={16} />
                  <span>{infoNote}</span>
                </div>
              )}

              {(!providers.email_configured || !providers.sms_configured) && (
                <div
                  className="alert"
                  style={{
                    marginBottom: 12,
                    background: "var(--warn-bg)",
                    color: "var(--warn-text)",
                    border: "1px solid #fcd34d",
                    fontSize: "0.8rem",
                  }}
                >
                  <ShieldCheck size={16} style={{ flexShrink: 0 }} />
                  <span>
                    Contact verification status: Email provider ({providers.email_configured ? providers.email_provider : "not configured"}), SMS provider ({providers.sms_configured ? providers.sms_provider : "not configured"}).
                  </span>
                </div>
              )}

              <form onSubmit={handleSubmit} style={{ display: "grid", gap: 11 }}>
                <div className="form-grid-2">
                  <div className="field">
                    <label htmlFor="owner-fullname">Full Name *</label>
                    <input
                      id="owner-fullname"
                      className="input"
                      value={form.full_name}
                      onChange={(e) => setForm((p) => ({ ...p, full_name: e.target.value }))}
                      placeholder="e.g. Rajesh Patel"
                      required
                    />
                  </div>
                  <div className="field">
                    <label htmlFor="owner-username">Username (optional)</label>
                    <input
                      id="owner-username"
                      className="input"
                      value={form.username}
                      onChange={(e) => setForm((p) => ({ ...p, username: e.target.value }))}
                      placeholder="Auto-generated if blank"
                    />
                  </div>
                </div>

                <div className="field">
                  <label htmlFor="owner-email">Email Address *</label>
                  <div style={{ display: "flex", gap: 8 }}>
                    <input
                      id="owner-email"
                      type="email"
                      className="input"
                      value={form.email}
                      disabled={Boolean(emailToken)}
                      onChange={(e) => {
                        setForm((p) => ({ ...p, email: e.target.value }));
                        setEmailOtpSent(false);
                      }}
                      placeholder="owner@adinathagro.com"
                      required
                    />
                    {providers.email_configured && !emailToken && (
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        style={{ whiteSpace: "nowrap" }}
                        disabled={Boolean(otpBusy)}
                        onClick={() => handleSendOtp("EMAIL")}
                      >
                        <Mail size={14} /> {emailOtpSent ? "Resend" : "Send OTP"}
                      </button>
                    )}
                    {emailToken && (
                      <span className="badge badge-success" style={{ alignSelf: "center" }}>
                        Verified
                      </span>
                    )}
                  </div>
                  {providers.email_configured && emailOtpSent && !emailToken && (
                    <div style={{ display: "flex", gap: 8, marginTop: 6 }}>
                      <input
                        className="input num"
                        maxLength={6}
                        placeholder="6-digit Email OTP"
                        value={emailOtp}
                        onChange={(e) => setEmailOtp(e.target.value)}
                      />
                      <button
                        type="button"
                        className="btn btn-primary btn-sm"
                        disabled={Boolean(otpBusy)}
                        onClick={() => handleVerifyOtp("EMAIL")}
                      >
                        Verify Email
                      </button>
                    </div>
                  )}
                </div>

                <div className="field">
                  <label htmlFor="owner-phone">Mobile Number (+91) *</label>
                  <div style={{ display: "flex", gap: 8 }}>
                    <input
                      id="owner-phone"
                      className="input num"
                      value={form.phone}
                      disabled={Boolean(smsToken)}
                      onChange={(e) => {
                        setForm((p) => ({ ...p, phone: e.target.value }));
                        setSmsOtpSent(false);
                      }}
                      placeholder="+919876543210"
                      required
                    />
                    {providers.sms_configured && !smsToken && (
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        style={{ whiteSpace: "nowrap" }}
                        disabled={Boolean(otpBusy)}
                        onClick={() => handleSendOtp("SMS")}
                      >
                        <Smartphone size={14} /> {smsOtpSent ? "Resend" : "Send SMS OTP"}
                      </button>
                    )}
                    {smsToken && (
                      <span className="badge badge-success" style={{ alignSelf: "center" }}>
                        Verified
                      </span>
                    )}
                  </div>
                  {providers.sms_configured && smsOtpSent && !smsToken && (
                    <div style={{ display: "flex", gap: 8, marginTop: 6 }}>
                      <input
                        className="input num"
                        maxLength={6}
                        placeholder="6-digit SMS OTP"
                        value={smsOtp}
                        onChange={(e) => setSmsOtp(e.target.value)}
                      />
                      <button
                        type="button"
                        className="btn btn-primary btn-sm"
                        disabled={Boolean(otpBusy)}
                        onClick={() => handleVerifyOtp("SMS")}
                      >
                        Verify Mobile
                      </button>
                    </div>
                  )}
                </div>

                <div className="form-grid-2">
                  <div className="field">
                    <label htmlFor="owner-password">Password *</label>
                    <div className="input-icon-wrap">
                      <input
                        id="owner-password"
                        type={showPassword ? "text" : "password"}
                        className="input"
                        minLength={8}
                        value={form.password}
                        onChange={(e) => setForm((p) => ({ ...p, password: e.target.value }))}
                        placeholder="Min 8 chars, A-z & 0-9"
                        style={{ paddingRight: 36 }}
                        required
                      />
                      <button
                        type="button"
                        onClick={() => setShowPassword((v) => !v)}
                        aria-label={showPassword ? "Hide password" : "Show password"}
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
                        {showPassword ? <EyeOff size={15} /> : <Eye size={15} />}
                      </button>
                    </div>
                  </div>
                  <div className="field">
                    <label htmlFor="owner-confirm-password">Confirm Password *</label>
                    <div className="input-icon-wrap">
                      <input
                        id="owner-confirm-password"
                        type={showConfirm ? "text" : "password"}
                        className="input"
                        minLength={8}
                        value={form.confirm_password}
                        onChange={(e) => setForm((p) => ({ ...p, confirm_password: e.target.value }))}
                        placeholder="Re-enter password"
                        style={{ paddingRight: 36 }}
                        required
                      />
                      <button
                        type="button"
                        onClick={() => setShowConfirm((v) => !v)}
                        aria-label={showConfirm ? "Hide confirm password" : "Show confirm password"}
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
                        {showConfirm ? <EyeOff size={15} /> : <Eye size={15} />}
                      </button>
                    </div>
                  </div>
                </div>

                <button
                  type="submit"
                  className="btn btn-primary"
                  disabled={submitting}
                  style={{ marginTop: 4 }}
                >
                  {submitting ? "Creating Owner Account..." : "Complete Owner Setup"}
                </button>
              </form>

              <div style={{ marginTop: 14, textAlign: "center", fontSize: "0.84rem" }}>
                <Link to="/login" style={{ color: "var(--brand-primary)", fontWeight: 500 }}>
                  Already set up? Sign In
                </Link>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
