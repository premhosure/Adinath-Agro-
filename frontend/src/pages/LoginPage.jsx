import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { AlertCircle, Eye, EyeOff, Lock, User } from "lucide-react";
import { apiRequest } from "../api/client";
import { useAuth } from "../context/AuthContext";

export default function LoginPage() {
  const { isAuthenticated, login, setupInitialOwner } = useAuth();
  const navigate = useNavigate();

  const [checkingSetup, setCheckingSetup] = useState(true);
  const [needsSetup, setNeedsSetup] = useState(false);
  const [mode, setMode] = useState("login");

  const [usernameOrEmail, setUsernameOrEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);

  const [setupForm, setSetupForm] = useState({
    username: "",
    email: "",
    full_name: "",
    phone: "",
    password: "",
  });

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
    apiRequest("/api/auth/setup-status", { auth: false })
      .then((res) => {
        if (!cancelled) {
          const setupNeeded = Boolean(res?.needs_setup);
          setNeedsSetup(setupNeeded);
          if (setupNeeded) {
            setMode("setup");
          }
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
  }, []);

  async function handleLoginSubmit(event) {
    event.preventDefault();
    setError("");
    setInfoNote("");
    setSubmitting(true);
    try {
      await login(usernameOrEmail, password);
      navigate("/", { replace: true });
    } catch (err) {
      setError(err.message || "Invalid username or password.");
    } finally {
      setSubmitting(false);
    }
  }

  async function handleSetupSubmit(event) {
    event.preventDefault();
    setError("");
    setInfoNote("");
    setSubmitting(true);
    try {
      await setupInitialOwner({
        username: setupForm.username.trim(),
        email: setupForm.email.trim(),
        full_name: setupForm.full_name.trim(),
        phone: setupForm.phone.trim() || null,
        password: setupForm.password,
      });
      navigate("/", { replace: true });
    } catch (err) {
      setError(err.message || "Unable to create Owner account.");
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
            <p className="auth-subtitle">Loading...</p>
          ) : mode === "setup" && needsSetup ? (
            <>
              <h2>Owner Setup</h2>
              <p className="auth-subtitle">
                Create the initial Owner account for Adinath Agro Service
              </p>

              {error && (
                <div className="alert alert-error" style={{ marginBottom: 14 }}>
                  <AlertCircle size={16} />
                  <span>{error}</span>
                </div>
              )}

              <form onSubmit={handleSetupSubmit} style={{ display: "grid", gap: 12 }}>
                <div className="field">
                  <label htmlFor="setup-fullname">Full Name</label>
                  <input
                    id="setup-fullname"
                    className="input"
                    value={setupForm.full_name}
                    onChange={(e) =>
                      setSetupForm((p) => ({ ...p, full_name: e.target.value }))
                    }
                    placeholder="Enter full name"
                    required
                  />
                </div>

                <div className="form-grid-2">
                  <div className="field">
                    <label htmlFor="setup-username">Username</label>
                    <input
                      id="setup-username"
                      className="input"
                      value={setupForm.username}
                      onChange={(e) =>
                        setSetupForm((p) => ({ ...p, username: e.target.value }))
                      }
                      placeholder="Enter username"
                      required
                    />
                  </div>
                  <div className="field">
                    <label htmlFor="setup-phone">Phone</label>
                    <input
                      id="setup-phone"
                      className="input"
                      value={setupForm.phone}
                      onChange={(e) =>
                        setSetupForm((p) => ({ ...p, phone: e.target.value }))
                      }
                      placeholder="+91..."
                    />
                  </div>
                </div>

                <div className="field">
                  <label htmlFor="setup-email">Email</label>
                  <input
                    id="setup-email"
                    type="email"
                    className="input"
                    value={setupForm.email}
                    onChange={(e) =>
                      setSetupForm((p) => ({ ...p, email: e.target.value }))
                    }
                    placeholder="owner@adinathagro.com"
                    required
                  />
                </div>

                <div className="field">
                  <label htmlFor="setup-password">Password</label>
                  <input
                    id="setup-password"
                    type="password"
                    minLength={8}
                    className="input"
                    value={setupForm.password}
                    onChange={(e) =>
                      setSetupForm((p) => ({ ...p, password: e.target.value }))
                    }
                    placeholder="Minimum 8 characters"
                    required
                  />
                </div>

                <button
                  type="submit"
                  className="btn btn-primary"
                  disabled={submitting}
                  style={{ marginTop: 4 }}
                >
                  {submitting ? "Creating Account..." : "Create Owner Account"}
                </button>
              </form>

              <div className="auth-or-divider">or</div>
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => {
                  setError("");
                  setMode("login");
                }}
              >
                Sign In
              </button>
            </>
          ) : (
            <>
              <h2>Welcome Back</h2>
              <p className="auth-subtitle">
                Sign in to access Adinath Agro Service
              </p>

              {error && (
                <div className="alert alert-error" style={{ marginBottom: 14 }}>
                  <AlertCircle size={16} />
                  <span>{error}</span>
                </div>
              )}

              {infoNote && (
                <div
                  className="alert"
                  style={{
                    marginBottom: 14,
                    background: "var(--brand-soft)",
                    color: "var(--brand-soft-text)",
                    border: "1px solid var(--border-subtle)",
                  }}
                >
                  <span>{infoNote}</span>
                </div>
              )}

              <form onSubmit={handleLoginSubmit} style={{ display: "grid", gap: 14 }}>
                <div className="field">
                  <label htmlFor="login-username">Username</label>
                  <div className="input-icon-wrap">
                    <User size={16} className="input-icon-left" />
                    <input
                      id="login-username"
                      className="input input-with-icon"
                      autoComplete="username"
                      value={usernameOrEmail}
                      onChange={(e) => setUsernameOrEmail(e.target.value)}
                      placeholder="Enter username"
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

                <div style={{ textAlign: "right", marginTop: -4 }}>
                  <button
                    type="button"
                    onClick={() =>
                      setInfoNote("Please contact the Store Owner or Admin to reset your password.")
                    }
                    style={{
                      border: "none",
                      background: "transparent",
                      color: "var(--brand-primary)",
                      fontSize: "0.82rem",
                      fontWeight: 500,
                      cursor: "pointer",
                      padding: 0,
                    }}
                  >
                    Forgot Password?
                  </button>
                </div>

                <button type="submit" className="btn btn-primary" disabled={submitting}>
                  {submitting ? "Signing in..." : "Login"}
                </button>
              </form>

              {needsSetup && (
                <>
                  <div className="auth-or-divider">or</div>
                  <button
                    type="button"
                    className="btn btn-secondary"
                    onClick={() => {
                      setError("");
                      setMode("setup");
                    }}
                  >
                    Owner Setup
                  </button>
                </>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}
