import { useCallback, useEffect, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  Edit2,
  History,
  KeyRound,
  LogOut,
  MailPlus,
  RefreshCw,
  Search,
  Shield,
  Users,
  X,
  XCircle,
} from "lucide-react";
import { apiRequest } from "../../api/client";
import { useAuth } from "../../context/AuthContext";
import {
  formatRoleLabel,
  hasAuthPermission,
  normalizeIndianPhoneInput,
} from "../../utils/authHelpers";
import ConfirmDialog from "../ConfirmDialog";
import DataTable from "../DataTable";

export default function UserManagementPanel() {
  const { user: currentUser } = useAuth();
  const actorIsOwner = (currentUser?.roles || []).includes("owner");
  const canInvite = hasAuthPermission(currentUser, "users:invite");
  const canManageUsers = hasAuthPermission(currentUser, "users:manage");
  const canManageRoles = hasAuthPermission(currentUser, "roles:manage");

  const [subTab, setSubTab] = useState("users");
  const [error, setError] = useState("");
  const [successMsg, setSuccessMsg] = useState("");

  // Directory state
  const [search, setSearch] = useState("");
  const [roleFilter, setRoleFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [page, setPage] = useState(1);
  const [users, setUsers] = useState([]);
  const [totalUsers, setTotalUsers] = useState(0);
  const [loadingUsers, setLoadingUsers] = useState(true);

  // Roles & Permissions state
  const [roles, setRoles] = useState([]);
  const [permCatalog, setPermCatalog] = useState([]);
  const [selectedRoleId, setSelectedRoleId] = useState("");
  const [rolePermDraft, setRolePermDraft] = useState(new Set());
  const [savingRolePerms, setSavingRolePerms] = useState(false);

  // Invitations state
  const [invitations, setInvitations] = useState([]);
  const [invStatusFilter, setInvStatusFilter] = useState("");
  const [loadingInvites, setLoadingInvites] = useState(false);
  const [providers, setProviders] = useState({ email_configured: false, sms_configured: false });

  // Modals
  const [inviteOpen, setInviteOpen] = useState(false);
  const [inviteForm, setInviteForm] = useState({
    full_name: "",
    role_name: "sales_staff",
    verification_channel: "EMAIL",
    email: "",
    phone: "",
  });
  const [inviting, setInviting] = useState(false);

  const [editingUser, setEditingUser] = useState(null);
  const [editForm, setEditForm] = useState({
    full_name: "",
    phone: "",
    role_name: "",
    is_active: true,
    unlock_account: false,
  });
  const [savingUser, setSavingUser] = useState(false);

  const [activityUser, setActivityUser] = useState(null);
  const [activityRows, setActivityRows] = useState([]);
  const [loadingActivity, setLoadingActivity] = useState(false);

  const [revokeConfirmUser, setRevokeConfirmUser] = useState(null);
  const [revokingSessions, setRevokingSessions] = useState(false);

  const loadRolesAndPerms = useCallback(async () => {
    try {
      const [rolesRes, permsRes, provRes] = await Promise.all([
        apiRequest("/api/users/roles"),
        apiRequest("/api/users/permissions"),
        apiRequest("/api/auth/providers/status", { auth: false }),
      ]);
      const rList = rolesRes || [];
      setRoles(rList);
      setPermCatalog(permsRes || []);
      if (provRes) setProviders(provRes);
      setSelectedRoleId((prev) => {
        if (prev && rList.some((r) => r.id === prev)) return prev;
        return rList[0]?.id || "";
      });
    } catch (err) {
      setError(err.message || "Unable to load roles and permissions.");
    }
  }, []);

  const loadUsers = useCallback(async () => {
    setLoadingUsers(true);
    try {
      const res = await apiRequest("/api/users", {
        params: {
          search: search.trim() || undefined,
          role: roleFilter || undefined,
          is_active: statusFilter === "" ? undefined : statusFilter === "active",
          page,
          page_size: 20,
        },
      });
      setUsers(res?.items || []);
      setTotalUsers(res?.total || 0);
    } catch (err) {
      setError(err.message || "Unable to load users.");
    } finally {
      setLoadingUsers(false);
    }
  }, [page, roleFilter, search, statusFilter]);

  const loadInvitations = useCallback(async () => {
    setLoadingInvites(true);
    try {
      const res = await apiRequest("/api/users/invitations", {
        params: { status: invStatusFilter || undefined },
      });
      setInvitations(res || []);
    } catch (err) {
      setError(err.message || "Unable to load invitations.");
    } finally {
      setLoadingInvites(false);
    }
  }, [invStatusFilter]);

  useEffect(() => {
    loadRolesAndPerms();
  }, [loadRolesAndPerms]);

  useEffect(() => {
    loadUsers();
  }, [loadUsers]);

  useEffect(() => {
    if (subTab === "invitations") {
      loadInvitations();
    }
  }, [loadInvitations, subTab]);

  useEffect(() => {
    const activeRole = roles.find((r) => r.id === selectedRoleId);
    if (activeRole) {
      setRolePermDraft(new Set(activeRole.permission_keys || []));
    }
  }, [roles, selectedRoleId]);

  function openEditModal(u) {
    setError("");
    setEditingUser(u);
    setEditForm({
      full_name: u.full_name || "",
      phone: u.phone || "",
      role_name: u.roles?.[0] || "staff",
      is_active: Boolean(u.is_active),
      unlock_account: false,
    });
  }

  async function handleSaveUser(e) {
    e.preventDefault();
    if (!editingUser) return;
    setError("");
    setSuccessMsg("");

    let phoneToSend = editForm.phone.trim();
    if (phoneToSend && !(editingUser.roles || []).includes("owner")) {
      const { normalized, error: pErr } = normalizeIndianPhoneInput(phoneToSend);
      if (pErr) {
        setError(pErr);
        return;
      }
      phoneToSend = normalized;
    }

    setSavingUser(true);
    try {
      await apiRequest(`/api/users/${editingUser.id}`, {
        method: "PATCH",
        body: {
          full_name: editForm.full_name.trim(),
          phone: phoneToSend || "",
          is_active: editForm.is_active,
          unlock_account: editForm.unlock_account,
          role_name: (editingUser.roles || []).includes("owner") ? null : editForm.role_name,
        },
      });
      setSuccessMsg(`Updated user account for ${editForm.full_name.trim()}.`);
      setEditingUser(null);
      await Promise.all([loadUsers(), loadRolesAndPerms()]);
    } catch (err) {
      setError(err.message || "Unable to update user.");
    } finally {
      setSavingUser(false);
    }
  }

  async function handleQuickToggleActive(u) {
    setError("");
    setSuccessMsg("");
    try {
      await apiRequest(`/api/users/${u.id}`, {
        method: "PATCH",
        body: { is_active: !u.is_active },
      });
      setSuccessMsg(`${u.is_active ? "Deactivated" : "Reactivated"} user ${u.full_name}.`);
      await loadUsers();
    } catch (err) {
      setError(err.message || "Status update failed.");
    }
  }

  async function handleRevokeSessionsConfirm() {
    if (!revokeConfirmUser) return;
    setRevokingSessions(true);
    setError("");
    setSuccessMsg("");
    try {
      const res = await apiRequest(`/api/users/${revokeConfirmUser.id}/revoke-sessions`, {
        method: "POST",
      });
      setSuccessMsg(`Revoked ${res?.revoked_tokens || 0} active session token(s) for ${revokeConfirmUser.full_name}.`);
      setRevokeConfirmUser(null);
      await loadUsers();
    } catch (err) {
      setError(err.message || "Session revocation failed.");
    } finally {
      setRevokingSessions(false);
    }
  }

  async function openActivityModal(u) {
    setActivityUser(u);
    setActivityRows([]);
    setLoadingActivity(true);
    try {
      const res = await apiRequest(`/api/users/${u.id}/activity`);
      setActivityRows(res || []);
    } catch (err) {
      setError(err.message || "Unable to load user activity.");
    } finally {
      setLoadingActivity(false);
    }
  }

  async function handleCreateInvite(e) {
    e.preventDefault();
    setError("");
    setSuccessMsg("");

    let phoneNormalized = null;
    if (inviteForm.phone.trim()) {
      const { normalized, error: pErr } = normalizeIndianPhoneInput(inviteForm.phone);
      if (pErr) {
        setError(pErr);
        return;
      }
      phoneNormalized = normalized;
    }

    setInviting(true);
    try {
      const created = await apiRequest("/api/users/invitations", {
        method: "POST",
        body: {
          full_name: inviteForm.full_name.trim(),
          role_name: inviteForm.role_name,
          verification_channel: inviteForm.verification_channel,
          email: inviteForm.email.trim() || null,
          phone: phoneNormalized,
        },
      });
      setSuccessMsg(`Invitation sent to ${created.full_name} (${created.role_display_name}).`);
      setInviteOpen(false);
      setInviteForm({
        full_name: "",
        role_name: "sales_staff",
        verification_channel: "EMAIL",
        email: "",
        phone: "",
      });
      setSubTab("invitations");
      await loadInvitations();
    } catch (err) {
      setError(err.message || "Unable to send employee invitation.");
    } finally {
      setInviting(false);
    }
  }

  async function handleResendInvite(inv) {
    setError("");
    setSuccessMsg("");
    try {
      await apiRequest(`/api/users/invitations/${inv.id}/resend`, { method: "POST" });
      setSuccessMsg(`Invitation resent to ${inv.full_name}.`);
      await loadInvitations();
    } catch (err) {
      setError(err.message || "Unable to resend invitation.");
    }
  }

  async function handleRevokeInvite(inv) {
    setError("");
    setSuccessMsg("");
    try {
      await apiRequest(`/api/users/invitations/${inv.id}/revoke`, { method: "POST" });
      setSuccessMsg(`Invitation revoked for ${inv.full_name}.`);
      await loadInvitations();
    } catch (err) {
      setError(err.message || "Unable to revoke invitation.");
    }
  }

  function togglePermissionKey(key) {
    setRolePermDraft((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  }

  async function handleSaveRolePermissions() {
    if (!selectedRoleId) return;
    setSavingRolePerms(true);
    setError("");
    setSuccessMsg("");
    try {
      const updated = await apiRequest(`/api/users/roles/${selectedRoleId}/permissions`, {
        method: "PUT",
        body: { permission_keys: Array.from(rolePermDraft) },
      });
      setRoles((prev) => prev.map((r) => (r.id === updated.id ? updated : r)));
      setSuccessMsg(`Updated and audited permissions for role ${updated.display_name}.`);
    } catch (err) {
      setError(err.message || "Unable to save role permissions.");
    } finally {
      setSavingRolePerms(false);
    }
  }

  const selectedRoleObj = roles.find((r) => r.id === selectedRoleId);
  const permsByModule = permCatalog.reduce((acc, item) => {
    acc[item.module] = acc[item.module] || [];
    acc[item.module].push(item);
    return acc;
  }, {});

  const invitableRoles = roles.filter(
    (r) => r.name !== "owner" && (r.name !== "admin" || actorIsOwner)
  );

  return (
    <div>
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

      <div
        className="card"
        style={{
          padding: "10px 14px",
          marginBottom: 16,
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          flexWrap: "wrap",
          gap: 10,
        }}
      >
        <div className="toolbar-group">
          <button
            type="button"
            className={`btn btn-sm ${subTab === "users" ? "btn-primary" : "btn-secondary"}`}
            onClick={() => setSubTab("users")}
          >
            <Users size={14} /> Users ({totalUsers})
          </button>
          <button
            type="button"
            className={`btn btn-sm ${subTab === "invitations" ? "btn-primary" : "btn-secondary"}`}
            onClick={() => setSubTab("invitations")}
          >
            <MailPlus size={14} /> Employee Invitations
          </button>
          <button
            type="button"
            className={`btn btn-sm ${subTab === "roles" ? "btn-primary" : "btn-secondary"}`}
            onClick={() => setSubTab("roles")}
          >
            <Shield size={14} /> Roles &amp; Permissions
          </button>
        </div>

        {canInvite && (
          <button type="button" className="btn btn-primary btn-sm" onClick={() => setInviteOpen(true)}>
            <MailPlus size={14} /> Invite Employee
          </button>
        )}
      </div>

      {/* USERS DIRECTORY */}
      {subTab === "users" && (
        <div className="card">
          <div className="card-header">
            <h2 className="card-title">User Accounts</h2>
            <button type="button" className="btn btn-secondary btn-sm" onClick={loadUsers} disabled={loadingUsers}>
              <RefreshCw size={14} /> Refresh
            </button>
          </div>

          <div className="filter-bar" style={{ padding: "0 16px 12px" }}>
            <div className="filter-search">
              <div className="input-icon-wrap">
                <Search size={15} className="input-icon-left" />
                <input
                  type="search"
                  className="input input-with-icon"
                  placeholder="Search name, username, email, or mobile..."
                  value={search}
                  onChange={(e) => {
                    setSearch(e.target.value);
                    setPage(1);
                  }}
                />
              </div>
            </div>
            <select
              className="select filter-select"
              value={roleFilter}
              onChange={(e) => {
                setRoleFilter(e.target.value);
                setPage(1);
              }}
            >
              <option value="">All Roles</option>
              {roles.map((r) => (
                <option key={r.id} value={r.name}>
                  {r.display_name}
                </option>
              ))}
            </select>
            <select
              className="select filter-select"
              value={statusFilter}
              onChange={(e) => {
                setStatusFilter(e.target.value);
                setPage(1);
              }}
            >
              <option value="">All Statuses</option>
              <option value="active">Active</option>
              <option value="inactive">Inactive</option>
            </select>
          </div>

          <DataTable
            columns={[
              {
                key: "name",
                label: "User",
                render: (u) => (
                  <div>
                    <strong>{u.full_name}</strong>
                    <div style={{ fontSize: "0.78rem", color: "var(--text-muted)" }}>@{u.username}</div>
                  </div>
                ),
              },
              {
                key: "contact",
                label: "Email & Mobile",
                render: (u) => (
                  <div style={{ fontSize: "0.82rem" }}>
                    <div>
                      {u.email}{" "}
                      <span className={`badge ${u.email_verified ? "badge-success" : "badge-neutral"}`}>
                        {u.email_verified ? "Verified" : "Unverified"}
                      </span>
                    </div>
                    {u.phone && (
                      <div style={{ marginTop: 2 }}>
                        <span className="num">{u.phone}</span>{" "}
                        <span className={`badge ${u.phone_verified ? "badge-success" : "badge-neutral"}`}>
                          {u.phone_verified ? "Verified" : "Unverified"}
                        </span>
                      </div>
                    )}
                  </div>
                ),
              },
              {
                key: "role",
                label: "Role",
                render: (u) => (
                  <div style={{ display: "flex", gap: 4, flexWrap: "wrap" }}>
                    {(u.roles || []).map((rn) => (
                      <span
                        key={rn}
                        className={`badge ${rn === "owner" ? "badge-info" : "badge-neutral"}`}
                      >
                        {formatRoleLabel(rn)}
                      </span>
                    ))}
                  </div>
                ),
              },
              {
                key: "security",
                label: "2FA & Status",
                render: (u) => (
                  <div style={{ display: "flex", gap: 4, flexWrap: "wrap" }}>
                    <span className={`badge ${u.is_active ? "badge-success" : "badge-danger"}`}>
                      {u.is_active ? "Active" : "Inactive"}
                    </span>
                    {u.is_locked && <span className="badge badge-danger">Locked</span>}
                    <span className={`badge ${u.totp_enabled ? "badge-info" : "badge-neutral"}`}>
                      {u.totp_enabled ? "TOTP On" : "TOTP Off"}
                    </span>
                  </div>
                ),
              },
              {
                key: "login",
                label: "Last Login / Sessions",
                render: (u) => (
                  <div style={{ fontSize: "0.8rem" }}>
                    <div>{u.last_login_at ? new Date(u.last_login_at).toLocaleString() : "Never"}</div>
                    <div style={{ color: "var(--text-muted)" }}>
                      Active sessions: <strong>{u.active_sessions_count}</strong>
                    </div>
                  </div>
                ),
              },
              {
                key: "actions",
                label: "Actions",
                cellClassName: "table-actions-cell",
                render: (u) => {
                  const targetIsOwner = (u.roles || []).includes("owner");
                  const blocked = targetIsOwner && !actorIsOwner;
                  return (
                    <div className="toolbar-group">
                      {canManageUsers && !blocked && (
                        <>
                          <button type="button" className="btn btn-secondary btn-sm" onClick={() => openEditModal(u)}>
                            <Edit2 size={13} /> Edit
                          </button>
                          {!targetIsOwner && (
                            <button
                              type="button"
                              className="btn btn-secondary btn-sm"
                              onClick={() => handleQuickToggleActive(u)}
                            >
                              {u.is_active ? "Deactivate" : "Reactivate"}
                            </button>
                          )}
                          <button
                            type="button"
                            className="btn btn-secondary btn-sm"
                            onClick={() => setRevokeConfirmUser(u)}
                          >
                            <LogOut size={13} /> Revoke Sessions
                          </button>
                        </>
                      )}
                      <button type="button" className="btn btn-secondary btn-sm" onClick={() => openActivityModal(u)}>
                        <History size={13} /> Activity
                      </button>
                    </div>
                  );
                },
              },
            ]}
            rows={users}
            rowKey={(u) => u.id}
            loading={loadingUsers}
            pagination={{ page, pageSize: 20, total: totalUsers, onPageChange: setPage }}
            emptyMessage="No users match the selected filters."
          />
        </div>
      )}

      {/* INVITATIONS */}
      {subTab === "invitations" && (
        <div className="card">
          <div className="card-header">
            <h2 className="card-title">Employee Invitations (Owner / Admin Controlled)</h2>
            <div className="toolbar-group">
              <select
                className="select filter-select"
                value={invStatusFilter}
                onChange={(e) => setInvStatusFilter(e.target.value)}
              >
                <option value="">All Statuses</option>
                <option value="PENDING">Pending</option>
                <option value="ACCEPTED">Accepted</option>
                <option value="EXPIRED">Expired</option>
                <option value="REVOKED">Revoked</option>
              </select>
              <button type="button" className="btn btn-secondary btn-sm" onClick={loadInvitations} disabled={loadingInvites}>
                <RefreshCw size={14} /> Refresh
              </button>
            </div>
          </div>

          <DataTable
            columns={[
              {
                key: "name",
                label: "Invited Employee",
                render: (inv) => (
                  <div>
                    <strong>{inv.full_name}</strong>
                    <div style={{ fontSize: "0.78rem", color: "var(--text-muted)" }}>
                      {inv.email || inv.phone}
                    </div>
                  </div>
                ),
              },
              { key: "role", label: "Role", render: (inv) => <span className="badge badge-info">{inv.role_display_name}</span> },
              { key: "chan", label: "Channel", render: (inv) => inv.verification_channel },
              {
                key: "status",
                label: "Status",
                render: (inv) => {
                  const cls =
                    inv.status === "ACCEPTED"
                      ? "badge-success"
                      : inv.status === "PENDING"
                      ? "badge-warn"
                      : "badge-danger";
                  return <span className={`badge ${cls}`}>{inv.status}</span>;
                },
              },
              {
                key: "exp",
                label: "Expires / Resents",
                render: (inv) => (
                  <div style={{ fontSize: "0.8rem" }}>
                    <div>{new Date(inv.expires_at).toLocaleString()}</div>
                    <div style={{ color: "var(--text-muted)" }}>Resent: {inv.resent_count}x</div>
                  </div>
                ),
              },
              { key: "by", label: "Invited By", render: (inv) => inv.invited_by_name || "—" },
              ...(canInvite
                ? [
                    {
                      key: "actions",
                      label: "Actions",
                      render: (inv) => (
                        <div className="toolbar-group">
                          {(inv.status === "PENDING" || inv.status === "EXPIRED") && (
                            <button type="button" className="btn btn-secondary btn-sm" onClick={() => handleResendInvite(inv)}>
                              <RefreshCw size={13} /> Resend
                            </button>
                          )}
                          {inv.status === "PENDING" && (
                            <button type="button" className="btn btn-secondary btn-sm" onClick={() => handleRevokeInvite(inv)}>
                              <XCircle size={13} /> Revoke
                            </button>
                          )}
                        </div>
                      ),
                    },
                  ]
                : []),
            ]}
            rows={invitations}
            rowKey={(inv) => inv.id}
            loading={loadingInvites}
            emptyMessage="No employee invitations issued yet."
          />
        </div>
      )}

      {/* ROLES & PERMISSIONS */}
      {subTab === "roles" && (
        <div className="card">
          <div className="card-header">
            <h2 className="card-title">Configurable Roles &amp; Permissions</h2>
            {canManageRoles && selectedRoleObj?.is_editable && (
              <button
                type="button"
                className="btn btn-primary btn-sm"
                disabled={savingRolePerms}
                onClick={handleSaveRolePermissions}
              >
                <KeyRound size={14} /> {savingRolePerms ? "Saving..." : `Save ${selectedRoleObj.display_name} Permissions`}
              </button>
            )}
          </div>

          <div className="card-body" style={{ display: "grid", gap: 16 }}>
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
              {roles.map((r) => (
                <button
                  key={r.id}
                  type="button"
                  className={`btn btn-sm ${r.id === selectedRoleId ? "btn-primary" : "btn-secondary"}`}
                  onClick={() => setSelectedRoleId(r.id)}
                >
                  {r.display_name} ({r.user_count})
                </button>
              ))}
            </div>

            {selectedRoleObj && (
              <div>
                <div
                  style={{
                    background: "var(--bg-subtle)",
                    border: "1px solid var(--border-subtle)",
                    borderRadius: 6,
                    padding: "10px 14px",
                    marginBottom: 14,
                    fontSize: "0.86rem",
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    flexWrap: "wrap",
                    gap: 8,
                  }}
                >
                  <div>
                    <strong>{selectedRoleObj.display_name}</strong> — {selectedRoleObj.description}
                  </div>
                  <span className={`badge ${selectedRoleObj.is_editable ? "badge-info" : "badge-neutral"}`}>
                    {selectedRoleObj.name === "owner"
                      ? "Owner Full Access (Immutable)"
                      : selectedRoleObj.is_editable
                      ? "Editable by Policy"
                      : "Owner Only Editable"}
                  </span>
                </div>

                <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))", gap: 12 }}>
                  {Object.entries(permsByModule).map(([modName, items]) => (
                    <div
                      key={modName}
                      style={{
                        border: "1px solid var(--border-subtle)",
                        borderRadius: 8,
                        padding: 12,
                        background: "var(--bg-surface)",
                      }}
                    >
                      <div
                        style={{
                          fontWeight: 700,
                          fontSize: "0.82rem",
                          textTransform: "uppercase",
                          color: "var(--bg-topbar)",
                          marginBottom: 8,
                          borderBottom: "1px solid var(--border-subtle)",
                          paddingBottom: 4,
                        }}
                      >
                        {modName.replace("_", " ")}
                      </div>
                      <div style={{ display: "grid", gap: 6 }}>
                        {items.map((p) => {
                          const checked = rolePermDraft.has(p.permission_key);
                          const editable = canManageRoles && selectedRoleObj.is_editable;
                          return (
                            <label
                              key={p.id}
                              style={{
                                display: "flex",
                                alignItems: "flex-start",
                                gap: 8,
                                fontSize: "0.82rem",
                                cursor: editable ? "pointer" : "default",
                              }}
                            >
                              <input
                                type="checkbox"
                                checked={checked}
                                disabled={!editable}
                                onChange={() => togglePermissionKey(p.permission_key)}
                                style={{ marginTop: 2 }}
                              />
                              <span>
                                <strong>{p.action}</strong>
                                {p.description ? ` — ${p.description}` : ""}
                              </span>
                            </label>
                          );
                        })}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {/* INVITE EMPLOYEE MODAL */}
      {inviteOpen && (
        <div className="modal-backdrop" role="dialog" aria-modal="true">
          <div className="modal-panel" style={{ maxWidth: 520 }}>
            <div className="modal-header">
              <h3>Invite Employee</h3>
              <button type="button" className="btn btn-secondary btn-sm" onClick={() => setInviteOpen(false)}>
                <X size={16} />
              </button>
            </div>
            <form onSubmit={handleCreateInvite}>
              <div className="modal-body">
                {((inviteForm.verification_channel === "EMAIL" && !providers.email_configured) ||
                  (inviteForm.verification_channel === "SMS" && !providers.sms_configured)) && (
                  <div
                    className="alert"
                    style={{
                      background: "var(--warn-bg)",
                      color: "var(--warn-text)",
                      border: "1px solid #fcd34d",
                      fontSize: "0.82rem",
                    }}
                  >
                    The selected {inviteForm.verification_channel} provider is not configured in backend .env yet. Sending will fail rather than fake delivery until configured.
                  </div>
                )}

                <div className="field">
                  <label>Employee Full Name *</label>
                  <input
                    className="input"
                    value={inviteForm.full_name}
                    onChange={(e) => setInviteForm((f) => ({ ...f, full_name: e.target.value }))}
                    placeholder="e.g. Suresh Kulkarni"
                    required
                  />
                </div>

                <div className="form-grid-2">
                  <div className="field">
                    <label>Assigned Role *</label>
                    <select
                      className="select"
                      value={inviteForm.role_name}
                      onChange={(e) => setInviteForm((f) => ({ ...f, role_name: e.target.value }))}
                    >
                      {invitableRoles.map((r) => (
                        <option key={r.id} value={r.name}>
                          {r.display_name}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div className="field">
                    <label>Verification Channel *</label>
                    <select
                      className="select"
                      value={inviteForm.verification_channel}
                      onChange={(e) => setInviteForm((f) => ({ ...f, verification_channel: e.target.value }))}
                    >
                      <option value="EMAIL">Email Link &amp; OTP</option>
                      <option value="SMS">Mobile SMS OTP</option>
                    </select>
                  </div>
                </div>

                <div className="field">
                  <label>Email Address {inviteForm.verification_channel === "EMAIL" ? "*" : "(optional)"}</label>
                  <input
                    type="email"
                    className="input"
                    value={inviteForm.email}
                    onChange={(e) => setInviteForm((f) => ({ ...f, email: e.target.value }))}
                    placeholder="employee@adinathagro.com"
                    required={inviteForm.verification_channel === "EMAIL"}
                  />
                </div>

                <div className="field">
                  <label>Indian Mobile Number (+91) {inviteForm.verification_channel === "SMS" ? "*" : "(optional)"}</label>
                  <input
                    className="input num"
                    value={inviteForm.phone}
                    onChange={(e) => setInviteForm((f) => ({ ...f, phone: e.target.value }))}
                    placeholder="+919876543210"
                    required={inviteForm.verification_channel === "SMS"}
                  />
                </div>
              </div>
              <div className="modal-footer">
                <button type="button" className="btn btn-secondary" onClick={() => setInviteOpen(false)}>
                  Cancel
                </button>
                <button type="submit" className="btn btn-primary" disabled={inviting}>
                  {inviting ? "Sending Invitation..." : "Send Invitation"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* EDIT USER MODAL */}
      {editingUser && (
        <div className="modal-backdrop" role="dialog" aria-modal="true">
          <div className="modal-panel" style={{ maxWidth: 480 }}>
            <div className="modal-header">
              <h3>Edit User — {editingUser.full_name}</h3>
              <button type="button" className="btn btn-secondary btn-sm" onClick={() => setEditingUser(null)}>
                <X size={16} />
              </button>
            </div>
            <form onSubmit={handleSaveUser}>
              <div className="modal-body">
                <div className="field">
                  <label>Full Name *</label>
                  <input
                    className="input"
                    value={editForm.full_name}
                    onChange={(e) => setEditForm((f) => ({ ...f, full_name: e.target.value }))}
                    required
                  />
                </div>
                <div className="field">
                  <label>Mobile Number</label>
                  <input
                    className="input num"
                    value={editForm.phone}
                    onChange={(e) => setEditForm((f) => ({ ...f, phone: e.target.value }))}
                    placeholder="+919876543210"
                  />
                </div>
                {!(editingUser.roles || []).includes("owner") && (
                  <div className="field">
                    <label>Assigned Role *</label>
                    <select
                      className="select"
                      value={editForm.role_name}
                      onChange={(e) => setEditForm((f) => ({ ...f, role_name: e.target.value }))}
                    >
                      {invitableRoles.map((r) => (
                        <option key={r.id} value={r.name}>
                          {r.display_name}
                        </option>
                      ))}
                    </select>
                  </div>
                )}
                <div style={{ display: "grid", gap: 8, fontSize: "0.86rem" }}>
                  <label style={{ display: "flex", alignItems: "center", gap: 8 }}>
                    <input
                      type="checkbox"
                      checked={editForm.is_active}
                      disabled={(editingUser.roles || []).includes("owner")}
                      onChange={(e) => setEditForm((f) => ({ ...f, is_active: e.target.checked }))}
                    />
                    Account Active
                  </label>
                  {editingUser.is_locked && (
                    <label style={{ display: "flex", alignItems: "center", gap: 8 }}>
                      <input
                        type="checkbox"
                        checked={editForm.unlock_account}
                        onChange={(e) => setEditForm((f) => ({ ...f, unlock_account: e.target.checked }))}
                      />
                      Clear Lockout &amp; Failed Attempts
                    </label>
                  )}
                </div>
              </div>
              <div className="modal-footer">
                <button type="button" className="btn btn-secondary" onClick={() => setEditingUser(null)}>
                  Cancel
                </button>
                <button type="submit" className="btn btn-primary" disabled={savingUser}>
                  {savingUser ? "Saving..." : "Save Changes"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* USER ACTIVITY MODAL */}
      {activityUser && (
        <div className="modal-backdrop" role="dialog" aria-modal="true">
          <div className="modal-panel" style={{ maxWidth: 740 }}>
            <div className="modal-header">
              <h3>Security &amp; Activity Log — {activityUser.full_name}</h3>
              <button type="button" className="btn btn-secondary btn-sm" onClick={() => setActivityUser(null)}>
                <X size={16} />
              </button>
            </div>
            <div className="modal-body">
              <DataTable
                columns={[
                  {
                    key: "ts",
                    label: "Timestamp",
                    cellClassName: "num",
                    render: (a) => new Date(a.created_at).toLocaleString(),
                  },
                  { key: "act", label: "Event", render: (a) => <span className="badge badge-info">{a.action}</span> },
                  { key: "ip", label: "IP Address", cellClassName: "num", render: (a) => a.ip_address || "—" },
                  {
                    key: "det",
                    label: "Details",
                    render: (a) => (
                      <code style={{ fontSize: "0.75rem" }}>
                        {a.after_data ? JSON.stringify(a.after_data) : "—"}
                      </code>
                    ),
                  },
                ]}
                rows={activityRows}
                rowKey={(a) => a.id}
                loading={loadingActivity}
                emptyMessage="No security or audit events recorded yet."
              />
            </div>
            <div className="modal-footer">
              <button type="button" className="btn btn-secondary" onClick={() => setActivityUser(null)}>
                Close
              </button>
            </div>
          </div>
        </div>
      )}

      <ConfirmDialog
        isOpen={Boolean(revokeConfirmUser)}
        title={`Revoke All Sessions — ${revokeConfirmUser?.full_name}?`}
        message="This immediately invalidates all active login sessions and refresh tokens for this user across all devices."
        confirmLabel="Revoke All Sessions"
        confirmVariant="danger"
        busy={revokingSessions}
        onCancel={() => setRevokeConfirmUser(null)}
        onConfirm={handleRevokeSessionsConfirm}
      />
    </div>
  );
}
