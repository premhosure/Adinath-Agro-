import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import AppLayout from "./components/AppLayout";
import { AuthProvider, useAuth } from "./context/AuthContext";
import AcceptInvitePage from "./pages/AcceptInvitePage";
import BillingPage from "./pages/BillingPage";
import BusinessInsightsPage from "./pages/BusinessInsightsPage";
import CustomerStatementPage from "./pages/CustomerStatementPage";
import DashboardPage from "./pages/DashboardPage";
import ExpensesPage from "./pages/ExpensesPage";
import ForgotPasswordPage from "./pages/ForgotPasswordPage";
import InventoryPage from "./pages/InventoryPage";
import LoginPage from "./pages/LoginPage";
import MyAccountPage from "./pages/MyAccountPage";
import OwnerSetupPage from "./pages/OwnerSetupPage";
import PurchasePage from "./pages/PurchasePage";
import ReportsPage from "./pages/ReportsPage";
import SecuritySettingsPage from "./pages/SecuritySettingsPage";
import SettingsPage from "./pages/SettingsPage";
import SupplierStatementPage from "./pages/SupplierStatementPage";
import UserManagementPage from "./pages/UserManagementPage";

function ProtectedRoute({ children }) {
  const { isAuthenticated, loading } = useAuth();
  if (loading) {
    return (
      <div className="empty-state" style={{ paddingTop: 120 }}>
        Loading Adinath Agro Service...
      </div>
    );
  }
  if (!isAuthenticated) {
    return <Navigate to="/login" replace />;
  }
  return children;
}

export default function App() {
  return (
    <AuthProvider>
      <BrowserRouter>
        <Routes>
          <Route path="/setup" element={<OwnerSetupPage />} />
          <Route path="/login" element={<LoginPage />} />
          <Route path="/forgot-password" element={<ForgotPasswordPage />} />
          <Route path="/accept-invite" element={<AcceptInvitePage />} />
          <Route
            element={
              <ProtectedRoute>
                <AppLayout />
              </ProtectedRoute>
            }
          >
            <Route path="/" element={<DashboardPage />} />
            <Route path="/inventory" element={<InventoryPage />} />
            <Route path="/purchase" element={<PurchasePage />} />
            <Route path="/billing" element={<BillingPage />} />
            <Route path="/expenses" element={<ExpensesPage />} />
            <Route path="/insights" element={<BusinessInsightsPage />} />
            <Route path="/reports" element={<ReportsPage />} />
            <Route path="/reports/customer-ledger/:customerId" element={<CustomerStatementPage />} />
            <Route path="/reports/supplier-ledger/:supplierId" element={<SupplierStatementPage />} />
            <Route path="/settings" element={<SettingsPage />} />
            <Route path="/users" element={<UserManagementPage />} />
            <Route path="/account" element={<MyAccountPage />} />
            <Route path="/security" element={<SecuritySettingsPage />} />
          </Route>
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </BrowserRouter>
    </AuthProvider>
  );
}
