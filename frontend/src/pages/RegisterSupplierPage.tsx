import React, { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Store } from "lucide-react";
import { AlertBanner } from "../components/AlertBanner";
import { Navbar } from "../components/Navbar";
import { useAuth } from "../context/AuthContext";
import { ApiError } from "../lib/api";

export function RegisterSupplierPage() {
  const { registerSupplier } = useAuth();
  const navigate = useNavigate();

  const [form, setForm] = useState({
    full_name: "",
    email: "",
    password: "",
    company_name: "",
    business_type: "Manufacturer",
    registration_number: "",
    phone: "",
    city: "",
    country: "",
    description: "",
  });
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const handleChange = (
    e: React.ChangeEvent<
      HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement
    >
  ) => {
    setForm((prev) => ({ ...prev, [e.target.name]: e.target.value }));
  };

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      await registerSupplier({
        full_name: form.full_name,
        email: form.email,
        password: form.password,
        company_name: form.company_name,
        business_type: form.business_type || undefined,
        registration_number: form.registration_number || undefined,
        phone: form.phone || undefined,
        city: form.city || undefined,
        country: form.country || undefined,
        description: form.description || undefined,
      });
      navigate("/supplier/dashboard", { replace: true });
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.message
          : "Supplier registration failed. Please check your details."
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
              <Store className="h-6 w-6" aria-hidden="true" />
            </div>
            <div>
              <h1 className="text-2xl font-bold text-slate-900">
                Supplier Business Registration
              </h1>
              <p className="text-sm text-slate-600">
                Onboard your company to reach wholesale buyers and fulfill bulk
                quotations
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
                  htmlFor="supplier-full-name"
                  className="block text-sm font-medium text-slate-700"
                >
                  Primary Contact Name *
                </label>
                <input
                  id="supplier-full-name"
                  name="full_name"
                  type="text"
                  required
                  value={form.full_name}
                  onChange={handleChange}
                  placeholder="Bilal Ahmed"
                  className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3.5 py-2.5 text-sm"
                />
              </div>

              <div>
                <label
                  htmlFor="supplier-email"
                  className="block text-sm font-medium text-slate-700"
                >
                  Business Email *
                </label>
                <input
                  id="supplier-email"
                  name="email"
                  type="email"
                  required
                  value={form.email}
                  onChange={handleChange}
                  placeholder="sales@suppliercorp.com"
                  className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3.5 py-2.5 text-sm"
                />
              </div>
            </div>

            <div>
              <label
                htmlFor="supplier-password"
                className="block text-sm font-medium text-slate-700"
              >
                Password *
              </label>
              <input
                id="supplier-password"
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
                  htmlFor="supplier-company"
                  className="block text-sm font-medium text-slate-700"
                >
                  Company / Organization Name *
                </label>
                <input
                  id="supplier-company"
                  name="company_name"
                  type="text"
                  required
                  value={form.company_name}
                  onChange={handleChange}
                  placeholder="Titan Industrial Supplies Ltd"
                  className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3.5 py-2.5 text-sm"
                />
              </div>

              <div>
                <label
                  htmlFor="supplier-business-type"
                  className="block text-sm font-medium text-slate-700"
                >
                  Business Type
                </label>
                <select
                  id="supplier-business-type"
                  name="business_type"
                  value={form.business_type}
                  onChange={handleChange}
                  className="mt-1.5 block w-full rounded-lg border border-slate-300 bg-white px-3.5 py-2.5 text-sm"
                >
                  <option value="Manufacturer">Manufacturer</option>
                  <option value="Wholesaler">Wholesaler</option>
                  <option value="Distributor">Distributor</option>
                  <option value="Importer / Exporter">Importer / Exporter</option>
                </select>
              </div>
            </div>

            <div className="grid gap-4 sm:grid-cols-2">
              <div>
                <label
                  htmlFor="supplier-reg-no"
                  className="block text-sm font-medium text-slate-700"
                >
                  Business Registration Number
                </label>
                <input
                  id="supplier-reg-no"
                  name="registration_number"
                  type="text"
                  value={form.registration_number}
                  onChange={handleChange}
                  placeholder="REG-2026-001"
                  className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3.5 py-2.5 text-sm"
                />
              </div>
              <div>
                <label
                  htmlFor="supplier-phone"
                  className="block text-sm font-medium text-slate-700"
                >
                  Phone
                </label>
                <input
                  id="supplier-phone"
                  name="phone"
                  type="tel"
                  value={form.phone}
                  onChange={handleChange}
                  placeholder="+92-21-35550199"
                  className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3.5 py-2.5 text-sm"
                />
              </div>
            </div>

            <div className="grid gap-4 sm:grid-cols-2">
              <div>
                <label
                  htmlFor="supplier-city"
                  className="block text-sm font-medium text-slate-700"
                >
                  City
                </label>
                <input
                  id="supplier-city"
                  name="city"
                  type="text"
                  value={form.city}
                  onChange={handleChange}
                  placeholder="Karachi"
                  className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3.5 py-2.5 text-sm"
                />
              </div>
              <div>
                <label
                  htmlFor="supplier-country"
                  className="block text-sm font-medium text-slate-700"
                >
                  Country
                </label>
                <input
                  id="supplier-country"
                  name="country"
                  type="text"
                  value={form.country}
                  onChange={handleChange}
                  placeholder="Pakistan"
                  className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3.5 py-2.5 text-sm"
                />
              </div>
            </div>

            <div>
              <label
                htmlFor="supplier-description"
                className="block text-sm font-medium text-slate-700"
              >
                Company Overview
              </label>
              <textarea
                id="supplier-description"
                name="description"
                rows={3}
                value={form.description}
                onChange={handleChange}
                placeholder="Describe your product lines, bulk capacity, and delivery regions..."
                className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3.5 py-2.5 text-sm"
              />
            </div>

            <button
              type="submit"
              disabled={submitting}
              className="w-full rounded-lg bg-brand-700 px-4 py-2.5 text-sm font-semibold text-white shadow-sm hover:bg-brand-800 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {submitting
                ? "Creating supplier account..."
                : "Create Supplier Account"}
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
            &bull; Buying wholesale?{" "}
            <Link
              to="/register/buyer"
              className="font-semibold text-brand-700 hover:underline"
            >
              Register as Buyer
            </Link>
          </p>
        </div>
      </main>
    </div>
  );
}
