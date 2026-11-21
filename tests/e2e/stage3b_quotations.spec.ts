import { expect, test } from "@playwright/test";

const tag = Date.now().toString();
const supplierEmail = `e2e.s3b.supplier.${tag}@example.com`;
const buyerEmail = `e2e.s3b.buyer.${tag}@example.com`;
const supplierCompany = `Chenab Supply ${tag}`;
const buyerCompany = `Margalla Traders ${tag}`;
const productName = `Solar Lithium Pack ${tag}`;

test.describe("Stage 3B Supplier Quotations & Buyer Comparison E2E", () => {
  test("Supplier quotes OPEN RFQ, Buyer rejects, Supplier submits revised quote, and Buyer accepts freezing agreement snapshot", async ({
    page,
  }) => {
    // 1. Register Supplier & publish product
    await page.goto("/register/supplier");
    await page.getByLabel(/Primary Contact Name/i).fill("Stage3B Supplier");
    await page.getByLabel(/Business Email/i).fill(supplierEmail);
    await page.getByLabel(/Password/i).fill("Supplier3BPass123");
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
    await page.getByLabel(/Product Name/i).fill(productName);
    await page.getByLabel(/SKU/i).fill(`BAT-${tag}`);
    await page
      .getByLabel(/Detailed Description/i)
      .fill("48V 100Ah commercial solar lithium battery module.");
    await page.getByLabel(/Base Price \(PKR\)/i).fill("15000.00");
    await page.getByLabel(/Min Order Qty/i).fill("10");
    await page.getByLabel(/Available Stock/i).fill("100");
    await page.getByRole("button", { name: /Publish Product/i }).click();
    await expect(page).toHaveURL(/\/supplier\/products\/.+\/edit/);

    await page.getByRole("button", { name: /Logout/i }).click();
    await expect(page).toHaveURL(/\/login/);

    // 2. Register Buyer & submit RFQ (qty 30)
    await page.goto("/register/buyer");
    await page.getByLabel(/Full Name/i).fill("Stage3B Buyer");
    await page.getByLabel(/Work Email/i).fill(buyerEmail);
    await page.getByLabel(/Password/i).fill("Buyer3BPass123");
    await page.getByLabel(/Company Name/i).fill(buyerCompany);
    await page.getByRole("button", { name: /Create Buyer Account/i }).click();
    await expect(page).toHaveURL(/\/buyer\/dashboard/);

    await page.getByRole("link", { name: /Browse Marketplace/i }).click();
    await page.getByLabel(/Search products/i).fill(productName);
    await expect(page.getByText(productName)).toBeVisible();
    await page
      .getByRole("link", { name: /View Bulk Pricing & Details/i })
      .first()
      .click();

    await page.getByLabel(/RFQ Quantity/i).fill("30");
    await page.getByLabel(/Target Unit Price/i).fill("13500.00");
    await page.getByLabel(/Delivery City/i).fill("Islamabad");
    await page
      .getByLabel(/Specifications & Delivery Requirements/i)
      .fill("Need 30 battery packs with BMS documentation delivered to Islamabad.");
    await page.getByRole("button", { name: /^Submit RFQ$/i }).click();
    await expect(page.getByText(/submitted with status OPEN/i)).toBeVisible();

    await page.getByRole("button", { name: /Logout/i }).click();
    await expect(page).toHaveURL(/\/login/);

    // 3. Supplier submits initial quotation (30 * 14250.50 = 427,515.00)
    await page.getByLabel(/Business Email/i).fill(supplierEmail);
    await page.getByLabel(/Password/i).fill("Supplier3BPass123");
    await page.getByRole("button", { name: /Sign In/i }).click();
    await expect(page).toHaveURL(/\/supplier\/dashboard/);

    await page.getByRole("link", { name: /Incoming RFQs/i }).click();
    await expect(page.getByText(productName)).toBeVisible();

    await page.getByRole("button", { name: /Submit Quotation/i }).click();
    await page.getByLabel(/Quoted Quantity/i).fill("30");
    await page.getByLabel(/Unit Price \(PKR\)/i).fill("14250.50");
    await page.getByLabel(/Delivery Lead Time/i).fill("6");
    await page
      .getByLabel(/Quotation Terms & Notes/i)
      .fill("Includes 5-year warranty and wooden crate packaging.");
    await expect(page.getByTestId("quotation-preview-total")).toContainText(
      /427,515/
    );
    await page.getByRole("button", { name: /Confirm Quotation/i }).click();
    await expect(page.getByText(/Quotation QUO-.* submitted/i)).toBeVisible();

    await page.getByRole("link", { name: /Submitted Quotations/i }).click();
    await expect(page).toHaveURL(/\/supplier\/quotations/);
    await expect(page.getByText("PENDING", { exact: true })).toBeVisible();
    await expect(page.getByText(/Rs\. 427,515/i)).toBeVisible();

    await page.getByRole("button", { name: /Logout/i }).click();
    await expect(page).toHaveURL(/\/login/);

    // 4. Buyer reviews quotation comparison & rejects first offer
    await page.getByLabel(/Business Email/i).fill(buyerEmail);
    await page.getByLabel(/Password/i).fill("Buyer3BPass123");
    await page.getByRole("button", { name: /Sign In/i }).click();
    await expect(page).toHaveURL(/\/buyer\/dashboard/);

    await page.getByRole("link", { name: /^Quotations$/i }).first().click();
    await expect(page).toHaveURL(/\/buyer\/quotations/);
    await expect(page.getByText(/Supplier Offer Comparison/i)).toBeVisible();
    await expect(page.getByText(/Rs\. 427,515/i).first()).toBeVisible();

    await page.getByRole("button", { name: /Reject Quotation/i }).click();
    await page
      .getByLabel(/Rejection Reason/i)
      .fill("Please revise to Rs. 13,500 per unit.");
    await page.getByRole("button", { name: /Confirm Rejection/i }).click();
    await expect(page.getByText("REJECTED", { exact: true }).first()).toBeVisible();

    await page.getByRole("button", { name: /Logout/i }).click();
    await expect(page).toHaveURL(/\/login/);

    // 5. Supplier submits revised quotation (30 * 13500.00 = 405,000.00) on re-opened RFQ
    await page.getByLabel(/Business Email/i).fill(supplierEmail);
    await page.getByLabel(/Password/i).fill("Supplier3BPass123");
    await page.getByRole("button", { name: /Sign In/i }).click();
    await page.getByRole("link", { name: /Incoming RFQs/i }).click();

    await page.getByRole("button", { name: /Submit Quotation/i }).click();
    await page.getByLabel(/Quoted Quantity/i).fill("30");
    await page.getByLabel(/Unit Price \(PKR\)/i).fill("13500.00");
    await page.getByLabel(/Delivery Lead Time/i).fill("5");
    await page.getByRole("button", { name: /Confirm Quotation/i }).click();
    await expect(page.getByText(/Quotation QUO-.* submitted/i)).toBeVisible();

    await page.getByRole("button", { name: /Logout/i }).click();
    await expect(page).toHaveURL(/\/login/);

    // 6. Buyer accepts revised quotation & verifies immutable snapshot persists across reload
    await page.getByLabel(/Business Email/i).fill(buyerEmail);
    await page.getByLabel(/Password/i).fill("Buyer3BPass123");
    await page.getByRole("button", { name: /Sign In/i }).click();
    await page.getByRole("link", { name: /^Quotations$/i }).first().click();

    await expect(page.getByText(/Rs\. 405,000/i).first()).toBeVisible();
    await page.getByRole("button", { name: /Accept Quotation/i }).click();
    await page
      .getByLabel(/Acceptance Note/i)
      .fill("Accepted revised offer for Stage 3C order.");
    await page.getByRole("button", { name: /Confirm Acceptance/i }).click();

    await expect(
      page.getByText(/Accepted Agreement Snapshot locked/i)
    ).toBeVisible();

    await page.reload();
    await expect(
      page.getByText(/Accepted Agreement Snapshot locked/i)
    ).toBeVisible();
    await expect(
      page.getByText(/Accepted revised offer for Stage 3C order\./i)
    ).toBeVisible();
  });
});
