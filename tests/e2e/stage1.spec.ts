import { expect, test } from "@playwright/test";

const uniqueTag = Date.now().toString();
const buyerEmail = `e2e.buyer.${uniqueTag}@example.com`;
const supplierEmail = `e2e.supplier.${uniqueTag}@example.com`;
const adminEmail = process.env.E2E_ADMIN_EMAIL || "";
const adminPassword = process.env.E2E_ADMIN_PASSWORD || "";

test.describe("Stage 1 End-to-End Browser Verification", () => {
  test("Landing page verifies live backend and PostgreSQL connectivity", async ({
    page,
  }) => {
    await page.goto("/");
    await expect(
      page.getByRole("heading", { name: /AI-Powered B2B E-Commerce/i })
    ).toBeVisible();
    await expect(
      page.getByText(/Platform API & PostgreSQL Connected/i)
    ).toBeVisible({ timeout: 10_000 });
  });

  test("Full Buyer, Supplier, RBAC, Profile persistence, Logout, and Admin flow", async ({
    page,
  }) => {
    // 1. Register Buyer via UI
    await page.goto("/register/buyer");
    await page.getByLabel(/Full Name/i).fill("E2E Buyer Manager");
    await page.getByLabel(/Work Email/i).fill(buyerEmail);
    await page.getByLabel(/Password/i).fill("BuyerE2EPass123");
    await page.getByLabel(/Company Name/i).fill(`Acme E2E Retail ${uniqueTag}`);
    await page.getByLabel(/Industry/i).fill("Electronics");
    await page.getByLabel(/City/i).fill("Lahore");
    await page.getByLabel(/Country/i).fill("Pakistan");
    await page.getByRole("button", { name: /Create Buyer Account/i }).click();

    await expect(page).toHaveURL(/\/buyer\/dashboard/);
    await expect(
      page.getByRole("heading", { name: /Welcome back, E2E Buyer Manager/i })
    ).toBeVisible();

    // 2. Update Buyer Profile & verify PostgreSQL persistence across reload
    await page.getByRole("link", { name: /Edit Buyer Profile/i }).click();
    await expect(page).toHaveURL(/\/profile/);
    await page.getByLabel(/Tax ID/i).fill(`NTN-${uniqueTag}`);
    await page.getByRole("button", { name: /Save Profile/i }).click();
    await expect(
      page.getByText(/Profile saved successfully to PostgreSQL/i)
    ).toBeVisible();

    await page.reload();
    await expect(page.getByLabel(/Tax ID/i)).toHaveValue(`NTN-${uniqueTag}`);

    // 3. RBAC check: Buyer cannot open Admin Dashboard
    await page.goto("/admin/dashboard");
    await expect(page).toHaveURL(/\/unauthorized/);
    await expect(
      page.getByRole("heading", { name: /Access Restricted/i })
    ).toBeVisible();

    // 4. Logout Buyer
    await page.getByRole("button", { name: /Logout/i }).click();
    await expect(page).toHaveURL(/\/login/);

    // 5. Register Supplier via UI
    await page.goto("/register/supplier");
    await page.getByLabel(/Primary Contact Name/i).fill("E2E Supplier Rep");
    await page.getByLabel(/Business Email/i).fill(supplierEmail);
    await page.getByLabel(/Password/i).fill("SupplierE2EPass123");
    await page
      .getByLabel(/Company \/ Organization Name/i)
      .fill(`Titan E2E Supply ${uniqueTag}`);
    await page
      .getByLabel(/Business Registration Number/i)
      .fill(`REG-E2E-${uniqueTag}`);
    await page.getByLabel(/City/i).fill("Karachi");
    await page.getByLabel(/Country/i).fill("Pakistan");
    await page
      .getByRole("button", { name: /Create Supplier Account/i })
      .click();

    await expect(page).toHaveURL(/\/supplier\/dashboard/);
    await expect(
      page.getByRole("heading", { name: `Titan E2E Supply ${uniqueTag}` })
    ).toBeVisible();

    // Logout Supplier
    await page.getByRole("button", { name: /Logout/i }).click();
    await expect(page).toHaveURL(/\/login/);

    // 6. Bootstrapped Admin logs in and views registered Buyer & Supplier
    test.skip(
      !adminEmail || !adminPassword,
      "Set E2E_ADMIN_EMAIL and E2E_ADMIN_PASSWORD to test Admin UI login"
    );

    await page.getByLabel(/Business Email/i).fill(adminEmail);
    await page.getByLabel(/Password/i).fill(adminPassword);
    await page.getByRole("button", { name: /^Sign In$/i }).click();

    await expect(page).toHaveURL(/\/admin\/dashboard/);
    await expect(
      page.getByRole("heading", { name: /Administrator Dashboard/i })
    ).toBeVisible();
    await expect(page.getByText(`Acme E2E Retail ${uniqueTag}`)).toBeVisible();

    await page.getByRole("tab", { name: /Suppliers/i }).click();
    await expect(page.getByText(`Titan E2E Supply ${uniqueTag}`)).toBeVisible();
  });
});
