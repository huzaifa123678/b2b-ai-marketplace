import { expect, test } from "@playwright/test";

const tag = Date.now().toString();
const supplierEmail = `e2e.s3a.supplier.${tag}@example.com`;
const buyerEmail = `e2e.s3a.buyer.${tag}@example.com`;
const supplierCompany = `Ravi Industrial ${tag}`;
const buyerCompany = `Crescent Procurement ${tag}`;
const productName = `Heavy Duty Inverter ${tag}`;

test.describe("Stage 3A RFQ End-to-End Journey", () => {
  test("Buyer submits RFQ from product page, Supplier reviews and declines it, and persisted status updates for both roles", async ({
    page,
  }) => {
    // 1. Register Supplier & publish a product
    await page.goto("/register/supplier");
    await page.getByLabel(/Primary Contact Name/i).fill("Stage3A Supplier");
    await page.getByLabel(/Business Email/i).fill(supplierEmail);
    await page.getByLabel(/Password/i).fill("Supplier3APass123");
    await page
      .getByLabel(/Company \/ Organization Name/i)
      .fill(supplierCompany);
    await page.getByLabel(/City/i).fill("Karachi");
    await page.getByLabel(/Country/i).fill("Pakistan");
    await page
      .getByRole("button", { name: /Create Supplier Account/i })
      .click();

    await expect(page).toHaveURL(/\/supplier\/dashboard/);

    await page.getByRole("link", { name: /Add Product/i }).click();
    await expect(page).toHaveURL(/\/supplier\/products\/new/);

    await page.getByLabel(/Product Name/i).fill(productName);
    await page.getByLabel(/SKU/i).fill(`INV-${tag}`);
    await page
      .getByLabel(/Detailed Description/i)
      .fill("Industrial 10kW solar hybrid inverter for wholesale commercial projects.");
    await page.getByLabel(/Base Price \(PKR\)/i).fill("16000.00");
    await page.getByLabel(/Min Order Qty/i).fill("10");
    await page.getByLabel(/Available Stock/i).fill("120");
    await page.getByRole("button", { name: /Publish Product/i }).click();
    await expect(page).toHaveURL(/\/supplier\/products\/.+\/edit/);

    // Logout Supplier
    await page.getByRole("button", { name: /Logout/i }).click();
    await expect(page).toHaveURL(/\/login/);

    // 2. Register Buyer & locate the published product
    await page.goto("/register/buyer");
    await page.getByLabel(/Full Name/i).fill("Stage3A Buyer");
    await page.getByLabel(/Work Email/i).fill(buyerEmail);
    await page.getByLabel(/Password/i).fill("Buyer3APass123");
    await page.getByLabel(/Company Name/i).fill(buyerCompany);
    await page.getByRole("button", { name: /Create Buyer Account/i }).click();

    await expect(page).toHaveURL(/\/buyer\/dashboard/);
    await page.getByRole("link", { name: /Browse Marketplace/i }).click();
    await expect(page).toHaveURL(/\/marketplace/);

    await page.getByLabel(/Search products/i).fill(productName);
    await expect(page.getByText(productName)).toBeVisible();
    await page
      .getByRole("link", { name: /View Bulk Pricing & Details/i })
      .first()
      .click();
    await expect(page).toHaveURL(/\/marketplace\/products\//);

    // 3. Submit RFQ directly from Product Detail page
    await page.getByLabel(/RFQ Quantity/i).fill("40");
    await page.getByLabel(/Target Unit Price/i).fill("14500.00");
    await page.getByLabel(/Delivery City/i).fill("Lahore");
    await page
      .getByLabel(/Specifications & Delivery Requirements/i)
      .fill("Need 40 inverters palletized with warranty certificates delivered to Lahore.");
    await page.getByRole("button", { name: /^Submit RFQ$/i }).click();

    await expect(page.getByText(/submitted with status OPEN/i)).toBeVisible();

    // 4. Navigate to Buyer RFQs & verify persistence across reload
    await page.getByRole("link", { name: /View My RFQs/i }).click();
    await expect(page).toHaveURL(/\/buyer\/rfqs/);
    await expect(page.getByText(productName)).toBeVisible();
    await expect(page.getByText("OPEN", { exact: true })).toBeVisible();

    await page.reload();
    await expect(page.getByText(productName)).toBeVisible();
    await expect(page.getByText(/Rs\. 14,500/i)).toBeVisible();

    // Logout Buyer
    await page.getByRole("button", { name: /Logout/i }).click();
    await expect(page).toHaveURL(/\/login/);

    // 5. Log in as Supplier, view incoming RFQ, and decline with reason
    await page.getByLabel(/Business Email/i).fill(supplierEmail);
    await page.getByLabel(/Password/i).fill("Supplier3APass123");
    await page.getByRole("button", { name: /Sign In/i }).click();
    await expect(page).toHaveURL(/\/supplier\/dashboard/);

    await page.getByRole("link", { name: /Incoming RFQs/i }).click();
    await expect(page).toHaveURL(/\/supplier\/rfqs/);
    await expect(page.getByText(productName)).toBeVisible();
    await expect(page.getByText(buyerCompany)).toBeVisible();

    await page.getByRole("button", { name: /Decline RFQ/i }).click();
    await page
      .getByLabel(/Decline Reason/i)
      .fill("Custom delivery window unavailable this month");
    await page.getByRole("button", { name: /Confirm Decline/i }).click();

    await expect(page.getByText("DECLINED", { exact: true })).toBeVisible();
    await expect(
      page.getByText(/Custom delivery window unavailable this month/i)
    ).toBeVisible();

    await page.reload();
    await expect(page.getByText("DECLINED", { exact: true })).toBeVisible();

    // 6. Log back in as Buyer & confirm DECLINED status + reason persisted
    await page.getByRole("button", { name: /Logout/i }).click();
    await expect(page).toHaveURL(/\/login/);

    await page.getByLabel(/Business Email/i).fill(buyerEmail);
    await page.getByLabel(/Password/i).fill("Buyer3APass123");
    await page.getByRole("button", { name: /Sign In/i }).click();
    await expect(page).toHaveURL(/\/buyer\/dashboard/);

    await page.getByRole("link", { name: /My RFQs/i }).click();
    await expect(page).toHaveURL(/\/buyer\/rfqs/);
    await expect(page.getByText("DECLINED", { exact: true })).toBeVisible();
    await expect(
      page.getByText(/Custom delivery window unavailable this month/i)
    ).toBeVisible();
  });
});
