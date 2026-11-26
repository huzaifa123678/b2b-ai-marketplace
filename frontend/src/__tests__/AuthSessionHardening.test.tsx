import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AppRoutes } from "../App";
import { AuthProvider } from "../context/AuthContext";

function mockJsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("Mid-session 401 token invalidation hardening", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    window.localStorage.clear();
  });

  it("clears stored token and redirects to /login when an authenticated API call returns 401", async () => {
    window.localStorage.setItem("nexusb2b_access_token", "expired-mid-session-token");

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/auth/me")) {
        return mockJsonResponse({
          id: "11111111-1111-1111-1111-111111111111",
          email: "buyer@acme.com",
          full_name: "Ayesha Khan",
          role: "BUYER",
          is_active: true,
          created_at: "2026-11-21T00:00:00Z",
          last_login_at: null,
        });
      }
      if (url.endsWith("/buyer/dashboard")) {
        return mockJsonResponse(
          { detail: "Access token has expired." },
          401
        );
      }
      return mockJsonResponse({ detail: "Not found" }, 404);
    });

    render(
      <MemoryRouter initialEntries={["/buyer/dashboard"]}>
        <AuthProvider>
          <AppRoutes />
        </AuthProvider>
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(
        screen.getByRole("heading", { name: /^Sign In$/i })
      ).toBeInTheDocument();
    });
    expect(window.localStorage.getItem("nexusb2b_access_token")).toBeNull();
  });
});
