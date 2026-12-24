// Address (#/...) to page. A page returns its element, and may set page.canLeave.

import { getActor, setActor } from "/static/api.js";
import { errorText, h } from "/static/ui.js";
import { activityPage, dashboardPage, invoicesPage } from "/static/lists.js";
import { newPurchaseOrderPage, purchaseOrderPage, purchaseOrdersPage, vendorsPage } from "/static/orders.js";
import { reviewPage } from "/static/review.js";

const routes = [
  [/^\/$/, dashboardPage, "Overview"],
  [/^\/invoices$/, invoicesPage, "Invoices"],
  [/^\/invoices\/(\d+)$/, reviewPage, "Review invoice"],
  [/^\/purchase-orders$/, purchaseOrdersPage, "Purchase orders"],
  [/^\/purchase-orders\/new$/, newPurchaseOrderPage, "New purchase order"],
  [/^\/purchase-orders\/(\d+)$/, purchaseOrderPage, "Purchase order"],
  [/^\/vendors$/, vendorsPage, "Vendors"],
  [/^\/activity$/, activityPage, "Activity"],
];
const view = document.getElementById("view");
let page = {};
let shown = null;
let turn = 0;

async function navigate() {
  const [path, query] = (location.hash.slice(1) || "/").split("?");
  if (location.hash === shown) return;
  if (page.canLeave && !page.canLeave()) { history.replaceState(null, "", shown || "#/"); return; }
  shown = location.hash;
  await render(path, query);
}

async function render(path, query) {
  const mine = ++turn;
  page = { reload: () => render(path, query) };
  const current = page;
  for (const link of document.querySelectorAll("#nav a")) {
    const target = link.getAttribute("href").slice(1);
    if (target === "/" ? path === "/" : path.startsWith(target)) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  let content;
  try {
    const match = routes.map(([pattern, build, title]) => [path.match(pattern), build, title]).find(([m]) => m);
    if (!match) throw new Error("This page does not exist.");
    document.title = `${match[2]} \u00b7 InvoiceFlow`;
    content = await match[1](current, ...match[0].slice(1).map(Number), new URLSearchParams(query));
  } catch (error) {
    content = h("div", { className: "notice bad" }, h("p", {}, errorText(error)));
  }
  if (mine === turn) view.replaceChildren(content);
}

const actor = document.getElementById("actor");
actor.value = getActor();
actor.addEventListener("change", () => setActor(actor.value.trim()));
window.addEventListener("hashchange", navigate);
window.addEventListener("beforeunload", (event) => { if (page.isDirty?.()) event.preventDefault(); });
navigate();
