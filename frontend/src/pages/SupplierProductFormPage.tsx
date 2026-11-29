import React, { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import {
  ArrowLeft,
  ImagePlus,
  Layers,
  Plus,
  Save,
  Trash2,
} from "lucide-react";
import { AlertBanner } from "../components/AlertBanner";
import { AuthenticatedImage } from "../components/AuthenticatedImage";
import { DashboardLayout } from "../components/DashboardLayout";
import { LoadingSpinner } from "../components/LoadingSpinner";
import { api, ApiError } from "../lib/api";
import type {
  Category,
  PricingTierInput,
  ProductImage,
} from "../types/marketplace";

interface TierRow {
  min_quantity: string;
  max_quantity: string;
  unit_price_pkr: string;
}

export function SupplierProductFormPage() {
  const { productId } = useParams<{ productId: string }>();
  const navigate = useNavigate();

  const [createdProductId, setCreatedProductId] = useState<string | null>(null);
  const activeProductId = productId || createdProductId;
  const isEdit = Boolean(activeProductId);

  const [categories, setCategories] = useState<Category[]>([]);
  const [isAdminSuspended, setIsAdminSuspended] = useState(false);
  const [suspensionReason, setSuspensionReason] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [uploadingImage, setUploadingImage] = useState(false);
  const [deletingImage, setDeletingImage] = useState(false);
  const deletingImageRef = useRef(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);

  const [form, setForm] = useState({
    name: "",
    sku: "",
    description: "",
    category_id: "",
    subcategory_id: "",
    unit_of_measure: "unit",
    base_price_pkr: "",
    min_order_quantity: "1",
    available_quantity: "100",
    low_stock_threshold: "10",
  });

  const [tiers, setTiers] = useState<TierRow[]>([]);
  const [images, setImages] = useState<ProductImage[]>([]);
  const [pendingFiles, setPendingFiles] = useState<File[]>([]);

  useEffect(() => {
    let active = true;
    const loadData = async () => {
      try {
        const cats = await api.getCategories();
        if (!active) return;
        setCategories(cats);

        if (productId) {
          const product = await api.getSupplierProduct(productId);
          if (!active) return;
          setIsAdminSuspended(product.is_admin_suspended);
          setSuspensionReason(product.admin_suspension_reason);
          setForm({
            name: product.name,
            sku: product.sku || "",
            description: product.description,
            category_id: product.category_id,
            subcategory_id: product.subcategory_id || "",
            unit_of_measure: product.unit_of_measure,
            base_price_pkr: product.base_price_pkr,
            min_order_quantity: String(product.min_order_quantity),
            available_quantity: String(product.inventory.available_quantity),
            low_stock_threshold: String(product.inventory.low_stock_threshold),
          });
          setTiers(
            product.pricing_tiers.map((t) => ({
              min_quantity: String(t.min_quantity),
              max_quantity: t.max_quantity === null ? "" : String(t.max_quantity),
              unit_price_pkr: t.unit_price_pkr,
            }))
          );
          setImages(product.images);
        } else if (cats.length > 0) {
          setForm((prev) => ({
            ...prev,
            category_id: cats[0].id,
            subcategory_id: cats[0].subcategories[0]?.id || "",
          }));
        }
      } catch (err) {
        if (active) {
          setError(
            err instanceof ApiError
              ? err.message
              : "Failed to load product form."
          );
        }
      } finally {
        if (active) setLoading(false);
      }
    };
    void loadData();
    return () => {
      active = false;
    };
  }, [productId]);

  const selectedCategory = categories.find((c) => c.id === form.category_id);
  const subcategories = selectedCategory?.subcategories ?? [];

  const handleFieldChange = (
    e: React.ChangeEvent<
      HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement
    >
  ) => {
    const { name, value } = e.target;
    if (name === "category_id") {
      const nextCat = categories.find((c) => c.id === value);
      setForm((prev) => ({
        ...prev,
        category_id: value,
        subcategory_id: nextCat?.subcategories[0]?.id || "",
      }));
      return;
    }
    setForm((prev) => ({ ...prev, [name]: value }));
  };

  const addTierRow = () => {
    setTiers((prev) => [
      ...prev,
      { min_quantity: "", max_quantity: "", unit_price_pkr: "" },
    ]);
  };

  const updateTierRow = (index: number, field: keyof TierRow, value: string) => {
    setTiers((prev) =>
      prev.map((row, idx) => (idx === index ? { ...row, [field]: value } : row))
    );
  };

  const removeTierRow = (index: number) => {
    setTiers((prev) => prev.filter((_, idx) => idx !== index));
  };

  const parsePricingTiers = (): PricingTierInput[] =>
    tiers
      .filter(
        (t) =>
          t.min_quantity.trim() !== "" ||
          t.max_quantity.trim() !== "" ||
          t.unit_price_pkr.trim() !== ""
      )
      .map((t) => ({
        min_quantity: Number.parseInt(t.min_quantity, 10),
        max_quantity:
          t.max_quantity.trim() === ""
            ? null
            : Number.parseInt(t.max_quantity, 10),
        unit_price_pkr: t.unit_price_pkr.trim(),
      }));

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSuccess(null);
    setSaving(true);
    try {
      const parsedTiers = parsePricingTiers();
      if (isEdit && activeProductId) {
        // Single atomic PUT updates details, inventory, and pricing tiers in one DB transaction
        const updated = await api.updateSupplierProduct(activeProductId, {
          name: form.name,
          sku: form.sku || null,
          description: form.description,
          category_id: form.category_id,
          subcategory_id: form.subcategory_id || null,
          unit_of_measure: form.unit_of_measure,
          base_price_pkr: form.base_price_pkr,
          min_order_quantity: Number.parseInt(form.min_order_quantity, 10),
          available_quantity: Number.parseInt(form.available_quantity, 10),
          low_stock_threshold: Number.parseInt(form.low_stock_threshold, 10),
          pricing_tiers: parsedTiers,
        });
        setImages(updated.images);

        // Retry any pending files against the existing product ID without duplicating it
        if (pendingFiles.length > 0) {
          const remaining: File[] = [];
          const uploadedNow: ProductImage[] = [];
          let firstUploadError: string | null = null;
          for (const file of pendingFiles) {
            try {
              const img = await api.uploadProductImage(activeProductId, file);
              uploadedNow.push(img);
            } catch (uploadErr) {
              remaining.push(file);
              if (!firstUploadError) {
                firstUploadError =
                  uploadErr instanceof ApiError
                    ? uploadErr.message
                    : "Image upload failed.";
              }
            }
          }
          if (uploadedNow.length > 0) {
            setImages((prev) => [...prev, ...uploadedNow]);
          }
          setPendingFiles(remaining);
          if (firstUploadError) {
            setError(`Product saved, but an image upload failed: ${firstUploadError}`);
            return;
          }
        }

        setSuccess("Product, inventory, and bulk pricing saved atomically to PostgreSQL.");
      } else {
        const created = await api.createSupplierProduct({
          name: form.name,
          sku: form.sku || null,
          description: form.description,
          category_id: form.category_id,
          subcategory_id: form.subcategory_id || null,
          unit_of_measure: form.unit_of_measure,
          base_price_pkr: form.base_price_pkr,
          min_order_quantity: Number.parseInt(form.min_order_quantity, 10),
          available_quantity: Number.parseInt(form.available_quantity, 10),
          low_stock_threshold: Number.parseInt(form.low_stock_threshold, 10),
          pricing_tiers: parsedTiers,
        });

        // Immediately retain created product ID so retries never create duplicate listings
        setCreatedProductId(created.id);

        const failedFiles: File[] = [];
        const uploadedNow: ProductImage[] = [];
        let firstUploadError: string | null = null;
        for (const file of pendingFiles) {
          try {
            const img = await api.uploadProductImage(created.id, file);
            uploadedNow.push(img);
          } catch (uploadErr) {
            failedFiles.push(file);
            if (!firstUploadError) {
              firstUploadError =
                uploadErr instanceof ApiError
                  ? uploadErr.message
                  : "Image upload failed.";
            }
          }
        }

        setImages(uploadedNow);
        setPendingFiles(failedFiles);

        if (firstUploadError) {
          setError(
            `Product "${created.name}" was created, but an image upload failed (${firstUploadError}). You are now editing the created product and can retry uploading without duplicating it.`
          );
          return;
        }

        navigate(`/supplier/products/${created.id}/edit`, { replace: true });
      }
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.message
          : "Unable to save product. Please check all fields."
      );
    } finally {
      setSaving(false);
    }
  };

  const handleImageFileSelect = async (
    e: React.ChangeEvent<HTMLInputElement>
  ) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;

    if (!activeProductId) {
      setPendingFiles((prev) => [...prev, file]);
      return;
    }

    setUploadingImage(true);
    setError(null);
    setSuccess(null);
    try {
      const uploaded = await api.uploadProductImage(activeProductId, file);
      setImages((prev) => [...prev, uploaded]);
      setSuccess(`Image "${uploaded.original_filename}" uploaded securely.`);
    } catch (err) {
      setError(
        err instanceof ApiError ? err.message : "Image upload failed."
      );
    } finally {
      setUploadingImage(false);
    }
  };

  const handleDeleteImage = async (imageId: string) => {
    if (!activeProductId || deletingImageRef.current || !window.confirm("Delete this product image?")) return;
    deletingImageRef.current = true;
    setDeletingImage(true);
    setError(null);
    setSuccess(null);
    try {
      await api.deleteProductImage(activeProductId, imageId);
      setImages((prev) => prev.filter((img) => img.id !== imageId));
      setSuccess("Product image deleted.");
    } catch (err) {
      setError(
        err instanceof ApiError ? err.message : "Unable to remove image."
      );
    } finally {
      deletingImageRef.current = false;
      setDeletingImage(false);
    }
  };

  return (
    <DashboardLayout
      title={isEdit ? "Edit Product Listing" : "Add New Wholesale Product"}
      subtitle="Configure product details, PKR bulk pricing tiers, stock levels, and validated images."
    >
      <div className="mb-4">
        <Link
          to="/supplier/products"
          className="inline-flex items-center gap-1.5 text-sm font-medium text-brand-700 hover:underline"
        >
          <ArrowLeft className="h-4 w-4" />
          Back to My Products
        </Link>
      </div>

      {loading ? (
        <LoadingSpinner label="Loading product editor..." />
      ) : (
        <form onSubmit={handleSubmit} className="space-y-6">
          {isAdminSuspended && (
            <AlertBanner
              variant="error"
              message={`This product is currently suspended by a platform administrator${
                suspensionReason ? `: ${suspensionReason}` : "."
              } Only an administrator can lift this suspension.`}
            />
          )}
          {error && <AlertBanner variant="error" message={error} />}
          {success && <AlertBanner variant="success" message={success} />}

          <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
            <h2 className="text-base font-bold text-slate-900">
              Product Information
            </h2>
            <div className="mt-4 grid gap-4 sm:grid-cols-2">
              <div className="sm:col-span-2">
                <label
                  htmlFor="prod-name"
                  className="block text-sm font-medium text-slate-700"
                >
                  Product Name *
                </label>
                <input
                  id="prod-name"
                  name="name"
                  type="text"
                  required
                  value={form.name}
                  onChange={handleFieldChange}
                  placeholder="Enterprise Business Laptop 16GB RAM 512GB SSD"
                  className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3.5 py-2.5 text-sm"
                />
              </div>

              <div>
                <label
                  htmlFor="prod-category"
                  className="block text-sm font-medium text-slate-700"
                >
                  Category *
                </label>
                <select
                  id="prod-category"
                  name="category_id"
                  required
                  value={form.category_id}
                  onChange={handleFieldChange}
                  className="mt-1.5 block w-full rounded-lg border border-slate-300 bg-white px-3.5 py-2.5 text-sm"
                >
                  {categories.map((cat) => (
                    <option key={cat.id} value={cat.id}>
                      {cat.name}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label
                  htmlFor="prod-subcategory"
                  className="block text-sm font-medium text-slate-700"
                >
                  Subcategory
                </label>
                <select
                  id="prod-subcategory"
                  name="subcategory_id"
                  value={form.subcategory_id}
                  onChange={handleFieldChange}
                  className="mt-1.5 block w-full rounded-lg border border-slate-300 bg-white px-3.5 py-2.5 text-sm"
                >
                  <option value="">None</option>
                  {subcategories.map((sub) => (
                    <option key={sub.id} value={sub.id}>
                      {sub.name}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label
                  htmlFor="prod-sku"
                  className="block text-sm font-medium text-slate-700"
                >
                  SKU (Unique per supplier)
                </label>
                <input
                  id="prod-sku"
                  name="sku"
                  type="text"
                  value={form.sku}
                  onChange={handleFieldChange}
                  placeholder="LAP-16GB-001"
                  className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3.5 py-2.5 text-sm"
                />
              </div>

              <div>
                <label
                  htmlFor="prod-uom"
                  className="block text-sm font-medium text-slate-700"
                >
                  Unit of Measure *
                </label>
                <input
                  id="prod-uom"
                  name="unit_of_measure"
                  type="text"
                  required
                  value={form.unit_of_measure}
                  onChange={handleFieldChange}
                  placeholder="unit, bag, box, carton"
                  className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3.5 py-2.5 text-sm"
                />
              </div>

              <div className="sm:col-span-2">
                <label
                  htmlFor="prod-description"
                  className="block text-sm font-medium text-slate-700"
                >
                  Detailed Description *
                </label>
                <textarea
                  id="prod-description"
                  name="description"
                  rows={4}
                  required
                  value={form.description}
                  onChange={handleFieldChange}
                  placeholder="Include full technical specifications, warranty terms, and packaging details..."
                  className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3.5 py-2.5 text-sm"
                />
              </div>
            </div>
          </div>

          <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
            <h2 className="text-base font-bold text-slate-900">
              Base Price (PKR) &amp; Inventory
            </h2>
            <div className="mt-4 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <div>
                <label
                  htmlFor="prod-price"
                  className="block text-sm font-medium text-slate-700"
                >
                  Base Price (PKR) *
                </label>
                <input
                  id="prod-price"
                  name="base_price_pkr"
                  type="number"
                  step="0.01"
                  min="0.01"
                  required
                  value={form.base_price_pkr}
                  onChange={handleFieldChange}
                  placeholder="25000.00"
                  className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3.5 py-2.5 text-sm"
                />
              </div>
              <div>
                <label
                  htmlFor="prod-moq"
                  className="block text-sm font-medium text-slate-700"
                >
                  Min Order Qty *
                </label>
                <input
                  id="prod-moq"
                  name="min_order_quantity"
                  type="number"
                  min="1"
                  required
                  value={form.min_order_quantity}
                  onChange={handleFieldChange}
                  className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3.5 py-2.5 text-sm"
                />
              </div>
              <div>
                <label
                  htmlFor="prod-stock"
                  className="block text-sm font-medium text-slate-700"
                >
                  Available Stock *
                </label>
                <input
                  id="prod-stock"
                  name="available_quantity"
                  type="number"
                  min="0"
                  required
                  value={form.available_quantity}
                  onChange={handleFieldChange}
                  className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3.5 py-2.5 text-sm"
                />
              </div>
              <div>
                <label
                  htmlFor="prod-threshold"
                  className="block text-sm font-medium text-slate-700"
                >
                  Low-Stock Alert Threshold
                </label>
                <input
                  id="prod-threshold"
                  name="low_stock_threshold"
                  type="number"
                  min="0"
                  required
                  value={form.low_stock_threshold}
                  onChange={handleFieldChange}
                  className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3.5 py-2.5 text-sm"
                />
              </div>
            </div>
          </div>

          <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h2 className="flex items-center gap-2 text-base font-bold text-slate-900">
                  <Layers className="h-4 w-4 text-brand-700" />
                  Quantity-Based Bulk Pricing Tiers (PKR)
                </h2>
                <p className="mt-0.5 text-xs text-slate-500">
                  Leave Max Qty empty for an open-ended top tier (e.g., 100+).
                  Overlapping ranges are automatically rejected.
                </p>
              </div>
              <button
                type="button"
                onClick={addTierRow}
                className="inline-flex items-center gap-1 rounded-lg border border-brand-600 px-3 py-1.5 text-xs font-semibold text-brand-700 hover:bg-brand-50"
              >
                <Plus className="h-3.5 w-3.5" />
                Add Pricing Tier
              </button>
            </div>

            {tiers.length === 0 ? (
              <p className="mt-4 text-sm text-slate-500">
                No custom bulk tiers configured yet. Buyers will use the base PKR
                price.
              </p>
            ) : (
              <div className="mt-4 space-y-3">
                {tiers.map((row, index) => (
                  <div
                    key={index}
                    className="grid items-end gap-3 rounded-lg border border-slate-200 bg-slate-50 p-3 sm:grid-cols-4"
                  >
                    <div>
                      <label className="block text-xs font-medium text-slate-600">
                        Min Qty *
                      </label>
                      <input
                        type="number"
                        min="1"
                        required
                        aria-label={`Tier ${index + 1} Min Qty`}
                        value={row.min_quantity}
                        onChange={(e) =>
                          updateTierRow(index, "min_quantity", e.target.value)
                        }
                        placeholder="1"
                        className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
                      />
                    </div>
                    <div>
                      <label className="block text-xs font-medium text-slate-600">
                        Max Qty (blank = +)
                      </label>
                      <input
                        type="number"
                        min="1"
                        aria-label={`Tier ${index + 1} Max Qty`}
                        value={row.max_quantity}
                        onChange={(e) =>
                          updateTierRow(index, "max_quantity", e.target.value)
                        }
                        placeholder="49"
                        className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
                      />
                    </div>
                    <div>
                      <label className="block text-xs font-medium text-slate-600">
                        Unit Price (PKR) *
                      </label>
                      <input
                        type="number"
                        step="0.01"
                        min="0.01"
                        required
                        aria-label={`Tier ${index + 1} Unit Price PKR`}
                        value={row.unit_price_pkr}
                        onChange={(e) =>
                          updateTierRow(index, "unit_price_pkr", e.target.value)
                        }
                        placeholder="23500.00"
                        className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
                      />
                    </div>
                    <div className="flex justify-end">
                      <button
                        type="button"
                        onClick={() => removeTierRow(index)}
                        className="inline-flex items-center gap-1 rounded-lg border border-red-200 bg-white px-3 py-2 text-xs font-semibold text-red-700 hover:bg-red-50"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                        Remove
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h2 className="flex items-center gap-2 text-base font-bold text-slate-900">
                  <ImagePlus className="h-4 w-4 text-brand-700" />
                  Product Images (JPEG, PNG, WEBP · Max 5 MB)
                </h2>
                <p className="mt-0.5 text-xs text-slate-500">
                  Validated server-side by binary signature and MIME type.
                </p>
              </div>
              <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-xs font-semibold text-slate-800 hover:bg-slate-50">
                <ImagePlus className="h-4 w-4" />
                {uploadingImage ? "Uploading..." : "Upload Image"}
                <input
                  type="file"
                  accept="image/jpeg,image/png,image/webp"
                  onChange={handleImageFileSelect}
                  disabled={uploadingImage}
                  className="hidden"
                />
              </label>
            </div>

            {!isEdit && pendingFiles.length > 0 && (
              <ul className="mt-3 space-y-1 text-xs text-slate-600">
                {pendingFiles.map((file, idx) => (
                  <li key={`${file.name}-${idx}`}>
                    Queued for upload on save: <strong>{file.name}</strong>
                  </li>
                ))}
              </ul>
            )}

            {images.length > 0 && activeProductId && (
              <div className="mt-4 grid grid-cols-2 gap-4 sm:grid-cols-4">
                {images.map((img) => (
                  <div
                    key={img.id}
                    className="overflow-hidden rounded-lg border border-slate-200 bg-slate-50"
                  >
                    <div className="aspect-[4/3] w-full">
                      <AuthenticatedImage
                        apiPath={`/supplier/products/${activeProductId}/images/${img.id}/content`}
                        alt={img.original_filename}
                      />
                    </div>
                    <div className="flex items-center justify-between p-2 text-xs">
                      <span className="truncate text-slate-600">
                        {img.is_primary ? "Primary" : img.original_filename}
                      </span>
                      <button
                        type="button"
                        disabled={deletingImage}
                        aria-label={`Delete image ${img.original_filename}`}
                        onClick={() => handleDeleteImage(img.id)}
                        className="rounded px-1 py-1 text-red-700 hover:underline disabled:opacity-50"
                      >
                        Delete
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="flex justify-end gap-3">
            <Link
              to="/supplier/products"
              className="rounded-lg border border-slate-300 bg-white px-5 py-2.5 text-sm font-semibold text-slate-700 hover:bg-slate-50"
            >
              Cancel
            </Link>
            <button
              type="submit"
              disabled={saving}
              className="inline-flex items-center gap-2 rounded-lg bg-brand-700 px-6 py-2.5 text-sm font-semibold text-white shadow-sm hover:bg-brand-800 disabled:opacity-50"
            >
              <Save className="h-4 w-4" />
              {saving
                ? "Saving..."
                : isEdit
                  ? "Save Product Changes"
                  : "Publish Product"}
            </button>
          </div>
        </form>
      )}
    </DashboardLayout>
  );
}
