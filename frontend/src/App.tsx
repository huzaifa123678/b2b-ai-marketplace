import { Suspense } from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { LoadingSpinner } from "./components/LoadingSpinner";
import { ProtectedRoute } from "./components/ProtectedRoute";
import { createLazyRoute, RouteErrorBoundary } from "./components/RouteErrorBoundary";
import { AuthProvider } from "./context/AuthContext";
import { AdminDashboardPage } from "./pages/AdminDashboardPage";
import { BuyerDashboardPage } from "./pages/BuyerDashboardPage";
import { BuyerRfqsPage } from "./pages/BuyerRfqsPage";
import { LandingPage } from "./pages/LandingPage";
import { LoginPage } from "./pages/LoginPage";
import { MarketplaceCatalogPage } from "./pages/MarketplaceCatalogPage";
import { ProductDetailPage } from "./pages/ProductDetailPage";
import { ProfilePage } from "./pages/ProfilePage";
import { RegisterBuyerPage } from "./pages/RegisterBuyerPage";
import { RegisterSupplierPage } from "./pages/RegisterSupplierPage";
import { SupplierDashboardPage } from "./pages/SupplierDashboardPage";
import { SupplierInventoryPage } from "./pages/SupplierInventoryPage";
import { SupplierProductsPage } from "./pages/SupplierProductsPage";
import { SupplierQuotationsPage } from "./pages/SupplierQuotationsPage";
import { SupplierRfqsPage } from "./pages/SupplierRfqsPage";
import { SupplierStorefrontPage } from "./pages/SupplierStorefrontPage";
import { UnauthorizedPage } from "./pages/UnauthorizedPage";

// Workflow screens load only after their route and role guard are selected.
const AdminCatalogPage = createLazyRoute(() => import("./pages/AdminCatalogPage").then((module) => ({ default: module.AdminCatalogPage })));
const BuyerOrdersPage = createLazyRoute(() => import("./pages/BuyerOrdersPage").then((module) => ({ default: module.BuyerOrdersPage })));
const BuyerQuotationsPage = createLazyRoute(() => import("./pages/BuyerQuotationsPage").then((module) => ({ default: module.BuyerQuotationsPage })));
const SupplierOrdersPage = createLazyRoute(() => import("./pages/SupplierOrdersPage").then((module) => ({ default: module.SupplierOrdersPage })));
const SupplierProductFormPage = createLazyRoute(() => import("./pages/SupplierProductFormPage").then((module) => ({ default: module.SupplierProductFormPage })));

export function AppRoutes() {
  const routes = (
    <Routes>
      <Route path="/" element={<LandingPage />} />
      <Route path="/login" element={<LoginPage />} />
      <Route path="/register/buyer" element={<RegisterBuyerPage />} />
      <Route path="/register/supplier" element={<RegisterSupplierPage />} />
      <Route path="/unauthorized" element={<UnauthorizedPage />} />

      {/* Buyer Routes */}
      <Route
        path="/buyer/dashboard"
        element={
          <ProtectedRoute allowedRoles={["BUYER"]}>
            <BuyerDashboardPage />
          </ProtectedRoute>
        }
      />
      <Route
        path="/buyer/rfqs"
        element={
          <ProtectedRoute allowedRoles={["BUYER"]}>
            <BuyerRfqsPage />
          </ProtectedRoute>
        }
      />
      <Route
        path="/buyer/quotations"
        element={
          <ProtectedRoute allowedRoles={["BUYER"]}>
            <BuyerQuotationsPage />
          </ProtectedRoute>
        }
      />
      <Route
        path="/buyer/orders"
        element={
          <ProtectedRoute allowedRoles={["BUYER"]}>
            <BuyerOrdersPage />
          </ProtectedRoute>
        }
      />
      <Route
        path="/buyer/orders/:orderId"
        element={
          <ProtectedRoute allowedRoles={["BUYER"]}>
            <BuyerOrdersPage />
          </ProtectedRoute>
        }
      />
      <Route
        path="/marketplace"
        element={
          <ProtectedRoute allowedRoles={["BUYER", "SUPPLIER", "ADMIN"]}>
            <MarketplaceCatalogPage />
          </ProtectedRoute>
        }
      />
      <Route
        path="/marketplace/products/:productId"
        element={
          <ProtectedRoute allowedRoles={["BUYER", "SUPPLIER", "ADMIN"]}>
            <ProductDetailPage />
          </ProtectedRoute>
        }
      />
      <Route
        path="/marketplace/suppliers/:supplierId"
        element={
          <ProtectedRoute allowedRoles={["BUYER", "SUPPLIER", "ADMIN"]}>
            <SupplierStorefrontPage />
          </ProtectedRoute>
        }
      />

      {/* Supplier Routes */}
      <Route
        path="/supplier/dashboard"
        element={
          <ProtectedRoute allowedRoles={["SUPPLIER"]}>
            <SupplierDashboardPage />
          </ProtectedRoute>
        }
      />
      <Route
        path="/supplier/products"
        element={
          <ProtectedRoute allowedRoles={["SUPPLIER"]}>
            <SupplierProductsPage />
          </ProtectedRoute>
        }
      />
      <Route
        path="/supplier/products/new"
        element={
          <ProtectedRoute allowedRoles={["SUPPLIER"]}>
            <SupplierProductFormPage />
          </ProtectedRoute>
        }
      />
      <Route
        path="/supplier/products/:productId/edit"
        element={
          <ProtectedRoute allowedRoles={["SUPPLIER"]}>
            <SupplierProductFormPage />
          </ProtectedRoute>
        }
      />
      <Route
        path="/supplier/inventory"
        element={
          <ProtectedRoute allowedRoles={["SUPPLIER"]}>
            <SupplierInventoryPage />
          </ProtectedRoute>
        }
      />
      <Route
        path="/supplier/rfqs"
        element={
          <ProtectedRoute allowedRoles={["SUPPLIER"]}>
            <SupplierRfqsPage />
          </ProtectedRoute>
        }
      />
      <Route
        path="/supplier/quotations"
        element={
          <ProtectedRoute allowedRoles={["SUPPLIER"]}>
            <SupplierQuotationsPage />
          </ProtectedRoute>
        }
      />
      <Route
        path="/supplier/orders"
        element={
          <ProtectedRoute allowedRoles={["SUPPLIER"]}>
            <SupplierOrdersPage />
          </ProtectedRoute>
        }
      />
      <Route
        path="/supplier/orders/:orderId"
        element={
          <ProtectedRoute allowedRoles={["SUPPLIER"]}>
            <SupplierOrdersPage />
          </ProtectedRoute>
        }
      />

      {/* Admin Routes */}
      <Route
        path="/admin/dashboard"
        element={
          <ProtectedRoute allowedRoles={["ADMIN"]}>
            <AdminDashboardPage />
          </ProtectedRoute>
        }
      />
      <Route
        path="/admin/catalog"
        element={
          <ProtectedRoute allowedRoles={["ADMIN"]}>
            <AdminCatalogPage />
          </ProtectedRoute>
        }
      />

      {/* Shared Profile Route */}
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
  return (
    <RouteErrorBoundary>
      <Suspense fallback={<LoadingSpinner label="Loading workspace..." />}>
        {routes}
      </Suspense>
    </RouteErrorBoundary>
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
