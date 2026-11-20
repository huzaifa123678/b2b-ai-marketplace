import React, { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Building2 } from "lucide-react";
import { AlertBanner } from "../components/AlertBanner";
import { Navbar } from "../components/Navbar";
import { useAuth } from "../context/AuthContext";
import { ApiError } from "../lib/api";

export function RegisterBuyerPage() {
  const { registerBuyer } = useAuth();
  const navigate = useNavigate();

  const [form, setForm] = useState({
    full_name: "",
    email: "",
    password: "",
    company_name: "",
    industry: "",
    phone: "",
    city: "",
    country: "",
  });
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const handleChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    setForm((prev) => ({ ...prev, [e.target.name]: e.target.value }));
  };

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      await registerBuyer({
        full_name: form.full_name,
        email: form.email,
        password: form.password,
        company_name: form.company_name,
        industry: form.industry || undefined,
        phone: form.phone || undefined,
        city: form.city || undefined,
        country: form.country || undefined,
      });
      navigate("/buyer/dashboard", { replace: true });
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.message
          : "Registration failed. Please review your details and try again."
      );
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="min-h-screen bg-slate-50">
      <Navbar />
      <main className="mx-auto max-w-2xl px-4 py-10 sm:px-6">
        <div className="rounded-2xl border border-slate-200 bg-white p-8 shadow-sm">
          <div className="mb-6 flex items-center gap-3">
            <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-brand-50 text-brand-700">
              <Building2 className="h-6 w-6" aria-hidden="true" />
            </div>
            <div>
              <h1 className="text-2xl font-bold text-slate-900">
                Buyer Account Registration
              </h1>
              <p className="text-sm text-slate-600">
                Create a wholesale buyer account to source products and submit
                RFQs
              </p>
            </div>
          </div>

          {error && (
            <div className="mb-5">
              <AlertBanner variant="error" message={error} />
            </div>
          )}

          <form onSubmit={handleSubmit} className="space-y-5">
            <div className="grid gap-4 sm:grid-cols-2">
              <div>
                <label
                  htmlFor="buyer-full-name"
                  className="block text-sm font-medium text-slate-700"
                >
                  Full Name *
                </label>
                <input
                  id="buyer-full-name"
                  name="full_name"
                  type="text"
                  required
                  value={form.full_name}
                  onChange={handleChange}
                  placeholder="Ayesha Khan"
                  className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3.5 py-2.5 text-sm"
                />
              </div>

              <div>
                <label
                  htmlFor="buyer-email"
                  className="block text-sm font-medium text-slate-700"
                >
                  Work Email *
                </label>
                <input
                  id="buyer-email"
                  name="email"
                  type="email"
                  required
                  value={form.email}
                  onChange={handleChange}
                  placeholder="procurement@company.com"
                  className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3.5 py-2.5 text-sm"
                />
              </div>
            </div>

            <div>
              <label
                htmlFor="buyer-password"
                className="block text-sm font-medium text-slate-700"
              >
                Password *
              </label>
              <input
                id="buyer-password"
                name="password"
                type="password"
                required
                minLength={8}
                value={form.password}
                onChange={handleChange}
                placeholder="Min. 8 chars with uppercase, lowercase, and number"
                className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3.5 py-2.5 text-sm"
              />
            </div>

            <div className="grid gap-4 sm:grid-cols-2">
              <div>
                <label
                  htmlFor="buyer-company"
                  className="block text-sm font-medium text-slate-700"
                >
                  Company Name *
                </label>
                <input
                  id="buyer-company"
                  name="company_name"
                  type="text"
                  required
                  value={form.company_name}
                  onChange={handleChange}
                  placeholder="Acme Retail Group"
                  className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3.5 py-2.5 text-sm"
                />
              </div>

              <div>
                <label
                  htmlFor="buyer-industry"
                  className="block text-sm font-medium text-slate-700"
                >
                  Industry
                </label>
                <input
                  id="buyer-industry"
                  name="industry"
                  type="text"
                  value={form.industry}
                  onChange={handleChange}
                  placeholder="Electronics, Construction, Retail..."
                  className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3.5 py-2.5 text-sm"
                />
              </div>
            </div>

            <div className="grid gap-4 sm:grid-cols-3">
              <div>
                <label
                  htmlFor="buyer-phone"
                  className="block text-sm font-medium text-slate-700"
                >
                  Phone
                </label>
                <input
                  id="buyer-phone"
                  name="phone"
                  type="tel"
                  value={form.phone}
                  onChange={handleChange}
                  placeholder="+92-300-1234567"
                  className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3.5 py-2.5 text-sm"
                />
              </div>
              <div>
                <label
                  htmlFor="buyer-city"
                  className="block text-sm font-medium text-slate-700"
                >
                  City
                </label>
                <input
                  id="buyer-city"
                  name="city"
                  type="text"
                  value={form.city}
                  onChange={handleChange}
                  placeholder="Lahore"
                  className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3.5 py-2.5 text-sm"
                />
              </div>
              <div>
                <label
                  htmlFor="buyer-country"
                  className="block text-sm font-medium text-slate-700"
                >
                  Country
                </label>
                <input
                  id="buyer-country"
                  name="country"
                  type="text"
                  value={form.country}
                  onChange={handleChange}
                  placeholder="Pakistan"
                  className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3.5 py-2.5 text-sm"
                />
              </div>
            </div>

            <button
              type="submit"
              disabled={submitting}
              className="w-full rounded-lg bg-brand-700 px-4 py-2.5 text-sm font-semibold text-white shadow-sm hover:bg-brand-800 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {submitting
                ? "Creating buyer account..."
                : "Create Buyer Account"}
            </button>
          </form>

          <p className="mt-6 text-center text-sm text-slate-600">
            Already registered?{" "}
            <Link
              to="/login"
              className="font-semibold text-brand-700 hover:underline"
            >
              Sign in
            </Link>{" "}
            &bull; Want to sell wholesale?{" "}
            <Link
              to="/register/supplier"
              className="font-semibold text-brand-700 hover:underline"
            >
              Register as Supplier
            </Link>
          </p>
        </div>
      </main>
    </div>
  );
}
