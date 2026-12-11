import { useNavigate } from "react-router-dom";
import { Shield } from "lucide-react";
import UserManagementPanel from "../components/users/UserManagementPanel";
import { useAuth } from "../context/AuthContext";
import { hasAuthPermission } from "../utils/authHelpers";

export default function UserManagementPage() {
  const { user } = useAuth();
  const navigate = useNavigate();
  const canView = hasAuthPermission(user, "users:view");

  return (
    <>
      <div className="page-header-row">
        <div>
          <h1 className="page-title">User Management</h1>
          <div className="page-breadcrumb">Adinath Agro Service / Administration / Users &amp; Roles</div>
          <p className="page-subtitle">
            Owner-controlled employee onboarding, role assignments, session revocation, and configurable RBAC permissions
          </p>
        </div>

        <button type="button" className="btn btn-secondary" onClick={() => navigate("/security")}>
          <Shield size={15} /> My Security Settings
        </button>
      </div>

      {!canView ? (
        <div className="card">
          <div className="empty-state">
            You do not have permission to view User Management.
          </div>
        </div>
      ) : (
        <UserManagementPanel />
      )}
    </>
  );
}
