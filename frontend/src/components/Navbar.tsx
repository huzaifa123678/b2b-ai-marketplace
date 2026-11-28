import { useId, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Building2, LogOut, Menu, UserCircle2, X } from "lucide-react";
import { getDashboardPathForRole, useAuth } from "../context/AuthContext";

export function Navbar() {
  const { user, isAuthenticated, logout } = useAuth();
  const navigate = useNavigate();
  const [mobileOpen, setMobileOpen] = useState(false);
  const [loggingOut, setLoggingOut] = useState(false);
  const mobileMenuId = useId();
  const mobileToggle = useRef<HTMLButtonElement>(null);

  const handleLogout = async () => {
    setLoggingOut(true);
    try {
      await logout();
      navigate("/login");
    } finally {
      setLoggingOut(false);
      setMobileOpen(false);
    }
  };

  return (
    <header
      className="sticky top-0 z-30 border-b border-slate-200 bg-white/95 backdrop-blur"
      onKeyDown={(event) => {
        if (event.key === "Escape" && mobileOpen) {
          event.preventDefault();
          setMobileOpen(false);
          mobileToggle.current?.focus();
        }
      }}
    >
      <div className="mx-auto flex h-16 max-w-7xl items-center justify-between px-4 sm:px-6 lg:px-8">
        <Link
          to="/"
          className="flex items-center gap-2.5 text-slate-900 hover:opacity-90"
        >
          <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-brand-700 text-white shadow-sm">
            <Building2 className="h-5 w-5" aria-hidden="true" />
          </div>
          <div>
            <span className="block text-base font-bold tracking-tight">
              NexusB2B
            </span>
            <span className="block text-[11px] font-medium uppercase tracking-wider text-brand-700">
              AI Supplier Marketplace
            </span>
          </div>
        </Link>

        <nav className="hidden items-center gap-3 xl:flex" aria-label="Main navigation">
          {!isAuthenticated ? (
            <>
              <Link
                to="/login"
                className="rounded-lg px-3.5 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100"
              >
                Sign In
              </Link>
              <Link
                to="/register/buyer"
                className="rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm font-medium text-slate-800 hover:bg-slate-50"
              >
                Buyer Sign Up
              </Link>
              <Link
                to="/register/supplier"
                className="rounded-lg bg-brand-700 px-4 py-2 text-sm font-medium text-white shadow-sm hover:bg-brand-800"
              >
                Become a Supplier
              </Link>
            </>
          ) : (
            user && (
              <>
                <Link
                  to={getDashboardPathForRole(user.role)}
                  className="rounded-lg px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100"
                >
                  Dashboard
                </Link>
                {user.role === "BUYER" && (
                  <>
                    <Link
                      to="/marketplace"
                      className="rounded-lg px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100"
                    >
                      Marketplace
                    </Link>
                    <Link
                      to="/buyer/rfqs"
                      className="rounded-lg px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100"
                    >
                      RFQs
                    </Link>
                    <Link
                      to="/buyer/quotations"
                      className="rounded-lg px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100"
                    >
                      Quotations
                    </Link>
                    <Link
                      to="/buyer/orders"
                      className="rounded-lg px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100"
                    >
                      Orders
                    </Link>
                  </>
                )}
                {user.role === "SUPPLIER" && (
                  <>
                    <Link
                      to="/supplier/products"
                      className="rounded-lg px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100"
                    >
                      Products
                    </Link>
                    <Link
                      to="/supplier/inventory"
                      className="rounded-lg px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100"
                    >
                      Inventory
                    </Link>
                    <Link
                      to="/supplier/rfqs"
                      className="rounded-lg px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100"
                    >
                      RFQs
                    </Link>
                    <Link
                      to="/supplier/quotations"
                      className="rounded-lg px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100"
                    >
                      Quotations
                    </Link>
                    <Link
                      to="/supplier/orders"
                      className="rounded-lg px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100"
                    >
                      Orders
                    </Link>
                  </>
                )}
                {user.role === "ADMIN" && (
                  <Link
                    to="/admin/catalog"
                    className="rounded-lg px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100"
                  >
                    Catalog &amp; Categories
                  </Link>
                )}
                {user.role !== "ADMIN" && (
                  <Link
                    to="/profile"
                    className="flex items-center gap-1.5 rounded-lg px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100"
                  >
                    <UserCircle2 className="h-4 w-4" aria-hidden="true" />
                    Profile
                  </Link>
                )}
                <div className="mx-1 h-5 w-px bg-slate-200" />
                <span className="rounded-full bg-brand-50 px-2.5 py-1 text-xs font-semibold text-brand-800">
                  {user.role}
                </span>
                <span className="max-w-[160px] truncate text-sm text-slate-600">
                  {user.full_name}
                </span>
                <button
                  type="button"
                  onClick={handleLogout}
                  disabled={loggingOut}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50"
                >
                  <LogOut className="h-4 w-4" aria-hidden="true" />
                  {loggingOut ? "Signing out..." : "Logout"}
                </button>
              </>
            )
          )}
        </nav>

        <button
          ref={mobileToggle}
          type="button"
          className="inline-flex items-center justify-center rounded-lg p-2 text-slate-600 hover:bg-slate-100 xl:hidden"
          onClick={() => setMobileOpen((prev) => !prev)}
          aria-label="Toggle navigation menu"
          aria-expanded={mobileOpen}
          aria-controls={mobileMenuId}
        >
          {mobileOpen ? <X className="h-5 w-5" /> : <Menu className="h-5 w-5" />}
        </button>
      </div>

      <nav
        id={mobileMenuId}
        hidden={!mobileOpen}
        aria-label="Mobile navigation"
        className="max-h-[calc(100dvh-4rem)] overflow-y-auto border-t border-slate-200 bg-white px-4 py-3 xl:hidden"
      >
          <div className="flex flex-col gap-2">
            {!isAuthenticated ? (
              <>
                <Link
                  to="/login"
                  onClick={() => setMobileOpen(false)}
                  className="rounded-lg px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100"
                >
                  Sign In
                </Link>
                <Link
                  to="/register/buyer"
                  onClick={() => setMobileOpen(false)}
                  className="rounded-lg border border-slate-300 px-3 py-2 text-center text-sm font-medium text-slate-800"
                >
                  Buyer Sign Up
                </Link>
                <Link
                  to="/register/supplier"
                  onClick={() => setMobileOpen(false)}
                  className="rounded-lg bg-brand-700 px-3 py-2 text-center text-sm font-medium text-white"
                >
                  Become a Supplier
                </Link>
              </>
            ) : (
              user && (
                <>
                  <div className="flex items-center justify-between gap-2 px-3 py-1">
                    <span className="min-w-0 break-words text-sm font-medium text-slate-800">
                      {user.full_name}
                    </span>
                    <span className="rounded-full bg-brand-50 px-2.5 py-0.5 text-xs font-semibold text-brand-800">
                      {user.role}
                    </span>
                  </div>
                  <Link
                    to={getDashboardPathForRole(user.role)}
                    onClick={() => setMobileOpen(false)}
                    className="rounded-lg px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100"
                  >
                    Dashboard
                  </Link>
                  {user.role === "BUYER" && (
                    <>
                      <Link
                        to="/marketplace"
                        onClick={() => setMobileOpen(false)}
                        className="rounded-lg px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100"
                      >
                        Marketplace
                      </Link>
                      <Link
                        to="/buyer/rfqs"
                        onClick={() => setMobileOpen(false)}
                        className="rounded-lg px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100"
                      >
                        My RFQs
                      </Link>
                      <Link
                        to="/buyer/quotations"
                        onClick={() => setMobileOpen(false)}
                        className="rounded-lg px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100"
                      >
                        Quotations
                      </Link>
                      <Link
                        to="/buyer/orders"
                        onClick={() => setMobileOpen(false)}
                        className="rounded-lg px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100"
                      >
                        My Orders
                      </Link>
                    </>
                  )}
                  {user.role === "SUPPLIER" && (
                    <>
                      <Link
                        to="/supplier/products"
                        onClick={() => setMobileOpen(false)}
                        className="rounded-lg px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100"
                      >
                        My Products
                      </Link>
                      <Link
                        to="/supplier/inventory"
                        onClick={() => setMobileOpen(false)}
                        className="rounded-lg px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100"
                      >
                        Inventory
                      </Link>
                      <Link
                        to="/supplier/rfqs"
                        onClick={() => setMobileOpen(false)}
                        className="rounded-lg px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100"
                      >
                        Incoming RFQs
                      </Link>
                      <Link
                        to="/supplier/quotations"
                        onClick={() => setMobileOpen(false)}
                        className="rounded-lg px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100"
                      >
                        Submitted Quotations
                      </Link>
                      <Link
                        to="/supplier/orders"
                        onClick={() => setMobileOpen(false)}
                        className="rounded-lg px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100"
                      >
                        Received Orders
                      </Link>
                    </>
                  )}
                  {user.role === "ADMIN" && (
                    <Link
                      to="/admin/catalog"
                      onClick={() => setMobileOpen(false)}
                      className="rounded-lg px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100"
                    >
                      Catalog &amp; Categories
                    </Link>
                  )}
                  {user.role !== "ADMIN" && (
                    <Link
                      to="/profile"
                      onClick={() => setMobileOpen(false)}
                      className="rounded-lg px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100"
                    >
                      Profile Management
                    </Link>
                  )}
                  <button
                    type="button"
                    onClick={handleLogout}
                    disabled={loggingOut}
                    className="mt-1 flex items-center justify-center gap-2 rounded-lg border border-slate-300 px-3 py-2 text-sm font-medium text-slate-700"
                  >
                    <LogOut className="h-4 w-4" />
                    {loggingOut ? "Signing out..." : "Logout"}
                  </button>
                </>
              )
            )}
          </div>
      </nav>
    </header>
  );
}
