import React, { useEffect, useState } from "react";
import { Save } from "lucide-react";
import { AlertBanner } from "../components/AlertBanner";
import { DashboardLayout } from "../components/DashboardLayout";
import { LoadingSpinner } from "../components/LoadingSpinner";
import { useAuth } from "../context/AuthContext";
import { api, ApiError } from "../lib/api";

export function ProfilePage() {
  const { user, refreshUser } = useAuth();
  const isSupplier = user?.role === "SUPPLIER";

  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);

  const [form, setForm] = useState({
    full_name: "",
    company_name: "",
    industry: "",
    business_type: "",
    registration_number: "",
    tax_id: "",
    phone: "",
    contact_email: "",
    website: "",
    address: "",
    city: "",
    country: "",
    procurement_notes: "",
    description: "",
  });

  useEffect(() => {
    if (!user || user.role === "ADMIN") {
      setLoading(false);
      return;
    }

    let active = true;
    const loadProfile = async () => {
      try {
        if (user.role === "SUPPLIER") {
          const p = await api.getSupplierProfile();
          if (!active) return;
          setForm({
            full_name: p.full_name,
            company_name: p.company_name,
            industry: "",
            business_type: p.business_type || "",
            registration_number: p.registration_number || "",
            tax_id: p.tax_id || "",
            phone: p.phone || "",
            contact_email: p.contact_email || "",
            website: p.website || "",
            address: p.address || "",
            city: p.city || "",
            country: p.country || "",
            procurement_notes: "",
            description: p.description || "",
          });
        } else {
          const p = await api.getBuyerProfile();
          if (!active) return;
          setForm({
            full_name: p.full_name,
            company_name: p.company_name,
            industry: p.industry || "",
            business_type: "",
            registration_number: "",
            tax_id: p.tax_id || "",
            phone: p.phone || "",
            contact_email: "",
            website: p.website || "",
            address: p.address || "",
            city: p.city || "",
            country: p.country || "",
            procurement_notes: p.procurement_notes || "",
            description: "",
          });
        }
      } catch (err) {
        if (active) {
          setError(
            err instanceof ApiError ? err.message : "Failed to load profile."
          );
        }
      } finally {
        if (active) setLoading(false);
      }
    };

    void loadProfile();
    return () => {
      active = false;
    };
  }, [user]);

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
    setSuccess(null);
    setSaving(true);
    try {
      if (isSupplier) {
        await api.updateSupplierProfile({
          full_name: form.full_name,
          company_name: form.company_name,
          business_type: form.business_type || null,
          registration_number: form.registration_number || null,
          tax_id: form.tax_id || null,
          phone: form.phone || null,
          contact_email: form.contact_email || null,
          website: form.website || null,
          address: form.address || null,
          city: form.city || null,
          country: form.country || null,
          description: form.description || null,
        });
      } else {
        await api.updateBuyerProfile({
          full_name: form.full_name,
          company_name: form.company_name,
          industry: form.industry || null,
          tax_id: form.tax_id || null,
          phone: form.phone || null,
          website: form.website || null,
          address: form.address || null,
          city: form.city || null,
          country: form.country || null,
          procurement_notes: form.procurement_notes || null,
        });
      }
      await refreshUser();
      setSuccess("Profile saved successfully to PostgreSQL.");
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.message
          : "Unable to save profile changes."
      );
    } finally {
      setSaving(false);
    }
  };

  return (
    <DashboardLayout
      title={isSupplier ? "Supplier Company Profile" : "Buyer Profile Management"}
      subtitle="Keep your business information accurate and up to date."
    >
      {loading ? (
        <LoadingSpinner label="Loading profile..." />
      ) : (
        <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
          {error && (
            <div className="mb-5">
              <AlertBanner variant="error" message={error} />
            </div>
          )}
          {success && (
            <div className="mb-5">
              <AlertBanner variant="success" message={success} />
            </div>
          )}

          <form onSubmit={handleSubmit} className="space-y-5">
            <div className="grid gap-4 sm:grid-cols-2">
              <div>
                <label
                  htmlFor="profile-full-name"
                  className="block text-sm font-medium text-slate-700"
                >
                  Full Name *
                </label>
                <input
                  id="profile-full-name"
                  name="full_name"
                  type="text"
                  required
                  value={form.full_name}
                  onChange={handleChange}
                  className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3.5 py-2.5 text-sm"
                />
              </div>

              <div>
                <label
                  htmlFor="profile-company-name"
                  className="block text-sm font-medium text-slate-700"
                >
                  Company Name *
                </label>
                <input
                  id="profile-company-name"
                  name="company_name"
                  type="text"
                  required
                  value={form.company_name}
                  onChange={handleChange}
                  className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3.5 py-2.5 text-sm"
                />
              </div>
            </div>

            {isSupplier ? (
              <div className="grid gap-4 sm:grid-cols-2">
                <div>
                  <label
                    htmlFor="profile-business-type"
                    className="block text-sm font-medium text-slate-700"
                  >
                    Business Type
                  </label>
                  <select
                    id="profile-business-type"
                    name="business_type"
                    value={form.business_type}
                    onChange={handleChange}
                    className="mt-1.5 block w-full rounded-lg border border-slate-300 bg-white px-3.5 py-2.5 text-sm"
                  >
                    <option value="">Select type</option>
                    <option value="Manufacturer">Manufacturer</option>
                    <option value="Wholesaler">Wholesaler</option>
                    <option value="Distributor">Distributor</option>
                    <option value="Importer / Exporter">Importer / Exporter</option>
                  </select>
                </div>
                <div>
                  <label
                    htmlFor="profile-registration-number"
                    className="block text-sm font-medium text-slate-700"
                  >
                    Registration Number
                  </label>
                  <input
                    id="profile-registration-number"
                    name="registration_number"
                    type="text"
                    value={form.registration_number}
                    onChange={handleChange}
                    className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3.5 py-2.5 text-sm"
                  />
                </div>
              </div>
            ) : (
              <div>
                <label
                  htmlFor="profile-industry"
                  className="block text-sm font-medium text-slate-700"
                >
                  Industry
                </label>
                <input
                  id="profile-industry"
                  name="industry"
                  type="text"
                  value={form.industry}
                  onChange={handleChange}
                  className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3.5 py-2.5 text-sm"
                />
              </div>
            )}

            <div className="grid gap-4 sm:grid-cols-3">
              <div>
                <label
                  htmlFor="profile-phone"
                  className="block text-sm font-medium text-slate-700"
                >
                  Phone
                </label>
                <input
                  id="profile-phone"
                  name="phone"
                  type="tel"
                  value={form.phone}
                  onChange={handleChange}
                  className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3.5 py-2.5 text-sm"
                />
              </div>
              <div>
                <label
                  htmlFor="profile-tax-id"
                  className="block text-sm font-medium text-slate-700"
                >
                  Tax ID / NTN
                </label>
                <input
                  id="profile-tax-id"
                  name="tax_id"
                  type="text"
                  value={form.tax_id}
                  onChange={handleChange}
                  className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3.5 py-2.5 text-sm"
                />
              </div>
              <div>
                <label
                  htmlFor="profile-website"
                  className="block text-sm font-medium text-slate-700"
                >
                  Website
                </label>
                <input
                  id="profile-website"
                  name="website"
                  type="text"
                  value={form.website}
                  onChange={handleChange}
                  placeholder="https://company.com"
                  className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3.5 py-2.5 text-sm"
                />
              </div>
            </div>

            {isSupplier && (
              <div>
                <label
                  htmlFor="profile-contact-email"
                  className="block text-sm font-medium text-slate-700"
                >
                  Public Business Contact Email
                </label>
                <input
                  id="profile-contact-email"
                  name="contact_email"
                  type="email"
                  value={form.contact_email}
                  onChange={handleChange}
                  className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3.5 py-2.5 text-sm"
                />
              </div>
            )}

            <div className="grid gap-4 sm:grid-cols-2">
              <div>
                <label
                  htmlFor="profile-city"
                  className="block text-sm font-medium text-slate-700"
                >
                  City
                </label>
                <input
                  id="profile-city"
                  name="city"
                  type="text"
                  value={form.city}
                  onChange={handleChange}
                  className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3.5 py-2.5 text-sm"
                />
              </div>
              <div>
                <label
                  htmlFor="profile-country"
                  className="block text-sm font-medium text-slate-700"
                >
                  Country
                </label>
                <input
                  id="profile-country"
                  name="country"
                  type="text"
                  value={form.country}
                  onChange={handleChange}
                  className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3.5 py-2.5 text-sm"
                />
              </div>
            </div>

            <div>
              <label
                htmlFor="profile-address"
                className="block text-sm font-medium text-slate-700"
              >
                Business Address
              </label>
              <input
                id="profile-address"
                name="address"
                type="text"
                value={form.address}
                onChange={handleChange}
                className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3.5 py-2.5 text-sm"
              />
            </div>

            {isSupplier ? (
              <div>
                <label
                  htmlFor="profile-description"
                  className="block text-sm font-medium text-slate-700"
                >
                  Company Description
                </label>
                <textarea
                  id="profile-description"
                  name="description"
                  rows={3}
                  value={form.description}
                  onChange={handleChange}
                  className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3.5 py-2.5 text-sm"
                />
              </div>
            ) : (
              <div>
                <label
                  htmlFor="profile-notes"
                  className="block text-sm font-medium text-slate-700"
                >
                  Procurement Preferences / Notes
                </label>
                <textarea
                  id="profile-notes"
                  name="procurement_notes"
                  rows={3}
                  value={form.procurement_notes}
                  onChange={handleChange}
                  className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3.5 py-2.5 text-sm"
                />
              </div>
            )}

            <div className="flex justify-end pt-2">
              <button
                type="submit"
                disabled={saving}
                className="inline-flex items-center gap-2 rounded-lg bg-brand-700 px-5 py-2.5 text-sm font-semibold text-white shadow-sm hover:bg-brand-800 disabled:opacity-50"
              >
                <Save className="h-4 w-4" />
                {saving ? "Saving changes..." : "Save Profile"}
              </button>
            </div>
          </form>
        </div>
      )}
    </DashboardLayout>
  );
}
