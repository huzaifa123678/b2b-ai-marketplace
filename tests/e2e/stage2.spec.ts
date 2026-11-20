import { expect, test } from "@playwright/test";

// Minimal valid 1x1 teal PNG binary (base64) for real multipart upload testing
const VALID_PNG_BUFFER = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M/wHwAEBgIApD5fRAAAAABJRU5ErkJggg==",
  "base64"
);

const tag = Date.now().toString();
const supplierEmail = `e2e.s2.supplier.${tag}@example.com`;
const buyerEmail = `e2e.s2.buyer.${tag}@example.com`;
const productName = `ProBook B2B Laptop ${tag}`;

test.describe("Stage 2 Marketplace, Bulk Pricing, Inventory & Image E2E", () => {
  test("Supplier publishes product with bulk pricing & image; Buyer searches, calculates bulk PKR price, and views storefront", async ({
    page,
  }) => {
    // 1. Register Supplier
    await page.goto("/register/supplier");
    await page.getByLabel(/Primary Contact Name/i).fill("Stage2 Supplier Rep");
    await page.getByLabel(/Business Email/i).fill(supplierEmail);
    await page.getByLabel(/Password/i).fill("SupplierS2Pass123");
    await page
      .getByLabel(/Company \/ Organization Name/i)
      .fill(`Nexus Hardware ${tag}`);
    await page.getByLabel(/City/i).fill("Lahore");
    await page.getByLabel(/Country/i).fill("Pakistan");
    await page
      .getByRole("button", { name: /Create Supplier Account/i })
      .click();

    await expect(page).toHaveURL(/\/supplier\/dashboard/);

    // 2. Navigate to Add New Product and configure PKR price, stock, and 3 bulk tiers
    await page.getByRole("link", { name: /Add Product/i }).click();
    await expect(page).toHaveURL(/\/supplier\/products\/new/);

    await page.getByLabel(/Product Name/i).fill(productName);
    await page.getByLabel(/SKU/i).fill(`LAP-${tag}`);
    await page
      .getByLabel(/Detailed Description/i)
      .fill("16GB RAM, 512GB NVMe SSD wholesale enterprise laptop.");
    await page.getByLabel(/Base Price \(PKR\)/i).fill("25000.00");
    await page.getByLabel(/Available Stock/i).fill("150");
    await page.getByLabel(/Low-Stock Alert Threshold/i).fill("20");

    // Add 3 bulk tiers: 1-49 (25000), 50-99 (23500), 100+ (22000)
    const addTierBtn = page.getByRole("button", { name: /Add Pricing Tier/i });
    await addTierBtn.click();
    await page.getByLabel("Tier 1 Min Qty").fill("1");
    await page.getByLabel("Tier 1 Max Qty").fill("49");
    await page.getByLabel("Tier 1 Unit Price PKR").fill("25000.00");

    await addTierBtn.click();
    await page.getByLabel("Tier 2 Min Qty").fill("50");
    await page.getByLabel("Tier 2 Max Qty").fill("99");
    await page.getByLabel("Tier 2 Unit Price PKR").fill("23500.00");

    await addTierBtn.click();
    await page.getByLabel("Tier 3 Min Qty").fill("100");
    await page.getByLabel("Tier 3 Unit Price PKR").fill("22000.00");

    // Queue a valid PNG image
    await page.locator('input[type="file"]').setInputFiles({
      name: "laptop-front.png",
      mimeType: "image/png",
      buffer: VALID_PNG_BUFFER,
    });

    await page.getByRole("button", { name: /Publish Product/i }).click();

    // Redirects to edit page once created & image uploaded
    await expect(page).toHaveURL(/\/supplier\/products\/.+\/edit/);
    await expect(page.locator('img[alt="laptop-front.png"]')).toBeVisible();

    // 3. Verify Supplier Inventory Dashboard reflects real DB stock
    await page.getByRole("link", { name: /Inventory Manager/i }).click();
    await expect(page).toHaveURL(/\/supplier\/inventory/);
    await expect(page.getByText(productName)).toBeVisible();

    // Logout Supplier
    await page.getByRole("button", { name: /Logout/i }).click();
    await expect(page).toHaveURL(/\/login/);

    // 4. Register Buyer & browse Marketplace
    await page.goto("/register/buyer");
    await page.getByLabel(/Full Name/i).fill("Stage2 Buyer Manager");
    await page.getByLabel(/Work Email/i).fill(buyerEmail);
    await page.getByLabel(/Password/i).fill("BuyerS2Pass123");
    await page
      .getByLabel(/Company Name/i)
      .fill(`Enterprise Retailers ${tag}`);
    await page.getByRole("button", { name: /Create Buyer Account/i }).click();

    await expect(page).toHaveURL(/\/buyer\/dashboard/);
    await page.getByRole("link", { name: /Browse Marketplace/i }).click();
    await expect(page).toHaveURL(/\/marketplace/);

    // Search for the newly published product
    await page.getByLabel(/Search products/i).fill(productName);
    await expect(page.getByText(productName)).toBeVisible();
    await page
      .getByRole("link", { name: /View Bulk Pricing & Details/i })
      .first()
      .click();

    await expect(page).toHaveURL(/\/marketplace\/products\//);

    // 5. Verify live backend PKR bulk pricing at quantity 50 and 100
    const qtyInput = page.getByLabel(/Select Quantity/i);
    await qtyInput.fill("50");
    await expect(page.getByTestId("bulk-total-amount")).toHaveText(
      "Rs. 1,175,000"
    );

    await qtyInput.fill("100");
    await expect(page.getByTestId("bulk-total-amount")).toHaveText(
      "Rs. 2,200,000"
    );

    // Requesting quantity > available stock (150) is rejected by backend
    await qtyInput.fill("200");
    await expect(page.getByRole("alert")).toContainText(
      /exceeds available stock/i
    );

    // 6. Visit public Supplier Storefront
    await page.getByRole("link", { name: /View Supplier Profile/i }).click();
    await expect(page).toHaveURL(/\/marketplace\/suppliers\//);
    await expect(
      page.getByRole("heading", { name: `Nexus Hardware ${tag}`, level: 1 })
    ).toBeVisible();
    await expect(page.getByText(productName)).toBeVisible();
  });
});
