import { get, upload } from "/static/api.js";
import { INVOICE_HEADINGS, STATUS_NAMES, action, errorText, h, invoiceRows, table, timeline, toast } from "/static/ui.js";

function uploader(page) {
  const input = h("input", { type: "file", accept: ".pdf,application/pdf", multiple: true, hidden: true });
  const message = h("p", { role: "status" }, "Drop PDF invoices here, or");
  const button = h("button", { type: "button", className: "primary", onclick: () => input.click() }, "Choose files");
  const box = h("div", { className: "drop" }, message, button, input);

  async function send(files) {
    if (!files.length || button.disabled) return;
    button.disabled = true;
    const results = [];
    for (const [index, file] of files.entries()) {
      message.textContent = `Reading ${index + 1} of ${files.length}: ${file.name}`;
      try {
        const { invoice, already_received: repeat } = await upload(file);
        results.push({ invoice, repeat });
      } catch (error) { results.push({ problem: `${file.name}: ${errorText(error)}` }); }
    }
    const problems = results.filter((r) => r.problem).map((r) => r.problem);
    const added = results.filter((r) => r.invoice);
    if (problems.length) toast(problems.join(" "), true);
    else if (added.length === 1) toast(added[0].repeat ? "You already have this file. Here is its invoice." : "Invoice added.");
    else toast(`${added.filter((r) => !r.repeat).length} added, ${added.filter((r) => r.repeat).length} already there.`);
    if (files.length === 1 && added.length === 1) location.hash = `#/invoices/${added[0].invoice.id}`;
    else page.reload();
  }
  input.addEventListener("change", () => send([...input.files]));
  box.addEventListener("dragover", (e) => { e.preventDefault(); box.classList.add("over"); });
  box.addEventListener("dragleave", () => box.classList.remove("over"));
  box.addEventListener("drop", (e) => { e.preventDefault(); box.classList.remove("over"); send([...e.dataTransfer.files]); });
  return box;
}

export async function dashboardPage(page) {
  const data = await get("/dashboard");
  const status = data.by_status;
  const stat = (value, name, query) => h("a", { className: "stat", href: `#/invoices${query}` }, h("b", {}, String(value || 0)), h("span", {}, name));
  return h("div", {},
    h("div", { className: "head" }, h("div", { className: "grow" }, h("h1", {}, "Overview"))),
    uploader(page),
    h("div", { className: "stats" },
      stat(data.total, "Total invoices", ""),
      stat(status.needs_review, "Pending review", "?status=needs_review"),
      stat(data.ready_to_approve, "Of those, ready to approve", "?status=needs_review"),
      stat(status.approved, "Approved", "?status=approved"),
      stat(status.rejected, "Rejected", "?status=rejected"),
      stat(data.open_critical + data.open_warnings, `Open exceptions (${data.open_critical} critical)`, "?status=needs_review&exceptions=1"),
      status.processing_failed ? stat(status.processing_failed, "Could not be read", "?status=processing_failed") : null),
    h("div", { className: "columns wide" },
      h("section", { className: "card" }, h("h2", {}, "Waiting for you, soonest due first"),
        table(INVOICE_HEADINGS, invoiceRows(data.waiting), "Nothing is waiting. Upload an invoice to begin.")),
      h("section", { className: "card" }, h("h2", {}, "Recent activity"), timeline(data.recent_activity, true),
        h("p", {}, h("a", { href: "#/activity" }, "All activity")))));
}

const PAGE_SIZE = 50;

export async function invoicesPage(page, query) {
  const filters = { status: query.get("status") || "", search: query.get("search") || "", exceptions: query.get("exceptions") || "" };
  const offset = Number(query.get("offset")) || 0;
  const go = (changes) => {
    const next = Object.entries({ ...filters, ...changes }).filter(([, v]) => v);
    location.hash = `#/invoices${next.length ? `?${new URLSearchParams(next)}` : ""}`;
  };
  const params = new URLSearchParams({ limit: PAGE_SIZE, offset });
  if (filters.status) params.set("status", filters.status);
  if (filters.search) params.set("search", filters.search);
  if (filters.exceptions) params.set("with_exceptions", "true");
  const data = await get(`/invoices?${params}`);

  const search = h("input", { type: "search", value: filters.search, placeholder: "Vendor, invoice or PO number", "aria-label": "Search invoices" });
  return h("div", {},
    h("div", { className: "head" }, h("div", { className: "grow" }, h("h1", {}, "Invoices"), h("p", { className: "sub" }, `${data.total} found`))),
    uploader(page),
    h("section", { className: "card" },
      h("form", { className: "row filters", onsubmit: (e) => { e.preventDefault(); go({ search: search.value.trim() }); } },
        search, h("button", {}, "Search"),
        h("select", { "aria-label": "Status", onchange: (e) => go({ status: e.target.value }) },
          h("option", { value: "" }, "All statuses"),
          Object.entries(STATUS_NAMES).filter(([k]) => !["uploaded", "processing"].includes(k))
            .map(([value, name]) => h("option", { value, selected: value === filters.status }, name))),
        h("label", { className: "check" }, h("input", { type: "checkbox", checked: Boolean(filters.exceptions), onchange: (e) => go({ exceptions: e.target.checked ? "1" : "" }) }), "With open exceptions")),
      table(INVOICE_HEADINGS, invoiceRows(data.invoices), "No invoices match."),
      h("div", { className: "row" },
        offset > 0 && h("button", { type: "button", onclick: () => go({ offset: Math.max(0, offset - PAGE_SIZE) }) }, "Newer"),
        offset + PAGE_SIZE < data.total && h("button", { type: "button", onclick: () => go({ offset: offset + PAGE_SIZE }) }, "Older"))));
}

export async function activityPage(page, query) {
  const type = query.get("type") || "";
  const load = (before) => get(`/audit-events?${new URLSearchParams({ limit: 50, ...(type && { event_type: type }), ...(before && { before }) })}`);
  const list = h("div", {});
  const more = action("Show older", async () => add((await load(last)).events));
  let last;
  function add(events) {
    if (events.length || !last) list.append(timeline(events, true));
    last = events.at(-1)?.id;
    more.hidden = events.length < 50;
  }
  add((await load()).events);
  const kinds = [["", "Everything"], ["invoice", "Invoices and decisions"], ["exception", "Exceptions"], ["field", "Corrections"], ["purchase_order", "Purchase orders"], ["vendor", "Vendors"]];
  return h("div", {},
    h("div", { className: "head" }, h("div", { className: "grow" }, h("h1", {}, "Activity"), h("p", { className: "sub" }, "This history cannot be edited or deleted.")),
      h("select", { "aria-label": "Kind of activity", className: "auto", onchange: (e) => { location.hash = `#/activity${e.target.value ? `?type=${e.target.value}` : ""}`; } },
        kinds.map(([value, name]) => h("option", { value, selected: value === type }, name)))),
    h("section", { className: "card" }, list, more));
}
