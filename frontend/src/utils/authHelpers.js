export function validatePasswordStrength(password, confirmPassword = null) {
  const pwd = String(password || "");
  if (pwd.length < 8) {
    return "Password must be at least 8 characters long.";
  }
  if (!/[A-Z]/.test(pwd)) {
    return "Password must include at least one uppercase letter.";
  }
  if (!/[a-z]/.test(pwd)) {
    return "Password must include at least one lowercase letter.";
  }
  if (!/[0-9]/.test(pwd)) {
    return "Password must include at least one digit.";
  }
  if (confirmPassword !== null && pwd !== String(confirmPassword)) {
    return "Password and confirm password do not match.";
  }
  return null;
}

export function normalizeIndianPhoneInput(rawPhone) {
  const cleaned = String(rawPhone || "").replace(/[\s\-().]+/g, "").trim();
  if (!cleaned) return { normalized: null, error: "Mobile number is required." };

  let digits = cleaned.startsWith("+") ? cleaned.slice(1) : cleaned;
  if (!/^\d+$/.test(digits)) {
    return { normalized: null, error: "Enter digits only for mobile number." };
  }
  if (digits.length === 12 && digits.startsWith("91")) {
    digits = digits.slice(2);
  } else if (digits.length === 11 && digits.startsWith("0")) {
    digits = digits.slice(1);
  }
  if (digits.length !== 10 || !/^[6-9]\d{9}$/.test(digits)) {
    return {
      normalized: null,
      error: "Enter a valid 10-digit Indian mobile number (starting with 6-9).",
    };
  }
  return { normalized: `+91${digits}`, error: null };
}

export function hasAuthPermission(user, permKey) {
  if (!user) return false;
  const roles = user.roles || [];
  if (roles.includes("owner")) return true;
  if (!permKey) return true;
  return (user.permissions || []).includes(permKey);
}

export function canAccessSystemHealth(user) {
  if (!user) return false;
  const roles = (user.roles || []).map((r) => String(r).toLowerCase());
  if (roles.includes("owner")) return true;
  if (!roles.includes("admin")) return false;
  return hasAuthPermission(user, "settings:manage");
}

export function getSystemHealthStatusBadge(status) {
  const s = String(status || "");
  if (s === "Operational") return "badge-success";
  if (s === "Warning") return "badge-warn";
  if (s === "Unavailable") return "badge-danger";
  if (s === "Not Configured") return "badge-neutral";
  return "badge-neutral";
}

export function getSettingsValidationBadge(status) {
  const s = String(status || "");
  if (s === "Valid") return "badge-success";
  if (s === "Missing") return "badge-warn";
  if (s === "Requires verification") return "badge-warn";
  if (s === "Invalid") return "badge-danger";
  return "badge-neutral";
}

export function formatRoleLabel(roleName) {
  const map = {
    owner: "Owner",
    admin: "Administrator",
    manager: "Manager",
    accountant: "Accountant",
    sales_staff: "Sales Staff",
    inventory_staff: "Inventory Staff",
    staff: "Staff",
  };
  return map[String(roleName || "").toLowerCase()] || String(roleName || "User");
}

export function describeUserAgent(ua) {
  const s = String(ua || "");
  if (!s) return "Browser / API Client";
  let browser = "Browser";
  if (s.includes("Edg/")) browser = "Microsoft Edge";
  else if (s.includes("Chrome/")) browser = "Google Chrome";
  else if (s.includes("Firefox/")) browser = "Mozilla Firefox";
  else if (s.includes("Safari/") && !s.includes("Chrome/")) browser = "Safari";

  let os = "";
  if (s.includes("Windows")) os = "Windows";
  else if (s.includes("Android")) os = "Android";
  else if (s.includes("iPhone") || s.includes("iPad")) os = "iOS";
  else if (s.includes("Mac OS")) os = "macOS";
  else if (s.includes("Linux")) os = "Linux";

  return os ? `${browser} on ${os}` : browser;
}
