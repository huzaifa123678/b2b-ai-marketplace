import { randomUUID } from "node:crypto";
import { expect, test } from "@playwright/test";

const apiBase = process.env.VITE_API_BASE_URL || "http://127.0.0.1:8000/api/v1";

test("buyer invites suppliers on creation and after quoting, then compares their offers", async ({
  page, request,
}) => {
  const tag = randomUUID().slice(0, 8);
  const password = "SyntheticStage3B123";

  const register = async (role: "buyer" | "supplier", name: string) => {
    const email = `round2.${name}.${tag}@example.com`;
    const company = `Synthetic ${name} ${tag}`;
    const res = await request.post(`${apiBase}/auth/register/${role}`, {
      data: {
        email,
        password,
        full_name: "Synthetic Quotation Reviewer",
        company_name: company,
        city: "Lahore",
        country: "Pakistan",
        ...(role === "supplier" ? { business_type: "Manufacturer" } : {}),
      },
    });
    expect(res.status()).toBe(201);
    return { email, company, headers: { Authorization: `Bearer ${(await res.json()).access_token}` } };
  };

  const primary = await register("supplier", "Primary");
  const first = await register("supplier", "First");
  const second = await register("supplier", "Second");
  const buyer = await register("buyer", "Buyer");
  const productName = `Synthetic Switch ${tag}`;
  const productResponse = await request.post(`${apiBase}/supplier/products`, {
    headers: primary.headers,
    data: {
      name: productName,
      sku: `F2-${tag}`,
      description: "Synthetic switch for browser invitation verification.",
      category_id: "10000000-0000-4000-8000-000000000001",
      unit_of_measure: "unit",
      base_price_pkr: "100.00",
      min_order_quantity: 1,
      available_quantity: 100,
      low_stock_threshold: 5,
    },
  });
  expect(productResponse.status()).toBe(201);
  const product = await productResponse.json();

  await page.goto("/login");
  await page.getByLabel(/Business Email/i).fill(buyer.email);
  await page.getByLabel(/Password/i).fill(password);
  await page.getByRole("button", { name: "Sign In" }).click();
  await expect(page).toHaveURL(/\/buyer\/dashboard/);
  await page.goto(`/marketplace/products/${product.id}`);
  await page.getByRole("checkbox", { name: new RegExp(first.company) }).check();
  await page.getByLabel(/RFQ Quantity/i).fill("25");
  await page.getByLabel(/Specifications & Delivery Requirements/i).fill(
    "Synthetic comparison request for 25 switches.",
  );
  const creation = page.waitForResponse((res) =>
    res.url() === `${apiBase}/buyer/rfqs` && res.request().method() === "POST"
  );
  await page.getByRole("button", { name: "Submit RFQ", exact: true }).click();
  const created = await creation;
  expect(created.status()).toBe(201);
  const rfq = await created.json();
  expect(rfq.eligible_supplier_ids).toHaveLength(2);

  const quoteUrl = `${apiBase}/supplier/rfqs/${rfq.id}/quotations`;
  const secondBefore = await request.get(`${apiBase}/supplier/rfqs/${rfq.id}`, {
    headers: second.headers,
  });
  expect(secondBefore.status()).toBe(403);
  const firstOffer = await request.post(quoteUrl, {
    headers: first.headers,
    data: { quoted_quantity: 25, unit_price_pkr: "0.60", delivery_lead_time_days: 2 },
  });
  expect(firstOffer.status()).toBe(201);

  await page.goto("/buyer/rfqs");
  const card = page.getByTestId(`buyer-rfq-card-${rfq.rfq_number}`);
  await expect(card.getByText("QUOTED", { exact: true })).toBeVisible();
  await card.getByRole("button", { name: "Invite Suppliers" }).click();
  await card.getByRole("checkbox", { name: new RegExp(second.company) }).check();
  await card.getByRole("button", { name: "Send Invitations" }).click();
  await expect(card.getByText("3 eligible suppliers")).toBeVisible();
  const secondOffer = await request.post(quoteUrl, {
    headers: second.headers,
    data: { quoted_quantity: 25, unit_price_pkr: ".50", delivery_lead_time_days: 3 },
  });
  expect(secondOffer.status()).toBe(201);
  expect((await secondOffer.json()).total_price_pkr).toBe("12.50");

  await card.getByRole("link", { name: "Compare Quotations" }).click();
  await page.getByRole("button", { name: "Pending", exact: true }).click();
  const fastest = page.getByRole("row").filter({ hasText: first.company });
  const cheapest = page.getByRole("row").filter({ hasText: second.company });
  await expect(fastest.getByText("Fastest", { exact: true })).toBeVisible();
  await expect(cheapest.getByText("Lowest", { exact: true })).toBeVisible();
  await expect(page.getByRole("combobox", { name: "Compare by RFQ" })).toHaveValue(rfq.id);
  await page.getByRole("link", { name: "Quotations", exact: true }).click();
  await expect(page.getByRole("combobox", { name: "Compare by RFQ" })).toHaveValue("");
  await page.goBack();
  await expect(page.getByRole("combobox", { name: "Compare by RFQ" })).toHaveValue(rfq.id);
});
