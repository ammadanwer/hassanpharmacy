// Run with cdp_inspect.cjs in an isolated browser profile. All API requests are fixtures.
(async () => {
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const assert = (condition, message) => { if (!condition) throw new Error(message); };
  const waitFor = async (get) => {
    for (let i = 0; i < 100; i += 1) { const value = get(); if (value) return value; await sleep(50); }
    throw new Error("Timed out waiting for UI");
  };
  const setInput = async (selector, value) => {
    const input = document.querySelector(selector);
    assert(input, `Missing input ${selector}`);
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(input, value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
    await sleep(80);
  };
  const button = (text) => [...document.querySelectorAll("button")].find((el) => el.textContent.trim() === text);
  const key = "hassan-pharmacy:new-sale-workspaces";
  assert(!localStorage.getItem("hassanPharmacyToken"), "Use an isolated logged-out browser profile");
  const existing = { id: "existing-work", label: "Sale 1", query: "Preserve this cart", saleItems: [] };
  localStorage.setItem(key, JSON.stringify({ workspaces: [existing], activeWorkspaceId: existing.id }));
  const sale = {
    id: 42, invoice_number: "INV-42", customer_id: 7, customer_name: "Aisha Khan", customer_phone: "03001234567",
    date: "2025-01-01", time: "09:30:00", status: "paid", total_amount: 120, total_payable: 85,
    discount_amount: 35, paid: 200, due: 0, change_returned: 115,
    items: [
      { id: 10, sale_id: 42, item_type: "product", product_id: 3, batch_id: 5, product_name: "Test Medicine", batch_no: "B-5", sale_type: "Patta", qt_in_box: 0.2, qt_in_units: 20, total_qty: 20, cost_price: 2, rate: 50, amount: 100, payable_amount: 90, discount_amount: 10, discount_percent: 10 },
      { id: 11, sale_id: 42, item_type: "custom", product_name: "Delivery", batch_no: "Custom", qt_in_box: 0, qt_in_units: 1, total_qty: 1, cost_price: 0, rate: 20, amount: 20, discount_amount: 20, discount_percent: 100, payable_amount: 0 },
    ],
  };
  const batch = { id: 5, product_id: 3, batch_no: "B-5", product_name: "Test Medicine", stock_remaining: 100, cost_price: 3, sell_price: 5, units_per_box: 10, items_per_unit: 10 };
  const requests = [];
  const realFetch = window.fetch;
  window.fetch = async (input, options = {}) => {
    const url = new URL(typeof input === "string" ? input : input.url, location.origin);
    if (!url.pathname.startsWith("/api/")) return realFetch(input, options);
    const method = options.method || "GET";
    requests.push({ path: url.pathname, query: url.search, method, body: options.body ? JSON.parse(options.body) : null });
    let body = [];
    if (url.pathname === "/api/auth/login") body = { access_token: "isolated-qa" };
    else if (url.pathname === "/api/auth/me") body = { id: 1, name: "QA", role: "admin" };
    else if (url.pathname === "/api/pharmacy-profile") body = { name: "Hassan Pharmacy", pin_required: false };
    else if (url.pathname === "/api/sales/42") body = sale;
    else if (url.pathname === "/api/sales" && method === "POST") body = { ...JSON.parse(options.body), id: 43, invoice_number: "INV-43", status: "paid" };
    else if (url.pathname === "/api/sales") body = { items: [sale], total: 1 };
    else if (url.pathname === "/api/reports/sales-summary") body = { gross_sales: 120, net_sales: 85 };
    else if (url.pathname === "/api/batches/5") body = batch;
    else if (url.pathname === "/api/batches") body = [batch];
    return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
  };
  try {
    await setInput('input[placeholder="Mobile Number or Email"]', "qa@example.test");
    await setInput('input[placeholder="Password"]', "qa-only");
    button("Login").click();
    await waitFor(() => document.querySelector('[aria-label="Duplicate order INV-42"]'));
    assert([...document.querySelectorAll("th")].some((el) => el.textContent === "Customer Name"), "Customer column missing");
    assert(document.querySelector("tbody").textContent.includes("Aisha Khan"), "Customer name missing");
    await setInput('input[placeholder*="Invoice ID/Medicine/Customer"]', "aisha");
    await waitFor(() => requests.some((req) => req.path === "/api/sales" && new URLSearchParams(req.query).get("q") === "aisha"));
    document.querySelector('[aria-label="Duplicate order INV-42"]').click();
    await waitFor(() => document.querySelector('[aria-label="Customer Name"]')?.value === "Aisha Khan");
    await sleep(150);
    const stored = JSON.parse(localStorage.getItem(key));
    const copy = stored.workspaces.find((workspace) => workspace.id === stored.activeWorkspaceId);
    assert(stored.workspaces.length === 2 && stored.workspaces[0].query === existing.query, "Existing workspace overwritten");
    assert(copy.customer.id === 7 && copy.customer.phone === sale.customer_phone, "Customer identity lost");
    assert(copy.saleItems.length === 2 && copy.saleItems[0].pricing_qty === 2, "Product/service copy or Patta quantity incorrect");
    assert(copy.saleItems[1].payable_amount === 0, "Fully discounted service lost its zero payable");
    assert(copy.saleItems[0].stock_remaining_before_sale === 100 && copy.saleItems[0].cost_price === 3, "Current inventory not loaded");
    assert(copy.checkoutDiscountAmount === 5, "Order discount incorrect");
    assert(copy.currentDraftId === null && copy.editingSaleId === null && copy.editingSaleSnapshot === null, "Original sale identity reused");
    assert(copy.paid === "" && copy.receivedAmountEdited === false, "Original payment copied");
    assert(!requests.some((req) => req.path.startsWith("/api/sales") && req.method !== "GET"), "Copy wrote a sale before finalization");
    history.pushState({}, "", "/pms/dashboard/saleshistory");
    window.dispatchEvent(new PopStateEvent("popstate"));
    await waitFor(() => document.querySelector('[aria-label="Duplicate order INV-42"]'));
    history.pushState({}, "", "/pms/dashboard/newsale");
    window.dispatchEvent(new PopStateEvent("popstate"));
    await waitFor(() => document.querySelector('[aria-label="Customer Name"]')?.value === sale.customer_name);
    assert(JSON.parse(localStorage.getItem(key)).workspaces.length === 2, "Returning to New Sale duplicated the workspace again");
    document.querySelector('[aria-label="Edit Test Medicine"]').click();
    await sleep(80);
    await setInput('[aria-label="Quantity for Test Medicine"]', "3");
    document.querySelector('[aria-label="Done editing Test Medicine"]').click();
    await sleep(80);
    document.querySelector('[aria-label="Delete Delivery"]').click();
    await sleep(80);
    button("Generate Invoice").click();
    await waitFor(() => requests.find((req) => req.path === "/api/sales" && req.method === "POST"));
    const posted = requests.find((req) => req.path === "/api/sales" && req.method === "POST").body;
    assert(posted.customer_id === 7 && posted.customer_name === sale.customer_name, "Checkout customer changed");
    assert(posted.items.length === 1 && posted.items[0].total_qty === 30, "Edits not applied");
    assert(posted.date !== sale.date && posted.change_returned === 0 && posted.paid !== sale.paid, "Old date/payment reused");
    assert(!requests.some((req) => ["PUT", "DELETE"].includes(req.method)), "Original sale mutated");
    return { passed: true, fixtureApi: true, customerSearch: true, separateWorkspace: true, editableCopy: true, originalUnchanged: true, newInvoicePayload: posted };
  } catch (error) {
    return { passed: false, error: error.message, text: document.body.innerText, requests };
  } finally {
    window.fetch = realFetch;
    localStorage.removeItem(key);
    localStorage.removeItem("hassanPharmacyToken");
    localStorage.removeItem("hassanPharmacyUser");
  }
})();
