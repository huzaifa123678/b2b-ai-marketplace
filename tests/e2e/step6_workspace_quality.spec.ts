import { randomUUID } from "node:crypto";
import { createRequire } from "node:module";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

const apiBase = process.env.VITE_API_BASE_URL || "http://127.0.0.1:8000/api/v1";
const requireFromWorkspace = createRequire(`${process.cwd()}/package.json`);
const axe = requireFromWorkspace.resolve("axe-core/axe.min.js");

async function createAccount(
  request: APIRequestContext,
  role: "buyer" | "supplier",
  companyName = "Step 6 Workplace Quality Fixture",
): Promise<string> {
  const response = await request.post(`${apiBase}/auth/register/${role}`, {
    data: {
      email: `step6.${role}.${randomUUID()}@example.com`,
      password: "SyntheticStep6Pass123",
      full_name: "Industrial Procurement Team Supervisor",
      company_name: companyName,
      city: "Lahore",
      country: "Pakistan",
    },
  });
  expect(response.status()).toBe(201);
  const { access_token: token } = await response.json();
  return token;
}

async function register(page: Page, request: APIRequestContext, role: "buyer" | "supplier") {
  const token = await createAccount(request, role);
  await page.addInitScript((value) => localStorage.setItem("nexusb2b_access_token", value), token);
  return token;
}

async function expectDocumentToFit(page: Page, location: string) {
  const { content, viewport } = await page.evaluate(() => ({
    content: document.documentElement.scrollWidth,
    viewport: document.documentElement.clientWidth,
  }));
  expect(content, `${location} horizontally overflows at ${viewport}px`).toBeLessThanOrEqual(viewport);
}

test("supplier navigation and forms fit and remain operable across mobile to desktop widths", async ({ page, request }) => {
  await register(page, request, "supplier");
  await page.goto("/supplier/dashboard");
  await expect(page.getByTestId("supplier-kpi-orders")).toBeVisible();
  for (const width of [360, 390, 768, 1024, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    await expectDocumentToFit(page, "supplier dashboard");
    const toggle = page.getByRole("button", { name: "Toggle navigation menu" });
    if (await toggle.isVisible()) {
      await toggle.click();
      await expect(page.getByRole("button", { name: "Logout" })).toBeVisible();
      await expectDocumentToFit(page, "expanded supplier navigation");
      await toggle.click();
    } else {
      const logout = await page.getByRole("button", { name: "Logout" }).boundingBox();
      expect(logout).not.toBeNull();
      expect(logout!.x + logout!.width).toBeLessThanOrEqual(width);
    }
  }
  await page.goto("/supplier/products/new");
  await expect(page.getByLabel("Product Name")).toBeVisible();
  for (const width of [360, 390, 768, 1024, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    await expectDocumentToFit(page, "supplier product form");
    await expect(page.getByRole("button", { name: "Publish Product" })).toBeVisible();
  }
});

test("mobile navigation closes on Escape and returns focus to its trigger", async ({ page, request }) => {
  await register(page, request, "buyer");
  await page.setViewportSize({ width: 390, height: 850 });
  await page.goto("/buyer/dashboard");
  await expect(page.getByTestId("buyer-kpi-orders")).toBeVisible();
  const toggle = page.getByRole("button", { name: "Toggle navigation menu" });
  await toggle.focus();
  await page.keyboard.press("Enter");
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
  await page.keyboard.press("Tab");
  await expect(page.getByRole("link", { name: "Dashboard", exact: true })).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await expect(toggle).toBeFocused();
});

test("buyer dashboard has no automated WCAG A or AA violations in the mobile empty state", async ({ page, request }) => {
  await register(page, request, "buyer");
  await page.setViewportSize({ width: 390, height: 850 });
  await page.goto("/buyer/dashboard");
  await expect(page.getByTestId("buyer-kpi-orders")).toBeVisible();
  await page.addScriptTag({ path: axe });
  const violations = await page.evaluate(async () => {
    const engine = (window as Window & { axe?: typeof import("axe-core") }).axe!;
    const results = await engine.run({
      runOnly: { type: "tag", values: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"] },
    });
    return results.violations.map(({ id, nodes }) => ({ id, targets: nodes.map((node) => node.target.join(" ")) }));
  });
  expect(violations).toEqual([]);
});

async function createProduct(request: APIRequestContext, token: string) {
  const suffix = randomUUID().slice(0, 8);
  const response = await request.post(`${apiBase}/supplier/products`, {
    headers: { Authorization: `Bearer ${token}` },
    data: {
      category_id: "10000000-0000-4000-8000-000000000001",
      name: `Step 6 Industrial Switch ${suffix}`, sku: `S6-${suffix}`,
      description: "A synthetic industrial networking switch for Step 6 browser tests.",
      unit_of_measure: "unit", base_price_pkr: "125.00", min_order_quantity: 1,
      available_quantity: 100, low_stock_threshold: 10,
    },
  });
  expect(response.status()).toBe(201);
  return response.json();
}

test("populated buyer catalog, RFQ, comparison and tracking views fit the tested widths", async ({ page, request }) => {
  const buyer = await register(page, request, "buyer");
  const supplierName = "International Corporation for Industrial Procurement and Distribution Warehouse Fixtures";
  const supplier = await createAccount(request, "supplier", supplierName);
  const product = await createProduct(request, supplier);
  const create = async (path: string, token: string, data = {}, expectedStatus = 201) => {
    const response = await request.post(`${apiBase}${path}`, {
      headers: { Authorization: `Bearer ${token}` }, data,
    });
    expect(response.status()).toBe(expectedStatus);
    return response.json();
  };
  const rfq = await create("/buyer/rfqs", buyer, {
    product_id: product.id, requested_quantity: 10, requirements: "Ten units for browser viewport verification.",
  });
  const quote = await create(`/supplier/rfqs/${rfq.id}/quotations`, supplier, {
    quoted_quantity: 10, unit_price_pkr: "125.00", delivery_lead_time_days: 3,
  });
  await create(`/buyer/quotations/${quote.id}/accept`, buyer, {}, 200);
  const order = await create(`/buyer/quotations/${quote.id}/orders`, buyer);

  for (const [path, result] of [
    ["/marketplace", product.name],
    [`/marketplace/products/${product.id}`, product.name],
    ["/buyer/rfqs", rfq.rfq_number],
    [`/buyer/quotations?rfq_id=${rfq.id}`, "Supplier Offer Comparison"],
    [`/buyer/orders/${order.id}`, order.order_number],
  ]) {
    await page.goto(path);
    await expect(page.getByText(result, { exact: !result.startsWith("Supplier Offer Comparison") }).first()).toBeVisible();
    if (path === "/marketplace") {
      const supplierFilter = page.getByRole("combobox", { name: "Filter by supplier" });
      await expect(supplierFilter.getByRole("option", { name: `${supplierName} (1)` })).toBeAttached();
    }
    for (const width of [360, 390, 768, 1024, 1440]) {
      await page.setViewportSize({ width, height: 900 });
      await expectDocumentToFit(page, path);
    }
  }
  await expect(page.getByTestId("timeline-step-confirmed")).toBeVisible();
  await page.goBack();
  await expect(page.getByText(/Supplier Offer Comparison/)).toBeVisible();
  await page.goForward();
  await expect(page.getByTestId("timeline-step-confirmed")).toBeVisible();
  await page.goto("/supplier/dashboard");
  await expect(page).toHaveURL(/\/unauthorized$/);
});

test("administrator can review the directory, create a category and moderate a product on mobile", async ({ page, request }) => {
  const email = process.env.E2E_ADMIN_EMAIL;
  const password = process.env.E2E_ADMIN_PASSWORD;
  test.skip(!email || !password, "Requires a disposable bootstrap administrator");
  const product = await createProduct(request, await createAccount(request, "supplier"));
  await page.setViewportSize({ width: 390, height: 850 });
  await page.goto("/login");
  await page.getByLabel("Business Email").fill(email!);
  await page.getByLabel("Password").fill(password!);
  await page.getByRole("button", { name: "Sign In" }).click();
  await expect(page).toHaveURL(/\/admin\/dashboard$/);
  await page.getByRole("tab", { name: /^Suppliers/ }).click();
  await expect(page.getByRole("table")).toBeVisible();
  await expectDocumentToFit(page, "administrator directory");

  await page.goto("/admin/catalog");
  await page.getByRole("tab", { name: /^Categories/ }).click();
  const category = `Step 6 Industrial Procurement and Distribution Warehouse Fixture Category ${randomUUID().slice(0, 8)}`;
  await page.getByRole("textbox", { name: "New category name" }).fill(category);
  await page.getByRole("button", { name: "Add Category" }).click();
  await expect(page.getByRole("status").filter({ hasText: "Category created successfully" })).toBeVisible();
  await expect(page.getByText(category, { exact: true })).toBeVisible();
  const parentCategory = page.getByRole("combobox", { name: "Parent category" });
  await expect(parentCategory.getByRole("option", { name: `Subcategory of: ${category}` })).toBeAttached();
  await expectDocumentToFit(page, "administrator category form");

  await page.getByRole("tab", { name: /^Products/ }).click();
  const row = page.getByRole("row").filter({ hasText: product.name });
  await row.getByRole("button", { name: "Suspend", exact: true }).click();
  await expect(page.getByRole("status").filter({ hasText: "Product suspended by administrator" })).toBeVisible();
  await expect(row.getByRole("button", { name: "Lift Suspension", exact: true })).toBeVisible();
  await expectDocumentToFit(page, "administrator moderation table");
});
