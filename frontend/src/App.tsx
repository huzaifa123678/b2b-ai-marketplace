import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { ProtectedRoute } from "./components/ProtectedRoute";
import { AuthProvider } from "./context/AuthContext";
import { AdminDashboardPage } from "./pages/AdminDashboardPage";
import { BuyerDashboardPage } from "./pages/BuyerDashboardPage";
import { LandingPage } from "./pages/LandingPage";
import { LoginPage } from "./pages/LoginPage";
import { ProfilePage } from "./pages/ProfilePage";
import { RegisterBuyerPage } from "./pages/RegisterBuyerPage";
import { RegisterSupplierPage } from "./pages/RegisterSupplierPage";
import { SupplierDashboardPage } from "./pages/SupplierDashboardPage";
import { UnauthorizedPage } from "./pages/UnauthorizedPage";

export function AppRoutes() {
  return (
    <Routes>
      <Route path="/" element={<LandingPage />} />
      <Route path="/login" element={<LoginPage />} />
      <Route path="/register/buyer" element={<RegisterBuyerPage />} />
      <Route path="/register/supplier" element={<RegisterSupplierPage />} />
      <Route path="/unauthorized" element={<UnauthorizedPage />} />

      <Route
        path="/buyer/dashboard"
        element={
          <ProtectedRoute allowedRoles={["BUYER"]}>
            <BuyerDashboardPage />
          </ProtectedRoute>
        }
      />
      <Route
        path="/supplier/dashboard"
        element={
          <ProtectedRoute allowedRoles={["SUPPLIER"]}>
            <SupplierDashboardPage />
          </ProtectedRoute>
        }
      />
      <Route
        path="/admin/dashboard"
        element={
          <ProtectedRoute allowedRoles={["ADMIN"]}>
            <AdminDashboardPage />
          </ProtectedRoute>
        }
      />
      <Route
        path="/profile"
        element={
          <ProtectedRoute allowedRoles={["BUYER", "SUPPLIER"]}>
            <ProfilePage />
          </ProtectedRoute>
        }
      />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}

export default function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <AppRoutes />
      </AuthProvider>
    </BrowserRouter>
  );
}
