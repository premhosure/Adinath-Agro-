import { useEffect, useRef, useState } from "react";
import { NavLink, Outlet, useNavigate } from "react-router-dom";
import {
  BarChart2,
  ChevronDown,
  Coins,
  FileSpreadsheet,
  FileText,
  Home,
  LogOut,
  Package,
  Settings,
  Shield,
  ShoppingCart,
  UserCircle2,
  Users,
} from "lucide-react";
import { useAuth } from "../context/AuthContext";
import { formatRoleLabel, hasAuthPermission } from "../utils/authHelpers";
import { formatTodayLabel } from "../utils/formatters";

const SIDEBAR_ITEMS = [
  { to: "/", label: "Dashboard", icon: Home, end: true },
  { to: "/inventory", label: "Inventory", icon: Package },
  { to: "/purchase", label: "Purchase", icon: ShoppingCart },
  { to: "/billing", label: "Billing", icon: FileText },
  { to: "/expenses", label: "Expenses", icon: Coins },
  { to: "/insights", label: "Business Insights", icon: BarChart2 },
  { to: "/reports", label: "Reports", icon: FileSpreadsheet },
  { to: "/settings", label: "Settings", icon: Settings },
];

export default function AppLayout() {
  const { user, logout } = useAuth();
  const navigate = useNavigate();
  const [menuOpen, setMenuOpen] = useState(false);
  const menuRef = useRef(null);

  useEffect(() => {
    function handleOutsideClick(event) {
      if (menuRef.current && !menuRef.current.contains(event.target)) {
        setMenuOpen(false);
      }
    }
    document.addEventListener("mousedown", handleOutsideClick);
    return () => document.removeEventListener("mousedown", handleOutsideClick);
  }, []);

  async function handleLogout() {
    setMenuOpen(false);
    await logout();
    navigate("/login", { replace: true });
  }

  const primaryRole = user?.roles?.[0] || "staff";
  const primaryRoleLabel = formatRoleLabel(primaryRole);
  const canViewUsers = hasAuthPermission(user, "users:view");

  function navigateFromMenu(path) {
    setMenuOpen(false);
    navigate(path);
  }

  return (
    <div className="erp-shell">
      <header className="erp-topbar">
        <div className="topbar-left">
          <span className="topbar-logo-badge">
            <img src="/adinath-logo.webp" alt="Adinath Agro Service" />
          </span>
          <div>
            <div className="topbar-brand-name">ADINATH AGRO SERVICE</div>
            <div className="topbar-brand-sub">Agricultural Products Shop Management</div>
          </div>
          <span className="topbar-divider" />
        </div>

        <div className="topbar-right">
          <span className="topbar-date">{formatTodayLabel()}</span>
          <span className="topbar-divider" />

          <div className="user-menu-wrap" ref={menuRef}>
            <button
              type="button"
              className="user-menu-btn"
              onClick={() => setMenuOpen((o) => !o)}
              aria-expanded={menuOpen}
            >
              <UserCircle2 size={20} />
              <span>{user?.full_name || "User"}</span>
              <span className="topbar-role-pill">{primaryRoleLabel}</span>
              <ChevronDown size={15} />
            </button>

            {menuOpen && (
              <div className="user-menu-dropdown">
                <div className="user-menu-meta">
                  <div style={{ fontWeight: 600, fontSize: "0.86rem" }}>
                    {user?.full_name}
                  </div>
                  <div className="user-menu-role">{primaryRoleLabel}</div>
                </div>
                <button
                  type="button"
                  className="user-menu-link"
                  onClick={() => navigateFromMenu("/account")}
                >
                  <UserCircle2 size={15} />
                  My Account
                </button>
                <button
                  type="button"
                  className="user-menu-link"
                  onClick={() => navigateFromMenu("/security")}
                >
                  <Shield size={15} />
                  Security Settings
                </button>
                {canViewUsers && (
                  <button
                    type="button"
                    className="user-menu-link"
                    onClick={() => navigateFromMenu("/users")}
                  >
                    <Users size={15} />
                    User Management
                  </button>
                )}
                <button
                  type="button"
                  className="user-menu-item"
                  onClick={handleLogout}
                >
                  <LogOut size={15} />
                  Sign out
                </button>
              </div>
            )}
          </div>
        </div>
      </header>

      <div className="erp-body">
        <aside className="erp-sidebar">
          {SIDEBAR_ITEMS.map((item) => {
            const Icon = item.icon;
            return (
              <NavLink
                key={item.to}
                to={item.to}
                end={Boolean(item.end)}
                className={({ isActive }) => `nav-item${isActive ? " active" : ""}`}
              >
                <Icon size={17} />
                <span>{item.label}</span>
              </NavLink>
            );
          })}
        </aside>

        <main className="erp-main">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
