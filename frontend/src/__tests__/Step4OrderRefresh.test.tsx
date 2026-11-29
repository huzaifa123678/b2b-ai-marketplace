import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import { AuthProvider } from "../context/AuthContext";
import { api, ApiError } from "../lib/api";
import { BuyerOrdersPage } from "../pages/BuyerOrdersPage";
import { SupplierOrdersPage } from "../pages/SupplierOrdersPage";
import type { OrderDetail } from "../types/order";

afterEach(() => vi.restoreAllMocks());

function makeOrder(overrides: Partial<OrderDetail> = {}): OrderDetail {
  return {
    id: "ord-1",
    order_number: "ORD-20261123-AA11BB22",
    quotation_id: "q-1",
    quotation_number: "QT-20261123-0001",
    rfq_id: "r-1",
    rfq_number: "RFQ-20261123-0001",
    buyer_id: "b-1",
    buyer_company_name: "Atlas Procurement Ltd",
    buyer_city: "Lahore",
    buyer_phone: "+92-300-1112233",
    supplier_id: "s-1",
    supplier_company_name: "Indus Tech Supply",
    supplier_city: "Karachi",
    supplier_phone: "+92-321-4445566",
    supplier_contact_email: "sales@industech.pk",
    product_id: "p-1",
    inventory_record_id: "inv-1",
    product_name_snapshot: "Enterprise Rack Switch 24P",
    product_sku_snapshot: "SW-24P-01",
    unit_of_measure_snapshot: "units",
    ordered_quantity: 10,
    unit_price_pkr: "24000.00",
    total_price_pkr: "240000.00",
    currency: "PKR",
    delivery_lead_time_days: 5,
    delivery_city: "Lahore",
    delivery_address: "Plot 14, Industrial Estate",
    buyer_notes: "Deliver to Dock B",
    reserved_quantity: 10,
    reservation_status: "RESERVED",
    reserved_at: "2026-11-23T08:00:00Z",
    reservation_released_at: null,
    status: "CONFIRMED",
    confirmed_at: "2026-11-23T08:00:00Z",
    processing_at: null,
    shipped_at: null,
    delivered_at: null,
    carrier_name: null,
    tracking_number: null,
    shipment_notes: null,
    cancelled_at: null,
    cancelled_by_role: null,
    cancellation_reason: null,
    status_history: [
      {
        id: "ev-1",
        from_status: null,
        to_status: "CONFIRMED",
        actor_role: "BUYER",
        note: "Bulk order placed and confirmed.",
        carrier_name: null,
        tracking_number: null,
        created_at: "2026-11-23T08:00:00Z",
      },
    ],
    created_at: "2026-11-23T08:00:00Z",
    updated_at: "2026-11-23T08:00:00Z",
    ...overrides,
  };
}

it("removes obsolete supplier actions when the post-processing refresh fails", async () => {
  const order = makeOrder();
  vi.spyOn(api, "getSupplierOrders")
    .mockResolvedValueOnce({items: [order], total: 1, page: 1, page_size: 20, total_pages: 1})
    .mockRejectedValueOnce(new ApiError("Refresh unavailable", 503));
  vi.spyOn(api, "processSupplierOrder").mockResolvedValue({...order, status: "PROCESSING"});
  const user = userEvent.setup();
  render(<MemoryRouter><AuthProvider><SupplierOrdersPage /></AuthProvider></MemoryRouter>);
  await user.click(await screen.findByRole("button", {name: /Start Processing/i}));
  expect(await screen.findByText("Refresh unavailable")).toBeVisible();
  expect(screen.queryByRole("button", {name: /Start Processing/i})).not.toBeInTheDocument();
});

it("removes obsolete buyer cancellation controls when the refresh fails", async () => {
  const order = makeOrder();
  vi.spyOn(api, "getBuyerOrders")
    .mockResolvedValueOnce({items: [order], total: 1, page: 1, page_size: 20, total_pages: 1})
    .mockRejectedValueOnce(new ApiError("Refresh unavailable", 503));
  vi.spyOn(api, "cancelBuyerOrder").mockResolvedValue({...order, status: "CANCELLED"});
  const user = userEvent.setup();
  render(<MemoryRouter><AuthProvider><BuyerOrdersPage /></AuthProvider></MemoryRouter>);
  await user.click(await screen.findByRole("button", {name: /^Cancel Order$/i}));
  await user.click(screen.getByRole("button", {name: /Confirm Order Cancellation/i}));
  expect(await screen.findByText("Refresh unavailable")).toBeVisible();
  expect(screen.queryByRole("button", {name: /^Cancel Order$/i})).not.toBeInTheDocument();
});
