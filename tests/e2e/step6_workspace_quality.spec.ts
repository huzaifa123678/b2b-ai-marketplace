import { randomUUID } from "node:crypto";
import { createRequire } from "node:module";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

const apiBase = process.env.VITE_API_BASE_URL || "http://127.0.0.1:8000/api/v1";
const requireFromWorkspace = createRequire(`${process.cwd()}/package.json`);
const axe = requireFromWorkspace.resolve("axe-core/axe.min.js");

async function register(page: Page, request: APIRequestContext, role: "buyer" | "supplier") {
  const response = await request.post(`${apiBase}/auth/register/${role}`, {
    data: {
      email: `step6.${role}.${randomUUID()}@example.com`,
      password: "SyntheticStep6Pass123",
      full_name: "Industrial Procurement Team Supervisor",
      company_name: "Step 6 Workplace Quality Fixture",
      city: "Lahore",
      country: "Pakistan",
    },
  });
  expect(response.status()).toBe(201);
  const { access_token: token } = await response.json();
  await page.addInitScript((value) => localStorage.setItem("nexusb2b_access_token", value), token);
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
