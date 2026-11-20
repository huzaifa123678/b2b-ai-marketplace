import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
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

function renderApp(initialEntries: string[]) {
  return render(
    <MemoryRouter initialEntries={initialEntries}>
      <AuthProvider>
        <AppRoutes />
      </AuthProvider>
    </MemoryRouter>
  );
}

describe("Authentication and registration UI flows", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("renders landing page and checks backend health", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      mockJsonResponse({ status: "ok", database: "connected" })
    );

    renderApp(["/"]);

    expect(
      screen.getByRole("heading", {
        name: /AI-Powered B2B E-Commerce/i,
      })
    ).toBeInTheDocument();

    await waitFor(() => {
      expect(
        screen.getByText(/Platform API & PostgreSQL Connected/i)
      ).toBeInTheDocument();
    });
  });

  it("registers a buyer and navigates to the buyer dashboard", async () => {
    const fetchMock = vi
      .spyOn(globalThis, "fetch")
      .mockImplementation(async (input) => {
        const url = String(input);
        if (url.endsWith("/auth/register/buyer")) {
          return mockJsonResponse(
            {
              access_token: "buyer-jwt-token",
              token_type: "bearer",
              expires_at: "2026-11-22T00:00:00Z",
              user: {
                id: "11111111-1111-1111-1111-111111111111",
                email: "buyer@acme.com",
                full_name: "Ayesha Khan",
                role: "BUYER",
                is_active: true,
                created_at: "2026-11-21T00:00:00Z",
                last_login_at: null,
              },
            },
            201
          );
        }
        if (url.endsWith("/buyer/dashboard")) {
          return mockJsonResponse({
            user_id: "11111111-1111-1111-1111-111111111111",
            full_name: "Ayesha Khan",
            email: "buyer@acme.com",
            role: "BUYER",
            profile: {
              id: "22222222-2222-2222-2222-222222222222",
              user_id: "11111111-1111-1111-1111-111111111111",
              full_name: "Ayesha Khan",
              email: "buyer@acme.com",
              company_name: "Acme Retail Group",
              industry: "Electronics",
              phone: null,
              website: null,
              tax_id: null,
              address: null,
              city: "Lahore",
              country: "Pakistan",
              procurement_notes: null,
              created_at: "2026-11-21T00:00:00Z",
              updated_at: "2026-11-21T00:00:00Z",
            },
            metrics: {
              profile_completion_percent: 44,
              available_suppliers_count: 3,
              total_placed_orders: 0,
              pending_orders: 0,
              completed_orders: 0,
              received_quotations: 0,
            },
          });
        }
        return mockJsonResponse({ detail: "Not found" }, 404);
      });

    const user = userEvent.setup();
    renderApp(["/register/buyer"]);

    await user.type(screen.getByLabelText(/Full Name/i), "Ayesha Khan");
    await user.type(screen.getByLabelText(/Work Email/i), "buyer@acme.com");
    await user.type(screen.getByLabelText(/Password/i), "BuyerPass123");
    await user.type(
      screen.getByLabelText(/Company Name/i),
      "Acme Retail Group"
    );

    await user.click(
      screen.getByRole("button", { name: /Create Buyer Account/i })
    );

    await waitFor(() => {
      expect(
        screen.getByRole("heading", { name: /Welcome back, Ayesha Khan/i })
      ).toBeInTheDocument();
    });

    expect(screen.getByText("Acme Retail Group")).toBeInTheDocument();
    expect(window.localStorage.getItem("nexusb2b_access_token")).toBe(
      "buyer-jwt-token"
    );
    expect(fetchMock).toHaveBeenCalled();
  });

  it("displays an error alert when login credentials are invalid", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      mockJsonResponse({ detail: "Invalid email or password." }, 401)
    );

    const user = userEvent.setup();
    renderApp(["/login"]);

    await user.type(screen.getByLabelText(/Business Email/i), "bad@acme.com");
    await user.type(screen.getByLabelText(/Password/i), "WrongPass123");
    await user.click(screen.getByRole("button", { name: /^Sign In$/i }));

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(
        "Invalid email or password."
      );
    });
  });
});
