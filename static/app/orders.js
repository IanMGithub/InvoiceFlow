import { get, patch, post } from "/static/api.js";
import { INVOICE_HEADINGS, action, ask, day, errorText, h, invoiceRows, money, table, tag, toast } from "/static/ui.js";

const BILLING = { not_billed: ["Not billed", ""], partly_billed: ["Partly billed", "info"], fully_billed: ["Fully billed", "good"] };
const billingTag = (po) => tag(...BILLING[po.billing_status]);
const statusTag = (po) => tag(po.status[0].toUpperCase() + po.status.slice(1), po.status === "open" ? "good" : "");

export async function purchaseOrdersPage() {
  const { purchase_orders: orders } = await get("/purchase-orders");
  return h("div", {},
    h("div", { className: "head" }, h("div", { className: "grow" }, h("h1", {}, "Purchase orders")),
      h("a", { className: "button", href: "#/purchase-orders/new" }, "New purchase order")),
    h("section", { className: "card" }, table(
      ["PO number", "Vendor", "Date", "Status", ["Total", "num"], ["Billed", "num"], ["Left", "num"], "Billing"],
      orders.map((po) => h("tr", {},
        h("td", {}, h("a", { href: `#/purchase-orders/${po.id}` }, po.po_number)), h("td", {}, po.vendor),
        h("td", {}, day(po.order_date)), h("td", {}, statusTag(po)),
        h("td", { className: "num" }, money(po.total_cents, po.currency)), h("td", { className: "num" }, money(po.billed_cents)),
        h("td", { className: "num" }, money(po.remaining_cents)),
        h("td", {}, billingTag(po), po.pending_invoice_ids.length ? [" ", tag(`${po.pending_invoice_ids.length} waiting`, "warn")] : null))),
      "No purchase orders yet.")));
}

export function orderLines(po) {
  return table(["Item code", "Description", ["Ordered", "num"], ["Billed", "num"], ["Left", "num"], ["Unit price", "num"]],
    po.lines.map((line) => h("tr", {},
      h("td", {}, line.item_code), h("td", {}, line.description), h("td", { className: "num" }, line.quantity),
      h("td", { className: "num" }, line.billed_quantity), h("td", { className: "num" }, line.remaining_quantity),
      h("td", { className: "num" }, line.unit_price))), "No lines.");
}

export async function purchaseOrderPage(page, id) {
  const po = await get(`/purchase-orders/${id}`);
  const change = (status, label) => action(label, async () => {
    await patch(`/purchase-orders/${id}`, { status });
    toast(`${po.po_number} is now ${status}.`);
    page.reload();
  });
  return h("div", {},
    h("div", { className: "head" },
      h("div", { className: "grow" }, h("h1", {}, po.po_number),
        h("p", { className: "sub" }, `${po.vendor} \u00b7 ${po.order_date ? day(po.order_date) : "no date"}`)),
      statusTag(po), billingTag(po),
      po.status === "open" ? [change("closed", "Close"), change("cancelled", "Cancel order")] : change("open", "Open again")),
    h("div", { className: "stats" },
      [["Ordered", po.total_cents], ["Billed on approved invoices", po.billed_cents], ["Left to bill", po.remaining_cents]]
        .map(([name, cents]) => h("div", { className: "stat" }, h("b", {}, money(cents)), h("span", {}, `${name}, ${po.currency}`)))),
    h("section", { className: "card" }, h("h2", {}, "Lines"), orderLines(po)),
    h("section", { className: "card" }, h("h2", {}, "Invoices for this order"),
      table(INVOICE_HEADINGS, invoiceRows(po.invoices), "No invoices refer to this order.")));
}

export async function newPurchaseOrderPage() {
  const { vendors } = await get("/vendors");
  if (!vendors.length) return h("div", { className: "notice" }, h("p", {}, "Add a vendor first. ", h("a", { href: "#/vendors" }, "Go to vendors")));
  const field = (label, control) => h("label", { className: "field" }, label, control);
  const number = h("input", { required: true, maxLength: 200 });
  const vendor = h("select", { required: true }, h("option", { value: "" }, "Choose a vendor"), vendors.map((v) => h("option", { value: v.id }, v.name)));
  const date = h("input", { type: "date" });
  const body = h("tbody", {});
  const problem = h("p", { className: "error", role: "alert" });
  const columns = [["item_code", "Item code"], ["description", "Description"], ["quantity", "Quantity"], ["unit_price", "Unit price (USD)"]];

  function addLine() {
    const row = h("tr", {}, columns.map(([name, label]) => h("td", {},
      h("input", { name, "aria-label": label, required: true, inputMode: ["quantity", "unit_price"].includes(name) ? "decimal" : "text" }))),
    h("td", {}, h("button", { type: "button", className: "small", onclick: () => { if (body.children.length > 1) row.remove(); } }, "Remove")));
    body.append(row);
  }
  addLine();

  const save = h("button", { className: "primary" }, "Create purchase order");
  return h("form", { onsubmit: async (event) => {
    event.preventDefault();
    save.disabled = true;
    problem.textContent = "";
    try {
      const po = await post("/purchase-orders", {
        po_number: number.value, vendor_id: Number(vendor.value), order_date: date.value || null, currency: "USD",
        lines: [...body.children].map((row) => Object.fromEntries([...row.querySelectorAll("input")].map((i) => [i.name, i.value]))),
      });
      toast(`${po.po_number} created.`);
      location.hash = `#/purchase-orders/${po.id}`;
    } catch (error) { problem.textContent = errorText(error); } finally { save.disabled = false; }
  } },
    h("div", { className: "head" }, h("h1", {}, "New purchase order")),
    h("section", { className: "card" }, h("div", { className: "fields" }, field("PO number", number), field("Vendor", vendor), field("Order date", date))),
    h("section", { className: "card" }, h("h2", {}, "Lines"),
      h("div", { className: "scroll" }, h("table", { className: "lines" },
        h("thead", {}, h("tr", {}, columns.map(([, label]) => h("th", { scope: "col" }, label)), h("th", {}))), body)),
      h("button", { type: "button", onclick: addLine }, "Add line")),
    problem, h("div", { className: "row" }, save, h("a", { className: "button", href: "#/purchase-orders" }, "Cancel")));
}

export function addVendor(name, done) {
  ask({
    title: "Add vendor", submit: "Add vendor",
    text: "Check that this is a genuine vendor before adding it.",
    fields: [{ label: "Name", name: "name", required: true, value: name || "" }, { label: "Email (optional)", name: "email" }, { label: "Address (optional)", name: "address" }],
    save: async (values) => done(await post("/vendors", { name: values.name, email: values.email || null, address: values.address || null })),
  });
}

export async function vendorsPage(page) {
  const { vendors } = await get("/vendors");
  return h("div", {},
    h("div", { className: "head" }, h("div", { className: "grow" }, h("h1", {}, "Vendors")),
      h("button", { type: "button", onclick: () => addVendor("", (v) => { toast(`${v.name} added.`); page.reload(); }) }, "Add vendor")),
    h("section", { className: "card" }, table(["Code", "Name", "Also recognized as", "Email"],
      vendors.map((v) => h("tr", {}, h("td", {}, v.vendor_code), h("td", {}, v.name), h("td", {}, v.aliases.join(", ") || "\u2014"), h("td", {}, v.email || "\u2014"))),
      "No vendors yet.")));
}
