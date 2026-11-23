import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { OrderTimeline } from "../components/OrderTimeline";
import { api, ApiError } from "../lib/api";
import { BuyerDashboardPage } from "../pages/BuyerDashboardPage";
import { BuyerOrdersPage } from "../pages/BuyerOrdersPage";
import { SupplierDashboardPage } from "../pages/SupplierDashboardPage";
import { SupplierOrdersPage } from "../pages/SupplierOrdersPage";
import type {
  BuyerDashboardResponse,
  SupplierDashboardResponse,
} from "../types/auth";
import type { OrderDetail } from "../types/order";

vi.mock("../context/AuthContext", () => ({
  getDashboardPathForRole: (role: string) =>
    role === "SUPPLIER" ? "/supplier/dashboard" : "/buyer/dashboard",
  useAuth: () => ({
    user: {
      id: "u-1",
      email: "user@example.com",
      full_name: "Demo User",
      role: "BUYER",
      is_active: true,
      created_at: "2026-11-01T00:00:00Z",
      last_login_at: null,
    },
    logout: vi.fn(),
  }),
}));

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

describe("Stage 3D Order Tracking & Stage 4 Professional Dashboards", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders OrderTimeline milestone progression and cancelled state accurately", () => {
    const { rerender } = render(
      <OrderTimeline
        status="SHIPPED"
        confirmedAt="2026-11-23T08:00:00Z"
        processingAt="2026-11-23T09:00:00Z"
        shippedAt="2026-11-23T10:00:00Z"
      />
    );
    expect(screen.getByTestId("timeline-step-confirmed")).toHaveAttribute(
      "data-state",
      "completed"
    );
    expect(screen.getByTestId("timeline-step-processing")).toHaveAttribute(
      "data-state",
      "completed"
    );
    expect(screen.getByTestId("timeline-step-shipped")).toHaveAttribute(
      "data-state",
      "current"
    );
    expect(screen.getByTestId("timeline-step-delivered")).toHaveAttribute(
      "data-state",
      "upcoming"
    );

    rerender(
      <OrderTimeline
        status="CANCELLED"
        cancelledAt="2026-11-23T11:00:00Z"
        cancelledByRole="BUYER"
        cancellationReason="Schedule revised"
      />
    );
    expect(screen.getByTestId("order-timeline-cancelled")).toBeInTheDocument();
    expect(screen.getByText(/Schedule revised/i)).toBeInTheDocument();
  });

  it("renders BuyerDashboardPage with real KPIs, analytics, recent orders, and retry on error", async () => {
    const buyerDash: BuyerDashboardResponse = {
      user_id: "u-b1",
      full_name: "Sara Procurement",
      email: "sara@atlas.pk",
      role: "BUYER",
      profile: {
        id: "bp-1",
        user_id: "u-b1",
        full_name: "Sara Procurement",
        email: "sara@atlas.pk",
        company_name: "Atlas Procurement Ltd",
        industry: "Construction",
        phone: "+92-300-1112233",
        website: "https://atlas.pk",
        tax_id: "NTN-112233",
        address: "Gulberg III",
        city: "Lahore",
        country: "Pakistan",
        procurement_notes: null,
        created_at: "2026-11-01T00:00:00Z",
        updated_at: "2026-11-01T00:00:00Z",
      },
      metrics: {
        profile_completion_percent: 89,
        available_suppliers_count: 12,
        total_placed_orders: 4,
        pending_orders: 2,
        completed_orders: 1,
        received_quotations: 6,
        total_rfqs: 5,
        active_rfqs: 2,
        orders_in_progress: 2,
        delivered_orders: 1,
        cancelled_orders: 1,
        total_order_value_pkr: "450000.00",
      },
      recent_rfqs: [
        {
          id: "rfq-1",
          rfq_number: "RFQ-20261123-0001",
          product_name_snapshot: "Steel Rebar Grade 60",
          requested_quantity: 50,
          unit_of_measure_snapshot: "tons",
          status: "QUOTED",
          quotation_count: 2,
          created_at: "2026-11-23T07:00:00Z",
        },
      ],
      recent_quotations: [
        {
          id: "qt-1",
          quotation_number: "QT-20261123-0001",
          rfq_id: "rfq-1",
          rfq_number: "RFQ-20261123-0001",
          supplier_company_name: "Indus Steel Mill",
          product_name_snapshot: "Steel Rebar Grade 60",
          quoted_quantity: 50,
          total_price_pkr: "350000.00",
          delivery_lead_time_days: 7,
          status: "ACCEPTED",
          created_at: "2026-11-23T07:30:00Z",
        },
      ],
      recent_orders: [
        {
          id: "ord-1",
          order_number: "ORD-20261123-9900",
          product_name_snapshot: "Steel Rebar Grade 60",
          supplier_company_name: "Indus Steel Mill",
          ordered_quantity: 50,
          unit_of_measure_snapshot: "tons",
          total_price_pkr: "350000.00",
          status: "SHIPPED",
          carrier_name: "TCS Cargo",
          tracking_number: "TCS-998811",
          created_at: "2026-11-23T08:00:00Z",
          updated_at: "2026-11-23T09:00:00Z",
        },
      ],
      order_status_distribution: [
        { status: "CONFIRMED", count: 1 },
        { status: "PROCESSING", count: 0 },
        { status: "SHIPPED", count: 1 },
        { status: "DELIVERED", count: 1 },
        { status: "CANCELLED", count: 1 },
      ],
      monthly_order_trends: [
        { month: "2026-06", label: "Jun 2026", order_count: 0, order_value_pkr: "0.00" },
        { month: "2026-07", label: "Jul 2026", order_count: 0, order_value_pkr: "0.00" },
        { month: "2026-08", label: "Aug 2026", order_count: 0, order_value_pkr: "0.00" },
        { month: "2026-09", label: "Sep 2026", order_count: 0, order_value_pkr: "0.00" },
        { month: "2026-10", label: "Oct 2026", order_count: 1, order_value_pkr: "100000.00" },
        { month: "2026-11", label: "Nov 2026", order_count: 2, order_value_pkr: "350000.00" },
      ],
    };

    const dashSpy = vi
      .spyOn(api, "getBuyerDashboard")
      .mockRejectedValueOnce(new ApiError("Temporary network timeout", 503))
      .mockResolvedValueOnce(buyerDash);

    render(
      <MemoryRouter>
        <BuyerDashboardPage />
      </MemoryRouter>
    );

    expect(
      await screen.findByText(/Temporary network timeout/i)
    ).toBeInTheDocument();

    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: /Retry/i }));

    expect(await screen.findByText("ORD-20261123-9900")).toBeInTheDocument();
    expect(screen.getByTestId("buyer-kpi-order-value")).toHaveTextContent(
      /450,000/
    );
    expect(screen.getByTestId("buyer-kpi-rfqs")).toHaveTextContent("5");
    expect(screen.getByText("TCS-998811")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: /^Track$/i })
    ).toHaveAttribute("href", "/buyer/orders/ord-1");
    expect(dashSpy).toHaveBeenCalledTimes(2);
  });

  it("renders SupplierDashboardPage with inventory alerts, RFQ opportunities, and incoming orders", async () => {
    const supplierDash: SupplierDashboardResponse = {
      user_id: "u-s1",
      full_name: "Kamran Director",
      email: "kamran@indus.pk",
      role: "SUPPLIER",
      profile: {
        id: "sp-1",
        user_id: "u-s1",
        full_name: "Kamran Director",
        email: "kamran@indus.pk",
        company_name: "Indus Industrial Supplies",
        business_type: "Manufacturer",
        registration_number: "REG-901",
        tax_id: "NTN-901",
        description: "Certified wholesale distributor",
        phone: "+92-321-4445566",
        contact_email: "sales@indus.pk",
        website: "https://indus.pk",
        address: "SITE Karachi",
        city: "Karachi",
        country: "Pakistan",
        verification_status: "VERIFIED",
        created_at: "2026-11-01T00:00:00Z",
        updated_at: "2026-11-01T00:00:00Z",
      },
      metrics: {
        profile_completion_percent: 100,
        verification_status: "VERIFIED",
        registered_buyers_count: 8,
        total_listed_products: 5,
        pending_quotations: 1,
        total_received_orders: 3,
        active_listings_count: 4,
        available_inventory_units: 120,
        reserved_inventory_units: 30,
        low_stock_products_count: 1,
        rfqs_received_count: 4,
        pending_rfqs_count: 1,
        quotations_submitted_count: 3,
        quotations_accepted_count: 2,
        orders_requiring_action: 2,
        delivered_orders: 1,
        cancelled_orders: 0,
        confirmed_order_value_pkr: "780000.00",
      },
      recent_products: [
        {
          id: "p-1",
          name: "Copper Cable 4mm",
          sku: "COP-4MM",
          is_active: true,
          is_admin_suspended: false,
          base_price_pkr: "12000.00",
          available_quantity: 5,
          reserved_quantity: 10,
          low_stock_threshold: 10,
          is_low_stock: true,
        },
      ],
      low_stock_alerts: [
        {
          id: "p-1",
          name: "Copper Cable 4mm",
          sku: "COP-4MM",
          is_active: true,
          is_admin_suspended: false,
          base_price_pkr: "12000.00",
          available_quantity: 5,
          reserved_quantity: 10,
          low_stock_threshold: 10,
          is_low_stock: true,
        },
      ],
      rfq_opportunities: [
        {
          id: "r-9",
          rfq_number: "RFQ-20261123-0099",
          buyer_company_name: "Atlas Procurement Ltd",
          product_name_snapshot: "Copper Cable 4mm",
          requested_quantity: 20,
          unit_of_measure_snapshot: "rolls",
          delivery_city: "Lahore",
          status: "OPEN",
          has_submitted_quotation: false,
          created_at: "2026-11-23T09:00:00Z",
        },
      ],
      recent_quotations: [],
      recent_orders: [
        {
          id: "ord-7",
          order_number: "ORD-20261123-7777",
          buyer_company_name: "Atlas Procurement Ltd",
          product_name_snapshot: "Copper Cable 4mm",
          ordered_quantity: 10,
          unit_of_measure_snapshot: "rolls",
          total_price_pkr: "120000.00",
          status: "CONFIRMED",
          carrier_name: null,
          tracking_number: null,
          created_at: "2026-11-23T09:30:00Z",
          updated_at: "2026-11-23T09:30:00Z",
        },
      ],
      order_status_distribution: [
        { status: "CONFIRMED", count: 2 },
        { status: "PROCESSING", count: 0 },
        { status: "SHIPPED", count: 0 },
        { status: "DELIVERED", count: 1 },
        { status: "CANCELLED", count: 0 },
      ],
      monthly_order_trends: [
        { month: "2026-11", label: "Nov 2026", order_count: 3, order_value_pkr: "780000.00" },
      ],
    };

    vi.spyOn(api, "getSupplierDashboard").mockResolvedValueOnce(supplierDash);

    render(
      <MemoryRouter>
        <SupplierDashboardPage />
      </MemoryRouter>
    );

    expect(
      await screen.findByTestId("supplier-low-stock-alerts")
    ).toBeInTheDocument();
    expect(screen.getByTestId("supplier-kpi-order-value")).toHaveTextContent(
      /780,000/
    );
    expect(screen.getByTestId("supplier-kpi-inventory")).toHaveTextContent(
      "120"
    );
    expect(screen.getByText("RFQ-20261123-0099")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Fulfill/i })).toHaveAttribute(
      "href",
      "/supplier/orders/ord-7"
    );
  });

  it("executes SupplierOrdersPage full fulfillment workflow (Process -> Ship -> Deliver)", async () => {
    const confirmed = makeOrder({ status: "CONFIRMED" });
    const processing = makeOrder({
      status: "PROCESSING",
      processing_at: "2026-11-23T09:00:00Z",
      status_history: [
        ...(confirmed.status_history ?? []),
        {
          id: "ev-2",
          from_status: "CONFIRMED",
          to_status: "PROCESSING",
          actor_role: "SUPPLIER",
          note: "Preparing order",
          carrier_name: null,
          tracking_number: null,
          created_at: "2026-11-23T09:00:00Z",
        },
      ],
    });
    const shipped = makeOrder({
      status: "SHIPPED",
      processing_at: "2026-11-23T09:00:00Z",
      shipped_at: "2026-11-23T10:00:00Z",
      carrier_name: "TCS Cargo Freight",
      tracking_number: "TCS-PK-554433",
      shipment_notes: "2 sealed pallets",
    });
    const delivered = makeOrder({
      ...shipped,
      status: "DELIVERED",
      delivered_at: "2026-11-23T12:00:00Z",
    });

    vi.spyOn(api, "getSupplierOrders")
      .mockResolvedValueOnce({ items: [confirmed], total: 1, page: 1, page_size: 20, total_pages: 1 })
      .mockResolvedValueOnce({ items: [processing], total: 1, page: 1, page_size: 20, total_pages: 1 })
      .mockResolvedValueOnce({ items: [shipped], total: 1, page: 1, page_size: 20, total_pages: 1 })
      .mockResolvedValueOnce({ items: [delivered], total: 1, page: 1, page_size: 20, total_pages: 1 });

    const processSpy = vi
      .spyOn(api, "processSupplierOrder")
      .mockResolvedValueOnce(processing);
    const shipSpy = vi
      .spyOn(api, "shipSupplierOrder")
      .mockResolvedValueOnce(shipped);
    const deliverSpy = vi
      .spyOn(api, "deliverSupplierOrder")
      .mockResolvedValueOnce(delivered);

    render(
      <MemoryRouter initialEntries={["/supplier/orders"]}>
        <Routes>
          <Route path="/supplier/orders" element={<SupplierOrdersPage />} />
        </Routes>
      </MemoryRouter>
    );

    const user = userEvent.setup();
    const startBtn = await screen.findByRole("button", {
      name: /Start Processing/i,
    });
    await user.click(startBtn);
    await waitFor(() => expect(processSpy).toHaveBeenCalledWith("ord-1", { note: null }));

    // Once PROCESSING, Cancel button disappears and Record Shipment appears
    const shipOpenBtn = await screen.findByRole("button", {
      name: /Record Shipment & Mark Shipped/i,
    });
    expect(
      screen.queryByRole("button", { name: /^Cancel Order$/i })
    ).not.toBeInTheDocument();

    await user.click(shipOpenBtn);
    await user.type(screen.getByLabelText(/Carrier \/ Freight Provider/i), "TCS Cargo Freight");
    await user.type(screen.getByLabelText(/Tracking \/ Bilty Reference/i), "TCS-PK-554433");
    await user.type(screen.getByLabelText(/Shipment Notes/i), "2 sealed pallets");
    await user.click(screen.getByRole("button", { name: /Confirm Shipment/i }));

    await waitFor(() =>
      expect(shipSpy).toHaveBeenCalledWith("ord-1", {
        carrier_name: "TCS Cargo Freight",
        tracking_number: "TCS-PK-554433",
        shipment_notes: "2 sealed pallets",
      })
    );

    const deliverBtn = await screen.findByRole("button", {
      name: /Mark Delivered/i,
    });
    await user.click(deliverBtn);
    await waitFor(() =>
      expect(deliverSpy).toHaveBeenCalledWith("ord-1", { note: null })
    );
    expect(
      await screen.findByText(/marked DELIVERED/i)
    ).toBeInTheDocument();
  });

  it("displays shipment details, supplier contact, and supports order number search on BuyerOrdersPage", async () => {
    const shippedOrder = makeOrder({
      status: "SHIPPED",
      processing_at: "2026-11-23T09:00:00Z",
      shipped_at: "2026-11-23T10:00:00Z",
      carrier_name: "Leopards Freight",
      tracking_number: "LEO-990011",
      shipment_notes: "Fragile equipment",
    });

    const listSpy = vi
      .spyOn(api, "getBuyerOrders")
      .mockResolvedValue({
        items: [shippedOrder],
        total: 1,
        page: 1,
        page_size: 20,
        total_pages: 1,
      });

    render(
      <MemoryRouter initialEntries={["/buyer/orders"]}>
        <Routes>
          <Route path="/buyer/orders" element={<BuyerOrdersPage />} />
        </Routes>
      </MemoryRouter>
    );

    expect(await screen.findByText("LEO-990011")).toBeInTheDocument();
    expect(screen.getByText("Leopards Freight")).toBeInTheDocument();
    expect(screen.getByText("+92-321-4445566")).toBeInTheDocument();
    expect(screen.getByText("sales@industech.pk")).toBeInTheDocument();
    expect(
      screen.getByTestId("buyer-shipment-panel-ORD-20261123-AA11BB22")
    ).toBeInTheDocument();

    const user = userEvent.setup();
    await user.type(
      screen.getByLabelText(/Search buyer orders/i),
      "ORD-20261123-AA11BB22"
    );
    await user.click(screen.getByRole("button", { name: /^Search$/i }));

    await waitFor(() =>
      expect(listSpy).toHaveBeenLastCalledWith({
        status: undefined,
        q: "ORD-20261123-AA11BB22",
        page: 1,
        page_size: 20,
      })
    );
  });
});
