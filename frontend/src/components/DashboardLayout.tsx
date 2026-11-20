import React from "react";
import { NavLink } from "react-router-dom";
import { LayoutDashboard, ShieldCheck, UserCircle2 } from "lucide-react";
import { getDashboardPathForRole, useAuth } from "../context/AuthContext";
import { Navbar } from "./Navbar";

interface DashboardLayoutProps {
  title: string;
  subtitle: string;
  children: React.ReactNode;
}

export function DashboardLayout({
  title,
  subtitle,
  children,
}: DashboardLayoutProps) {
  const { user } = useAuth();

  return (
    <div className="min-h-screen bg-slate-50">
      <Navbar />
      <div className="mx-auto flex max-w-7xl flex-col gap-6 px-4 py-6 sm:px-6 lg:flex-row lg:px-8">
        <aside className="w-full shrink-0 lg:w-60">
          <div className="rounded-xl border border-slate-200 bg-white p-3 shadow-sm">
            <p className="px-3 pb-2 pt-1 text-xs font-semibold uppercase tracking-wider text-slate-400">
              Workspace
            </p>
            <nav className="flex flex-col gap-1" aria-label="Sidebar navigation">
              {user && (
                <NavLink
                  to={getDashboardPathForRole(user.role)}
                  className={({ isActive }) =>
                    `flex items-center gap-2.5 rounded-lg px-3 py-2.5 text-sm font-medium transition ${
                      isActive
                        ? "bg-brand-700 text-white shadow-sm"
                        : "text-slate-700 hover:bg-slate-100"
                    }`
                  }
                >
                  <LayoutDashboard className="h-4 w-4" aria-hidden="true" />
                  Dashboard Overview
                </NavLink>
              )}
              {user && user.role !== "ADMIN" && (
                <NavLink
                  to="/profile"
                  className={({ isActive }) =>
                    `flex items-center gap-2.5 rounded-lg px-3 py-2.5 text-sm font-medium transition ${
                      isActive
                        ? "bg-brand-700 text-white shadow-sm"
                        : "text-slate-700 hover:bg-slate-100"
                    }`
                  }
                >
                  <UserCircle2 className="h-4 w-4" aria-hidden="true" />
                  {user.role === "SUPPLIER" ? "Company Profile" : "My Profile"}
                </NavLink>
              )}
            </nav>

            <div className="mt-4 rounded-lg border border-brand-100 bg-brand-50/70 p-3">
              <div className="flex items-center gap-2 text-xs font-semibold text-brand-900">
                <ShieldCheck className="h-4 w-4 text-brand-700" />
                Role-Secured Session
              </div>
              <p className="mt-1 text-xs text-slate-600">
                Backend RBAC &amp; JWT verification active for{" "}
                <span className="font-semibold text-slate-800">{user?.role}</span>.
              </p>
            </div>
          </div>
        </aside>

        <main className="min-w-0 flex-1">
          <div className="mb-6">
            <h1 className="text-2xl font-bold tracking-tight text-slate-900">
              {title}
            </h1>
            <p className="mt-1 text-sm text-slate-600">{subtitle}</p>
          </div>
          {children}
        </main>
      </div>
    </div>
  );
}
