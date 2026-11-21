import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AppRoutes } from "../App";
import { AuthProvider } from "../context/AuthContext";

function mockJsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderApp(initialEntries: string[]) {
  return render(
    <MemoryRouter initialEntries={initialEntries}>
      <AuthProvider>
        <AppRoutes />
      </AuthProvider>
    </MemoryRouter>
  );
}

const sampleProduct = {
  id: "aaaa1111-1111-4111-8111-111111111111",
  supplier_id: "bbbb2222-2222-4222-8222-222222222222",
  supplier: {
    id: "bbbb2222-2222-4222-8222-222222222222",
    company_name: "TechSource PK",
    business_type: "Manufacturer",
    city: "Karachi",
    country: "Pakistan",
    verification_status: "PENDING",
  },
  category_id: "10000000-0000-4000-8000-000000000001",
  category_name: "Electronics & IT",
  subcategory_id: "10000000-0000-4000-8000-000000000101",
  subcategory_name: "Business Laptops",
  sku: "LAP-16GB",
  name: "Enterprise Laptop 16GB SSD",
  description: "Wholesale business laptops with 16GB RAM and 512GB NVMe SSD.",
  unit_of_measure: "unit",
  currency: "PKR",
  base_price_pkr: "25000.00",
  lowest_unit_price_pkr: "22000.00",
  min_order_quantity: 1,
  is_active: true,
  is_admin_suspended: false,
  admin_suspension_reason: null,
  inventory: {
    available_quantity: 150,
    reserved_quantity: 0,
    low_stock_threshold: 20,
    stock_status: "IN_STOCK",
  },
  pricing_tiers: [
    {
      id: "t1",
      min_quantity: 1,
      max_quantity: 49,
      unit_price_pkr: "25000.00",
      label: "1–49 units",
    },
    {
      id: "t2",
      min_quantity: 50,
      max_quantity: 99,
      unit_price_pkr: "23500.00",
      label: "50–99 units",
    },
    {
      id: "t3",
      min_quantity: 100,
      max_quantity: null,
      unit_price_pkr: "22000.00",
      label: "100+ units",
    },
  ],
  images: [],
  created_at: "2026-11-21T00:00:00Z",
  updated_at: "2026-11-21T00:00:00Z",
};

describe("Stage 2 Marketplace & Inventory UI workflows", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("renders Buyer Marketplace Catalog with PKR pricing and bulk tier indicator", async () => {
    window.localStorage.setItem("nexusb2b_access_token", "buyer-token");
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/auth/me")) {
        return mockJsonResponse({
          id: "u1",
          email: "buyer@acme.com",
          full_name: "Ayesha Khan",
          role: "BUYER",
          is_active: true,
          created_at: "2026-11-21T00:00:00Z",
          last_login_at: null,
        });
      }
      if (url.endsWith("/categories")) {
        return mockJsonResponse([
          {
            id: "10000000-0000-4000-8000-000000000001",
            name: "Electronics & IT",
            slug: "electronics-it",
            parent_id: null,
            description: null,
            is_active: true,
            subcategories: [],
          },
        ]);
      }
      if (url.endsWith("/marketplace/suppliers")) {
        return mockJsonResponse([
          {
            id: "bbbb2222-2222-4222-8222-222222222222",
            company_name: "TechSource PK",
            business_type: "Manufacturer",
            city: "Karachi",
            country: "Pakistan",
            verification_status: "PENDING",
            active_products_count: 1,
          },
        ]);
      }
      if (url.includes("/marketplace/products")) {
        return mockJsonResponse({
          items: [sampleProduct],
          total: 1,
          page: 1,
          page_size: 9,
          total_pages: 1,
        });
      }
      return mockJsonResponse({ detail: "Not found" }, 404);
    });

    renderApp(["/marketplace"]);

    expect(
      await screen.findByText("Enterprise Laptop 16GB SSD")
    ).toBeInTheDocument();
    expect(screen.getByText("Rs. 25,000")).toBeInTheDocument();
    expect(screen.getByText("From Rs. 22,000")).toBeInTheDocument();
    expect(screen.getByText("150 in stock")).toBeInTheDocument();
  });

  it("recalculates PKR bulk pricing on backend when buyer changes quantity", async () => {
    window.localStorage.setItem("nexusb2b_access_token", "buyer-token");
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.endsWith("/auth/me")) {
        return mockJsonResponse({
          id: "u1",
          email: "buyer@acme.com",
          full_name: "Ayesha Khan",
          role: "BUYER",
          is_active: true,
          created_at: "2026-11-21T00:00:00Z",
          last_login_at: null,
        });
      }
      if (url.endsWith(`/marketplace/products/${sampleProduct.id}`)) {
        return mockJsonResponse(sampleProduct);
      }
      if (url.endsWith(`/marketplace/products/${sampleProduct.id}/calculate-price`)) {
        const body = JSON.parse(String(init?.body || "{}"));
        if (body.quantity > 150) {
          return mockJsonResponse(
            { detail: "Requested quantity (200) exceeds available stock (150)." },
            400
          );
        }
        if (body.quantity >= 50) {
          return mockJsonResponse({
            product_id: sampleProduct.id,
            currency: "PKR",
            quantity: body.quantity,
            unit_price_pkr: "23500.00",
            total_amount_pkr: "1175000.00",
            base_unit_price_pkr: "25000.00",
            savings_pkr: "75000.00",
            applied_tier_id: "t2",
            applied_tier_label: "50–99 units",
            available_stock: 150,
          });
        }
        return mockJsonResponse({
          product_id: sampleProduct.id,
          currency: "PKR",
          quantity: 1,
          unit_price_pkr: "25000.00",
          total_amount_pkr: "25000.00",
          base_unit_price_pkr: "25000.00",
          savings_pkr: "0.00",
          applied_tier_id: "t1",
          applied_tier_label: "1–49 units",
          available_stock: 150,
        });
      }
      return mockJsonResponse({ detail: "Not found" }, 404);
    });

    const user = userEvent.setup();
    renderApp([`/marketplace/products/${sampleProduct.id}`]);

    expect(
      await screen.findByTestId("bulk-total-amount")
    ).toHaveTextContent("Rs. 25,000");

    const qtyInput = screen.getByLabelText(/Select Quantity/i);
    await user.clear(qtyInput);
    await user.type(qtyInput, "50");

    await waitFor(() => {
      expect(screen.getByTestId("bulk-total-amount")).toHaveTextContent(
        "Rs. 1,175,000"
      );
    });
    expect(screen.getByText("Rs. 75,000")).toBeInTheDocument();

    // Exceeding available stock surfaces backend error
    await user.clear(qtyInput);
    await user.type(qtyInput, "200");

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(
        /exceeds available stock/i
      );
    });
  });

  it("lets supplier update inventory quantities from Supplier Inventory Dashboard", async () => {
    window.localStorage.setItem("nexusb2b_access_token", "supplier-token");
    const fetchMock = vi
      .spyOn(globalThis, "fetch")
      .mockImplementation(async (input, init) => {
        const url = String(input);
        if (url.endsWith("/auth/me")) {
          return mockJsonResponse({
            id: "s1",
            email: "sales@techsource.com",
            full_name: "Bilal Ahmed",
            role: "SUPPLIER",
            is_active: true,
            created_at: "2026-11-21T00:00:00Z",
            last_login_at: null,
          });
        }
        if (url.includes("/supplier/inventory")) {
          return mockJsonResponse({
            metrics: {
              total_products: 1,
              active_products: 1,
              total_available_units: 8,
              low_stock_products: 1,
              out_of_stock_products: 0,
            },
            items: [
              {
                product_id: sampleProduct.id,
                name: sampleProduct.name,
                sku: "LAP-16GB",
                category_name: "Electronics & IT",
                is_active: true,
                base_price_pkr: "25000.00",
                available_quantity: 8,
                reserved_quantity: 0,
                low_stock_threshold: 10,
                stock_status: "LOW_STOCK",
                updated_at: "2026-11-21T00:00:00Z",
              },
            ],
          });
        }
        if (
          url.endsWith(`/supplier/products/${sampleProduct.id}/inventory`) &&
          init?.method === "PUT"
        ) {
          return mockJsonResponse(sampleProduct);
        }
        return mockJsonResponse({ detail: "Not found" }, 404);
      });

    const user = userEvent.setup();
    renderApp(["/supplier/inventory"]);

    expect(
      await screen.findByText("Enterprise Laptop 16GB SSD")
    ).toBeInTheDocument();

    const stockInput = screen.getByLabelText(
      /Available stock for Enterprise Laptop 16GB SSD/i
    );
    await user.clear(stockInput);
    await user.type(stockInput, "75");
    await user.click(screen.getByRole("button", { name: /^Save$/i }));

    await waitFor(() => {
      expect(
        screen.getByText(/Inventory updated in PostgreSQL/i)
      ).toBeInTheDocument();
    });
    expect(
      fetchMock.mock.calls.some(
        ([u, i]) =>
          String(u).includes("/inventory") && i?.method === "PUT"
      )
    ).toBe(true);
  });

  it("hides Reactivate button and displays Suspended by Admin for admin-moderated listings", async () => {
    window.localStorage.setItem("nexusb2b_access_token", "supplier-token");
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/auth/me")) {
        return mockJsonResponse({
          id: "s1",
          email: "sales@techsource.com",
          full_name: "Bilal Ahmed",
          role: "SUPPLIER",
          is_active: true,
          created_at: "2026-11-21T00:00:00Z",
          last_login_at: null,
        });
      }
      if (url.includes("/supplier/products")) {
        return mockJsonResponse({
          items: [
            {
              ...sampleProduct,
              is_active: true,
              is_admin_suspended: true,
              admin_suspension_reason: "Compliance review",
            },
          ],
          total: 1,
          page: 1,
          page_size: 30,
          total_pages: 1,
        });
      }
      return mockJsonResponse({ detail: "Not found" }, 404);
    });

    renderApp(["/supplier/products"]);

    expect(
      await screen.findByText("Suspended by Admin")
    ).toBeInTheDocument();
    expect(screen.getByText("Locked by Admin")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /Reactivate/i })
    ).not.toBeInTheDocument();
  });

  it("submits product details, stock, and pricing tiers in one atomic PUT on edit", async () => {
    window.localStorage.setItem("nexusb2b_access_token", "supplier-token");
    const fetchMock = vi
      .spyOn(globalThis, "fetch")
      .mockImplementation(async (input, init) => {
        const url = String(input);
        if (url.endsWith("/auth/me")) {
          return mockJsonResponse({
            id: "s1",
            email: "sales@techsource.com",
            full_name: "Bilal Ahmed",
            role: "SUPPLIER",
            is_active: true,
            created_at: "2026-11-21T00:00:00Z",
            last_login_at: null,
          });
        }
        if (url.endsWith("/categories")) {
          return mockJsonResponse([
            {
              id: sampleProduct.category_id,
              name: "Electronics & IT",
              slug: "electronics-it",
              parent_id: null,
              description: null,
              is_active: true,
              subcategories: [
                {
                  id: sampleProduct.subcategory_id,
                  name: "Business Laptops",
                  slug: "business-laptops",
                  parent_id: sampleProduct.category_id,
                  description: null,
                  is_active: true,
                },
              ],
            },
          ]);
        }
        if (url.endsWith(`/supplier/products/${sampleProduct.id}`)) {
          if (init?.method === "PUT") {
            return mockJsonResponse({
              ...sampleProduct,
              name: "Atomic Updated Laptop",
            });
          }
          return mockJsonResponse(sampleProduct);
        }
        return mockJsonResponse({ detail: "Not found" }, 404);
      });

    const user = userEvent.setup();
    renderApp([`/supplier/products/${sampleProduct.id}/edit`]);

    const nameInput = await screen.findByLabelText(/Product Name/i);
    await user.clear(nameInput);
    await user.type(nameInput, "Atomic Updated Laptop");

    await user.click(
      screen.getByRole("button", { name: /Save Product Changes/i })
    );

    expect(
      await screen.findByText(/saved atomically to PostgreSQL/i)
    ).toBeInTheDocument();

    const putCalls = fetchMock.mock.calls.filter(
      ([, init]) => init?.method === "PUT"
    );
    expect(putCalls).toHaveLength(1);
    const sentBody = JSON.parse(String(putCalls[0][1]?.body));
    expect(sentBody.name).toBe("Atomic Updated Laptop");
    expect(sentBody.available_quantity).toBe(150);
    expect(Array.isArray(sentBody.pricing_tiers)).toBe(true);
  });
});
