import { Link } from "react-router-dom";
import { ShieldAlert } from "lucide-react";
import { Navbar } from "../components/Navbar";
import { getDashboardPathForRole, useAuth } from "../context/AuthContext";

export function UnauthorizedPage() {
  const { user } = useAuth();

  return (
    <div className="min-h-screen bg-slate-50">
      <Navbar />
      <main className="mx-auto flex max-w-lg flex-col items-center px-4 py-20 text-center">
        <div className="flex h-14 w-14 items-center justify-center rounded-2xl bg-red-50 text-red-600">
          <ShieldAlert className="h-7 w-7" />
        </div>
        <h1 className="mt-5 text-2xl font-bold text-slate-900">
          Access Restricted
        </h1>
        <p className="mt-2 text-sm text-slate-600">
          Your account role does not have permission to view this workspace.
        </p>
        <div className="mt-6 flex gap-3">
          {user ? (
            <Link
              to={getDashboardPathForRole(user.role)}
              className="rounded-lg bg-brand-700 px-5 py-2.5 text-sm font-semibold text-white hover:bg-brand-800"
            >
              Return to My Dashboard
            </Link>
          ) : (
            <Link
              to="/login"
              className="rounded-lg bg-brand-700 px-5 py-2.5 text-sm font-semibold text-white hover:bg-brand-800"
            >
              Sign In
            </Link>
          )}
        </div>
      </main>
    </div>
  );
}
