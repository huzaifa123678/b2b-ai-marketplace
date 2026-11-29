import { expect, test } from "@playwright/test";

const tag = Date.now().toString();
const supplierEmail = `e2e.s3d.supplier.${tag}@example.com`;
const buyerEmail = `e2e.s3d.buyer.${tag}@example.com`;
const supplierCompany = `Pak Industrial Gear ${tag}`;
const buyerCompany = `Lahore Metro Logistics ${tag}`;
const productName = `Heavy Pallet Jack 3T ${tag}`;
const trackingCode = `TCS-PK-${tag.slice(-6)}`;

test.describe("Stage 3D Order Tracking & Stage 4 Professional Dashboards E2E", () => {
  test("Full B2B Demo Flow: RFQ -> Quote -> Accept -> Order -> Process -> Ship -> Buyer Tracking -> Deliver -> Live Dashboards", async ({
    page,
  }) => {
    // 1. Register Supplier & publish product with 100 available units
    await page.goto("/register/supplier");
    await page.getByLabel(/Primary Contact Name/i).fill("Demo Supplier Lead");
    await page.getByLabel(/Business Email/i).fill(supplierEmail);
    await page.getByLabel(/Password/i).fill("Supplier3DPass123");
    await page
      .getByLabel(/Company \/ Organization Name/i)
      .fill(supplierCompany);
    await page.getByLabel(/City/i).fill("Karachi");
    await page.getByLabel(/Country/i).fill("Pakistan");
    await page
      .getByRole("button", { name: /Create Supplier Account/i })
      .click();
    await expect(page).toHaveURL(/\/supplier\/dashboard/);

    await page.getByRole("link", { name: /Add Product/i }).first().click();
    await page.getByLabel(/Product Name/i).fill(productName);
    await page.getByLabel(/SKU/i).fill(`PJ3T-${tag.slice(-6)}`);
    await page
      .getByLabel(/Detailed Description/i)
      .fill("Industrial hydraulic pallet jack rated 3 tons for warehouse operations.");
    await page.getByLabel(/Base Price \(PKR\)/i).fill("2000.00");
    await page.getByLabel(/Min Order Qty/i).fill("5");
    await page.getByLabel(/Available Stock/i).fill("100");
    await page.getByRole("button", { name: /Publish Product/i }).click();
    await expect(page).toHaveURL(/\/supplier\/products\/.+\/edit/);

    await page.getByRole("button", { name: /Logout/i }).click();
    await expect(page).toHaveURL(/\/login/);

    // 2. Register Buyer, browse catalog, and submit RFQ for 20 units
    await page.goto("/register/buyer");
    await page.getByLabel(/Full Name/i).fill("Demo Buyer Lead");
    await page.getByLabel(/Work Email/i).fill(buyerEmail);
    await page.getByLabel(/Password/i).fill("Buyer3DPass123");
    await page.getByLabel(/Company Name/i).fill(buyerCompany);
    await page.getByRole("button", { name: /Create Buyer Account/i }).click();
    await expect(page).toHaveURL(/\/buyer\/dashboard/);

    await page.getByRole("link", { name: /Browse Marketplace/i }).first().click();
    await page.getByLabel(/Search products/i).fill(productName);
    await expect(page.getByText(productName)).toBeVisible();
    await page
      .getByRole("link", { name: /View Bulk Pricing & Details/i })
      .first()
      .click();

    await page.getByLabel(/RFQ Quantity/i).fill("20");
    await page.getByLabel(/Target Unit Price/i).fill("1750.00");
    await page.getByLabel(/Delivery City/i).fill("Lahore");
    await page
      .getByLabel(/Specifications & Delivery Requirements/i)
      .fill("Need 20 units delivered to Lahore warehouse hub.");
    await page.getByRole("button", { name: /^Submit RFQ$/i }).click();
    await expect(page.getByText(/submitted with status OPEN/i)).toBeVisible();

    await page.getByRole("button", { name: /Logout/i }).click();
    await expect(page).toHaveURL(/\/login/);

    // 3. Supplier logs in, sees RFQ opportunity on Dashboard, submits quotation (20 * 1800 = 36,000 PKR)
    await page.getByLabel(/Business Email/i).fill(supplierEmail);
    await page.getByLabel(/Password/i).fill("Supplier3DPass123");
    await page.getByRole("button", { name: /Sign In/i }).click();
    await expect(page).toHaveURL(/\/supplier\/dashboard/);
    await expect(page.getByTestId("supplier-kpi-rfqs")).toContainText("1");

    await page.getByRole("link", { name: /Incoming RFQs/i }).first().click();
    await expect(page.getByText(productName)).toBeVisible();

    await page.getByRole("button", { name: /Submit Quotation/i }).click();
    await page.getByLabel(/Quoted Quantity/i).fill("20");
    await page.getByLabel(/Unit Price \(PKR\)/i).fill("1800.00");
    await page.getByLabel(/Delivery Lead Time/i).fill("4");
    await page
      .getByLabel(/Quotation Terms & Notes/i)
      .fill("Includes 1-year hydraulic warranty.");
    await page.getByRole("button", { name: /Confirm Quotation/i }).click();
    await expect(page.getByText(/Quotation QUO-.* submitted/i)).toBeVisible();

    await page.getByRole("button", { name: /Logout/i }).click();
    await expect(page).toHaveURL(/\/login/);

    // 4. Buyer logs in, accepts quotation, and places bulk order (reserving 20 units)
    await page.getByLabel(/Business Email/i).fill(buyerEmail);
    await page.getByLabel(/Password/i).fill("Buyer3DPass123");
    await page.getByRole("button", { name: /Sign In/i }).click();
    await expect(page).toHaveURL(/\/buyer\/dashboard/);

    await page.getByRole("link", { name: /^Quotations$/i }).first().click();
    await page.getByRole("button", { name: /Accept Quotation/i }).click();
    await page.getByRole("button", { name: /Confirm Acceptance/i }).click();
    await expect(page.getByText(/accepted\./i)).toBeVisible();

    await page.getByRole("button", { name: /Place Bulk Order/i }).click();
    await page.getByLabel(/Delivery City \(Optional\)/i).fill("Lahore");
    await page
      .getByRole("button", { name: /Confirm & Place Order/i })
      .click();
    await expect(page.getByText(/Order ORD-.* confirmed/i)).toBeVisible();

    await page.getByRole("button", { name: /Logout/i }).click();
    await expect(page).toHaveURL(/\/login/);

    // 5. Supplier logs in, verifies live Supplier Dashboard KPIs, then runs Start Processing -> Ship
    await page.getByLabel(/Business Email/i).fill(supplierEmail);
    await page.getByLabel(/Password/i).fill("Supplier3DPass123");
    await page.getByRole("button", { name: /Sign In/i }).click();
    await expect(page).toHaveURL(/\/supplier\/dashboard/);

    await expect(page.getByTestId("supplier-kpi-order-value")).toContainText(
      /36,000/
    );
    await expect(page.getByTestId("supplier-kpi-inventory")).toContainText("80");
    await expect(page.getByTestId("supplier-kpi-inventory")).toContainText(
      "Reserved: 20"
    );

    // Click Fulfill deep link directly from dashboard recent orders table
    await page.getByRole("link", { name: /^Fulfill$/i }).first().click();
    await expect(page).toHaveURL(/\/supplier\/orders\/.+/);
    await expect(page.getByTestId("order-timeline")).toBeVisible();

    // Start Processing (CONFIRMED -> PROCESSING)
    await page.getByRole("button", { name: /Start Processing/i }).click();
    await expect(page.getByText(/moved to PROCESSING/i)).toBeVisible();
    await expect(page.getByTestId("timeline-step-processing")).toHaveAttribute(
      "data-state",
      "current"
    );

    // Record Shipment & Mark Shipped (PROCESSING -> SHIPPED)
    await page
      .getByRole("button", { name: /Record Shipment & Mark Shipped/i })
      .click();
    await page
      .getByLabel(/Carrier \/ Freight Provider/i)
      .fill("TCS Cargo Freight");
    await page.getByLabel(/Tracking \/ Bilty Reference/i).fill(trackingCode);
    await page
      .getByLabel(/Shipment Notes/i)
      .fill("Dispatched on flatbed truck with bilty copy.");
    await page.getByRole("button", { name: /Confirm Shipment/i }).click();
    await expect(page.getByText(/marked SHIPPED/i)).toBeVisible();
    await expect(page.getByText(trackingCode).first()).toBeVisible();

    await page.getByRole("button", { name: /Logout/i }).click();
    await expect(page).toHaveURL(/\/login/);

    // 6. Buyer logs in, checks Buyer Dashboard live KPIs + tracking preview, then opens order tracking detail
    await page.getByLabel(/Business Email/i).fill(buyerEmail);
    await page.getByLabel(/Password/i).fill("Buyer3DPass123");
    await page.getByRole("button", { name: /Sign In/i }).click();
    await expect(page).toHaveURL(/\/buyer\/dashboard/);

    await expect(page.getByTestId("buyer-kpi-order-value")).toContainText(
      /36,000/
    );
    await expect(page.getByTestId("buyer-kpi-orders")).toContainText("1");
    await expect(page.getByText(trackingCode)).toBeVisible();

    await page.getByRole("link", { name: /^Track$/i }).first().click();
    await expect(page).toHaveURL(/\/buyer\/orders\/.+/);
    await expect(page.getByTestId("timeline-step-shipped")).toHaveAttribute(
      "data-state",
      "current"
    );
    await expect(page.getByText("TCS Cargo Freight").first()).toBeVisible();
    await expect(page.getByText(trackingCode).first()).toBeVisible();
    await expect(page.getByText(/Fulfillment Activity Log/i)).toBeVisible();

    await page.getByRole("button", { name: /Logout/i }).click();
    await expect(page).toHaveURL(/\/login/);

    // 7. Supplier logs in and marks order DELIVERED, then verifies Supplier Dashboard Delivered KPI
    await page.getByLabel(/Business Email/i).fill(supplierEmail);
    await page.getByLabel(/Password/i).fill("Supplier3DPass123");
    await page.getByRole("button", { name: /Sign In/i }).click();
    await expect(page).toHaveURL(/\/supplier\/dashboard/);

    await page.getByRole("link", { name: /^Process Orders$/i }).first().click();
    await expect(page).toHaveURL(/\/supplier\/orders/);
    await page.getByRole("button", { name: /Mark Delivered/i }).click();
    await expect(
      page.getByText(/Fulfillment lifecycle completed/i)
    ).toBeVisible();
    await expect(page.getByTestId("timeline-step-delivered")).toHaveAttribute(
      "data-state",
      "completed"
    );

    await page.goto("/supplier/dashboard");
    await expect(page.getByTestId("supplier-kpi-orders")).toContainText(
      "Delivered: 1"
    );
    await expect(page.getByTestId("supplier-kpi-orders")).toContainText(
      "Needs action: 0"
    );

    await page.getByRole("button", { name: /Logout/i }).click();
    await expect(page).toHaveURL(/\/login/);

    // 8. Buyer logs in and verifies Buyer Dashboard Delivered KPI = 1
    await page.getByLabel(/Business Email/i).fill(buyerEmail);
    await page.getByLabel(/Password/i).fill("Buyer3DPass123");
    await page.getByRole("button", { name: /Sign In/i }).click();
    await expect(page).toHaveURL(/\/buyer\/dashboard/);

    await expect(page.getByTestId("buyer-kpi-delivered")).toContainText("1");
    await expect(page.getByTestId("buyer-kpi-order-value")).toContainText(
      /36,000/
    );
  });
});
