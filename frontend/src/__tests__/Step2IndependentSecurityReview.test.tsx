import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AuthenticatedImage } from "../components/AuthenticatedImage";
import { ProtectedRoute } from "../components/ProtectedRoute";
import { AuthProvider } from "../context/AuthContext";
import { LoginPage } from "../pages/LoginPage";

function mockJsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("Step 2 Independent Security Review — Frontend 401 session invalidation", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    window.localStorage.clear();
  });

  it("clears stored token and redirects to /login when AuthenticatedImage receives HTTP 401", async () => {
    window.localStorage.setItem("nexusb2b_access_token", "revoked-image-token");

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/auth/me")) {
        return mockJsonResponse({
          id: "22222222-2222-2222-2222-222222222222",
          email: "supplier@acme.com",
          full_name: "Bilal Supplier",
          role: "SUPPLIER",
          is_active: true,
          created_at: "2026-11-21T00:00:00Z",
          last_login_at: null,
        });
      }
      if (url.includes("/supplier/products/prod-1/images/img-1/content")) {
        return mockJsonResponse(
          { detail: "Token has been revoked. Please log in again." },
          401
        );
      }
      return mockJsonResponse({ detail: "Not found" }, 404);
    });

    render(
      <MemoryRouter initialEntries={["/supplier/preview"]}>
        <AuthProvider>
          <Routes>
            <Route path="/login" element={<LoginPage />} />
            <Route
              path="/supplier/preview"
              element={
                <ProtectedRoute allowedRoles={["SUPPLIER"]}>
                  <AuthenticatedImage
                    apiPath="/supplier/products/prod-1/images/img-1/content"
                    alt="Protected product preview"
                  />
                </ProtectedRoute>
              }
            />
          </Routes>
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
