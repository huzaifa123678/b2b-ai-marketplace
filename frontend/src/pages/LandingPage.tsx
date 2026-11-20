import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  ArrowRight,
  Building2,
  CheckCircle2,
  FileSpreadsheet,
  Layers,
  ShieldCheck,
  Sparkles,
  Store,
} from "lucide-react";
import { Navbar } from "../components/Navbar";
import { getDashboardPathForRole, useAuth } from "../context/AuthContext";
import { api } from "../lib/api";

export function LandingPage() {
  const { isAuthenticated, user } = useAuth();
  const [apiHealth, setApiHealth] = useState<"checking" | "online" | "offline">(
    "checking"
  );

  useEffect(() => {
    let active = true;
    api
      .health()
      .then(() => {
        if (active) setApiHealth("online");
      })
      .catch(() => {
        if (active) setApiHealth("offline");
      });
    return () => {
      active = false;
    };
  }, []);

  const features = [
    {
      icon: Layers,
      title: "Wholesale Bulk Pricing",
      description:
        "Tiered quantity pricing built for high-volume B2B procurement across manufacturers and distributors.",
    },
    {
      icon: FileSpreadsheet,
      title: "Multi-Supplier RFQ Workflow",
      description:
        "Request quotations from multiple verified suppliers, compare offers side-by-side, and award bulk orders.",
    },
    {
      icon: Sparkles,
      title: "AI Search & Supplier Matching",
      description:
        "Database-grounded AI procurement assistant that matches natural-language buying requirements with real inventory.",
    },
    {
      icon: ShieldCheck,
      title: "Enterprise Role Isolation",
      description:
        "Dedicated workspaces for Buyers, Suppliers, and Administrators backed by JWT authentication and server-side RBAC.",
    },
  ];

  return (
    <div className="min-h-screen bg-slate-50">
      <Navbar />

      <section className="relative overflow-hidden border-b border-slate-200 bg-white">
        <div className="mx-auto max-w-7xl px-4 py-16 sm:px-6 lg:px-8 lg:py-24">
          <div className="grid items-center gap-12 lg:grid-cols-12">
            <div className="lg:col-span-7">
              <div className="mb-5 inline-flex items-center gap-2 rounded-full border border-brand-100 bg-brand-50 px-3.5 py-1.5 text-xs font-semibold text-brand-800">
                <span
                  className={`h-2 w-2 rounded-full ${
                    apiHealth === "online"
                      ? "bg-emerald-500"
                      : apiHealth === "offline"
                        ? "bg-amber-500"
                        : "bg-slate-400"
                  }`}
                />
                {apiHealth === "online"
                  ? "Platform API & PostgreSQL Connected"
                  : apiHealth === "offline"
                    ? "Backend API Offline"
                    : "Checking Platform Connectivity..."}
              </div>

              <h1 className="text-4xl font-extrabold tracking-tight text-slate-900 sm:text-5xl">
                AI-Powered B2B E-Commerce &amp;{" "}
                <span className="text-brand-700">Supplier Marketplace</span>
              </h1>
              <p className="mt-5 max-w-2xl text-lg leading-relaxed text-slate-600">
                Connect wholesale buyers, manufacturers, and distributors on one
                centralized platform. Streamline bulk purchasing, compare
                quotations, and manage verified supplier relationships with
                confidence.
              </p>

              <div className="mt-8 flex flex-wrap gap-3">
                {isAuthenticated && user ? (
                  <Link
                    to={getDashboardPathForRole(user.role)}
                    className="inline-flex items-center gap-2 rounded-lg bg-brand-700 px-6 py-3 text-sm font-semibold text-white shadow-sm hover:bg-brand-800"
                  >
                    Go to {user.role} Dashboard
                    <ArrowRight className="h-4 w-4" />
                  </Link>
                ) : (
                  <>
                    <Link
                      to="/register/buyer"
                      className="inline-flex items-center gap-2 rounded-lg bg-brand-700 px-6 py-3 text-sm font-semibold text-white shadow-sm hover:bg-brand-800"
                    >
                      Register as Wholesale Buyer
                      <ArrowRight className="h-4 w-4" />
                    </Link>
                    <Link
                      to="/register/supplier"
                      className="inline-flex items-center gap-2 rounded-lg border border-slate-300 bg-white px-6 py-3 text-sm font-semibold text-slate-800 hover:bg-slate-50"
                    >
                      Register as Supplier
                    </Link>
                    <Link
                      to="/login"
                      className="inline-flex items-center gap-2 rounded-lg px-5 py-3 text-sm font-semibold text-brand-700 hover:bg-brand-50"
                    >
                      Sign In
                    </Link>
                  </>
                )}
              </div>
            </div>

            <div className="lg:col-span-5">
              <div className="rounded-2xl border border-slate-200 bg-slate-900 p-6 text-white shadow-xl">
                <p className="text-xs font-semibold uppercase tracking-wider text-brand-500">
                  Built for Real B2B Operations
                </p>
                <h2 className="mt-2 text-xl font-bold">
                  Choose Your Marketplace Role
                </h2>
                <div className="mt-6 space-y-4">
                  <div className="rounded-xl border border-slate-700/80 bg-slate-800/70 p-4">
                    <div className="flex items-center gap-2.5">
                      <Building2 className="h-5 w-5 text-brand-500" />
                      <h3 className="font-semibold">Wholesale Buyers</h3>
                    </div>
                    <p className="mt-1.5 text-sm text-slate-300">
                      Manage your company procurement profile, request bulk
                      quotations, and track wholesale orders.
                    </p>
                  </div>
                  <div className="rounded-xl border border-slate-700/80 bg-slate-800/70 p-4">
                    <div className="flex items-center gap-2.5">
                      <Store className="h-5 w-5 text-brand-500" />
                      <h3 className="font-semibold">
                        Suppliers &amp; Manufacturers
                      </h3>
                    </div>
                    <p className="mt-1.5 text-sm text-slate-300">
                      Publish your company credentials, manage catalog pricing
                      tiers, and respond to high-volume buyer RFQs.
                    </p>
                  </div>
                  <div className="flex items-center gap-2 pt-2 text-xs text-slate-400">
                    <CheckCircle2 className="h-4 w-4 text-emerald-400" />
                    <span>
                      PostgreSQL-backed accounts with Argon2id password security
                      and JWT access control.
                    </span>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>
      </section>

      <section className="mx-auto max-w-7xl px-4 py-16 sm:px-6 lg:px-8">
        <div className="max-w-2xl">
          <h2 className="text-2xl font-bold tracking-tight text-slate-900">
            Enterprise Procurement Capabilities
          </h2>
          <p className="mt-2 text-sm text-slate-600">
            Designed across modular milestones for scalable multi-vendor B2B
            commerce.
          </p>
        </div>

        <div className="mt-8 grid gap-6 sm:grid-cols-2 lg:grid-cols-4">
          {features.map((item) => {
            const Icon = item.icon;
            return (
              <div
                key={item.title}
                className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm"
              >
                <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-brand-50 text-brand-700">
                  <Icon className="h-5 w-5" aria-hidden="true" />
                </div>
                <h3 className="mt-4 text-base font-semibold text-slate-900">
                  {item.title}
                </h3>
                <p className="mt-2 text-sm leading-relaxed text-slate-600">
                  {item.description}
                </p>
              </div>
            );
          })}
        </div>
      </section>
    </div>
  );
}
