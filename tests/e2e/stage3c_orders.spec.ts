import { expect, test } from "@playwright/test";

const tag = Date.now().toString();
const supplierEmail = `e2e.s3c.supplier.${tag}@example.com`;
const buyerEmail = `e2e.s3c.buyer.${tag}@example.com`;
const supplierCompany = `Indus Steel Works ${tag}`;
const buyerCompany = `Karakoram Builders ${tag}`;
const productName = `Galvanized Steel Conduit ${tag}`;

test.describe("Stage 3C Bulk Orders & Atomic Inventory Reservation E2E", () => {
  test("Full lifecycle: RFQ -> Quotation -> Accept -> Place Order -> Inventory Reserved -> Supplier & Buyer Order History -> Cancel Releases Stock", async ({
    page,
  }) => {
    // 1. Register Supplier & publish product with 100 available units
    await page.goto("/register/supplier");
    await page.getByLabel(/Primary Contact Name/i).fill("Stage3C Supplier");
    await page.getByLabel(/Business Email/i).fill(supplierEmail);
    await page.getByLabel(/Password/i).fill("Supplier3CPass123");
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
    await page.getByLabel(/SKU/i).fill(`STL-${tag}`);
    await page
      .getByLabel(/Detailed Description/i)
      .fill("Heavy-duty galvanized steel conduit pipes for industrial construction.");
    await page.getByLabel(/Base Price \(PKR\)/i).fill("1500.00");
    await page.getByLabel(/Min Order Qty/i).fill("10");
    await page.getByLabel(/Available Stock/i).fill("100");
    await page.getByRole("button", { name: /Publish Product/i }).click();
    await expect(page).toHaveURL(/\/supplier\/products\/.+\/edit/);

    await page.getByRole("button", { name: /Logout/i }).click();
    await expect(page).toHaveURL(/\/login/);

    // 2. Register Buyer & submit RFQ for 25 units
    await page.goto("/register/buyer");
    await page.getByLabel(/Full Name/i).fill("Stage3C Buyer");
    await page.getByLabel(/Work Email/i).fill(buyerEmail);
    await page.getByLabel(/Password/i).fill("Buyer3CPass123");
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

    await page.getByLabel(/RFQ Quantity/i).fill("25");
    await page.getByLabel(/Target Unit Price/i).fill("1380.00");
    await page.getByLabel(/Delivery City/i).fill("Lahore");
    await page
      .getByLabel(/Specifications & Delivery Requirements/i)
      .fill("Need 25 bundles delivered to Lahore site.");
    await page.getByRole("button", { name: /^Submit RFQ$/i }).click();
    await expect(page.getByText(/submitted with status OPEN/i)).toBeVisible();

    await page.getByRole("button", { name: /Logout/i }).click();
    await expect(page).toHaveURL(/\/login/);

    // 3. Supplier submits quotation (25 * 1400.00 = 35,000.00 PKR)
    await page.getByLabel(/Business Email/i).fill(supplierEmail);
    await page.getByLabel(/Password/i).fill("Supplier3CPass123");
    await page.getByRole("button", { name: /Sign In/i }).click();
    await expect(page).toHaveURL(/\/supplier\/dashboard/);

    await page.getByRole("link", { name: /Incoming RFQs/i }).click();
    await expect(page.getByText(productName)).toBeVisible();

    await page.getByRole("button", { name: /Submit Quotation/i }).click();
    await page.getByLabel(/Quoted Quantity/i).fill("25");
    await page.getByLabel(/Unit Price \(PKR\)/i).fill("1400.00");
    await page.getByLabel(/Delivery Lead Time/i).fill("5");
    await page
      .getByLabel(/Quotation Terms & Notes/i)
      .fill("Mill test certificates included.");
    await page.getByRole("button", { name: /Confirm Quotation/i }).click();
    await expect(page.getByText(/Quotation QUO-.* submitted/i)).toBeVisible();

    await page.getByRole("button", { name: /Logout/i }).click();
    await expect(page).toHaveURL(/\/login/);

    // 4. Buyer accepts quotation and places bulk order
    await page.getByLabel(/Business Email/i).fill(buyerEmail);
    await page.getByLabel(/Password/i).fill("Buyer3CPass123");
    await page.getByRole("button", { name: /Sign In/i }).click();
    await expect(page).toHaveURL(/\/buyer\/dashboard/);

    await page.getByRole("link", { name: /^Quotations$/i }).first().click();
    await expect(page).toHaveURL(/\/buyer\/quotations/);

    await page.getByRole("button", { name: /Accept Quotation/i }).click();
    await page.getByRole("button", { name: /Confirm Acceptance/i }).click();
    await expect(page.getByText(/accepted\./i)).toBeVisible();

    // Place Bulk Order from the Accepted quotation
    await page.getByRole("button", { name: /Place Bulk Order/i }).click();
    await page.getByLabel(/Delivery City \(Optional\)/i).fill("Islamabad");
    await page
      .getByLabel(/Buyer Order Notes \(Optional\)/i)
      .fill("Unload at Gate 2");
    await page
      .getByRole("button", { name: /Confirm & Place Order/i })
      .click();

    await expect(
      page.getByText(/Order ORD-.* confirmed/i)
    ).toBeVisible();
    await expect(page.getByText(/Order Placed:/i)).toBeVisible();

    // 5. Buyer inspects order history on /buyer/orders
    await page.getByRole("link", { name: /View Order/i }).click();
    await expect(page).toHaveURL(/\/buyer\/orders/);
    await expect(page.getByText("CONFIRMED", { exact: true })).toBeVisible();
    await expect(page.getByText(/Stock Reserved: 25/i)).toBeVisible();
    await expect(page.getByText(/Rs\. 35,000/i).first()).toBeVisible();
    await expect(page.getByText(/Unload at Gate 2/i)).toBeVisible();

    await page.getByRole("button", { name: /Logout/i }).click();
    await expect(page).toHaveURL(/\/login/);

    // 6. Supplier verifies inventory reservation (75 available, 25 reserved) & received order
    await page.getByLabel(/Business Email/i).fill(supplierEmail);
    await page.getByLabel(/Password/i).fill("Supplier3CPass123");
    await page.getByRole("button", { name: /Sign In/i }).click();
    await expect(page).toHaveURL(/\/supplier\/dashboard/);

    await page.getByRole("link", { name: /^Inventory$/i }).first().click();
    await expect(page).toHaveURL(/\/supplier\/inventory/);
    await expect(
      page.getByLabel(`Available stock for ${productName}`)
    ).toHaveValue("75");
    await expect(page.getByText("25 reserved")).toBeVisible();

    await page.getByRole("link", { name: /^Orders$/i }).first().click();
    await expect(page).toHaveURL(/\/supplier\/orders/);
    await expect(page.getByText(buyerCompany)).toBeVisible();
    await expect(page.getByText("CONFIRMED", { exact: true })).toBeVisible();
    await expect(page.getByText(/Reserved: 25/i)).toBeVisible();

    await page.getByRole("button", { name: /Logout/i }).click();
    await expect(page).toHaveURL(/\/login/);

    // 7. Buyer cancels order and confirms reserved stock is released cleanly
    await page.getByLabel(/Business Email/i).fill(buyerEmail);
    await page.getByLabel(/Password/i).fill("Buyer3CPass123");
    await page.getByRole("button", { name: /Sign In/i }).click();
    await expect(page).toHaveURL(/\/buyer\/dashboard/);

    await page.getByRole("link", { name: /^Orders$/i }).first().click();
    await expect(page).toHaveURL(/\/buyer\/orders/);
    await page.getByRole("button", { name: /Cancel Order/i }).click();
    await page
      .getByLabel(/Cancellation Reason/i)
      .fill("Project schedule shifted");
    await page
      .getByRole("button", { name: /Confirm Order Cancellation/i })
      .click();
    await expect(
      page.getByText(/returned to available inventory/i)
    ).toBeVisible();
    await expect(page.getByText("CANCELLED", { exact: true })).toBeVisible();
    await expect(page.getByText(/Stock Reservation Released/i)).toBeVisible();

    await page.getByRole("button", { name: /Logout/i }).click();
    await expect(page).toHaveURL(/\/login/);

    // 8. Supplier confirms stock restored back to 100 available, 0 reserved
    await page.getByLabel(/Business Email/i).fill(supplierEmail);
    await page.getByLabel(/Password/i).fill("Supplier3CPass123");
    await page.getByRole("button", { name: /Sign In/i }).click();
    await expect(page).toHaveURL(/\/supplier\/dashboard/);

    await page.getByRole("link", { name: /^Inventory$/i }).first().click();
    await expect(page).toHaveURL(/\/supplier\/inventory/);
    await expect(
      page.getByLabel(`Available stock for ${productName}`)
    ).toHaveValue("100");
    await expect(page.getByText("0 reserved")).toBeVisible();
  });
});
