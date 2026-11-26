import { expect, test } from "@playwright/test";

const adminEmail = process.env.E2E_ADMIN_EMAIL || "";
const adminPassword = process.env.E2E_ADMIN_PASSWORD || "";

test.describe("Step 2 Fix Round 2 — Admin Directory Pagination E2E", () => {
  test("Admin dashboard integrates live backend pagination, X-Total-Count, server-side search, empty state, and multi-page navigation", async ({
    page,
  }) => {
    test.skip(
      !adminEmail || !adminPassword,
      "Set E2E_ADMIN_EMAIL and E2E_ADMIN_PASSWORD to run Admin E2E pagination test"
    );

    // 1. Authenticate as real bootstrapped Admin against live PostgreSQL backend
    await page.goto("/login");
    await page.getByLabel(/Business Email/i).fill(adminEmail);
    await page.getByLabel(/Password/i).fill(adminPassword);
    await page.getByRole("button", { name: /^Sign In$/i }).click();

    await expect(page).toHaveURL(/\/admin\/dashboard/);
    await expect(
      page.getByRole("heading", { name: /Administrator Dashboard/i })
    ).toBeVisible();
    await expect(page.getByText(/Page 1 of /i)).toBeVisible();

    // 2. Verify live backend server-side search hits /api/v1/admin/buyers?search=...&limit=20&offset=0
    //    and handles empty results cleanly with X-Total-Count exposed over CORS.
    const emptyQuery = `no-match-${Date.now()}`;
    const buyersSearchResponsePromise = page.waitForResponse(
      (resp) =>
        resp.url().includes("/api/v1/admin/buyers") &&
        resp.url().includes(`search=${emptyQuery}`) &&
        resp.status() === 200
    );
    await page.getByLabel(/Filter registered accounts/i).fill(emptyQuery);
    const buyersSearchResp = await buyersSearchResponsePromise;
    expect(buyersSearchResp.headers()["x-total-count"]).toBe("0");

    await expect(
      page.getByText(/No registered buyers match your filter/i)
    ).toBeVisible();
    await expect(page.getByText(/Showing 0–0 of 0 buyers/i)).toBeVisible();

    // 3. Switch to Suppliers tab and verify live backend /api/v1/admin/suppliers?search=...
    const suppliersSearchResponsePromise = page.waitForResponse(
      (resp) =>
        resp.url().includes("/api/v1/admin/suppliers") &&
        resp.url().includes(`search=${emptyQuery}`) &&
        resp.status() === 200
    );
    await page.getByRole("tab", { name: /Suppliers \(/i }).click();
    const suppliersSearchResp = await suppliersSearchResponsePromise;
    expect(suppliersSearchResp.headers()["x-total-count"]).toBe("0");
    await expect(
      page.getByText(/No registered suppliers match your filter/i)
    ).toBeVisible();

    // Clear search
    await page.getByLabel(/Filter registered accounts/i).fill("");
    await page.getByRole("tab", { name: /Buyers \(/i }).click();

    // 4. Exercise multi-page Next / Previous navigation and error Retry in real Chrome
    const syntheticBuyers = Array.from({ length: 25 }, (_, i) => ({
      user_id: `00000000-0000-4000-8000-${String(i + 1).padStart(12, "0")}`,
      email: `e2e.paged.buyer${i + 1}@example.com`,
      full_name: `Paged Buyer ${i + 1}`,
      is_active: true,
      company_name: `Paged Buyer Corp ${i + 1}`,
      industry: "Manufacturing",
      phone: null,
      city: "Lahore",
      country: "Pakistan",
      created_at: "2026-11-26T00:00:00Z",
      last_login_at: null,
    }));

    let failOnce = true;
    await page.route("**/api/v1/admin/buyers*", async (route) => {
      const parsed = new URL(route.request().url());
      const limit = Number(parsed.searchParams.get("limit") || "20");
      const offset = Number(parsed.searchParams.get("offset") || "0");
      if (offset === 20 && failOnce) {
        failOnce = false;
        await route.fulfill({
          status: 500,
          contentType: "application/json",
          headers: { "Access-Control-Allow-Origin": "*" },
          body: JSON.stringify({ detail: "Simulated directory page error" }),
        });
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        headers: {
          "Access-Control-Allow-Origin": "*",
          "Access-Control-Expose-Headers": "X-Total-Count",
          "X-Total-Count": String(syntheticBuyers.length),
        },
        body: JSON.stringify(syntheticBuyers.slice(offset, offset + limit)),
      });
    });

    // Trigger page 1 load of 25 items via search input clear/filter
    await page.getByLabel(/Filter registered accounts/i).fill("Paged");
    await expect(page.getByRole("tab", { name: /Buyers \(25\)/i })).toBeVisible();
    await expect(
      page.getByText("Paged Buyer Corp 1", { exact: true })
    ).toBeVisible();
    await expect(page.getByText(/Page 1 of 2/i)).toBeVisible();

    // Next -> hits simulated 500 error -> Retry recovers Page 2
    await page.getByRole("button", { name: /Next/i }).click();
    await expect(
      page.getByText(/Simulated directory page error/i)
    ).toBeVisible();
    await page.getByRole("button", { name: /Retry/i }).click();
    await expect(
      page.getByText("Paged Buyer Corp 25", { exact: true })
    ).toBeVisible();
    await expect(page.getByText(/Page 2 of 2/i)).toBeVisible();

    // Previous -> returns to Page 1
    await page.getByRole("button", { name: /Previous/i }).click();
    await expect(
      page.getByText("Paged Buyer Corp 1", { exact: true })
    ).toBeVisible();
    await expect(page.getByText(/Page 1 of 2/i)).toBeVisible();
  });
});
