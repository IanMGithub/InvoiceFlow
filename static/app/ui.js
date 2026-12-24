// Small helpers for building pages. Text is never inserted as HTML.

export function h(tag, props = {}, ...children) {
  const element = document.createElement(tag);
  for (const [name, value] of Object.entries(props || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (name.startsWith("on")) element.addEventListener(name.slice(2), value);
    else if (name in element && name !== "list") element[name] = value;
    else element.setAttribute(name, value === true ? "" : value);
  }
  element.append(...children.flat(3).filter((c) => c !== null && c !== undefined && c !== false));
  return element;
}

export function money(cents, currency) {
  if (cents === null || cents === undefined) return "\u2014";
  const text = plainMoney(cents);
  return currency ? `${text} ${currency}` : text;
}

export function plainMoney(cents) {
  if (cents === null || cents === undefined) return "";
  return (cents / 100).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

export function day(value) {
  if (!value) return "\u2014";
  const [year, month, date] = value.split("-").map(Number);
  return new Date(year, month - 1, date).toLocaleDateString("en-US", { year: "numeric", month: "short", day: "numeric" });
}

export const moment = (value) =>
  value ? new Date(value).toLocaleString("en-US", { dateStyle: "medium", timeStyle: "short" }) : "\u2014";

const STATUS = {
  uploaded: ["Uploaded", ""], processing: ["Processing", ""],
  needs_review: ["Needs review", "info"], approved: ["Approved", "good"],
  rejected: ["Rejected", "bad"], processing_failed: ["Could not be read", "bad"],
};
export const STATUS_NAMES = Object.fromEntries(Object.entries(STATUS).map(([k, v]) => [k, v[0]]));

export function tag(text, kind = "") {
  return h("span", { className: `tag ${kind}` }, text);
}
export function statusTag(status) {
  return tag(...(STATUS[status] || [status, ""]));
}
export function problemTag(invoice) {
  if (invoice.open_critical) return tag(`${invoice.open_critical} critical`, "bad");
  if (invoice.status === "needs_review") {
    return invoice.open_warnings
      ? tag(`Ready, ${invoice.open_warnings} warning${invoice.open_warnings > 1 ? "s" : ""}`, "warn")
      : tag("Ready to approve", "good");
  }
  return "\u2014";
}

let timer;
export function toast(message, bad = false) {
  const box = document.getElementById("toast");
  box.textContent = message;
  box.className = bad ? "on bad" : "on";
  clearTimeout(timer);
  timer = setTimeout(() => { box.className = ""; }, bad ? 7000 : 3500);
}

export function errorText(error) {
  if (Array.isArray(error.details) && error.details.length) {
    return error.details.map((d) => `${d.field.replace(/^fields\./, "").replaceAll("_", " ")}: ${d.message}`).join(" ");
  }
  return error.message;
}

// Disables the button while work runs, so a double click acts once.
export function action(label, work, props = {}) {
  const button = h("button", { type: "button", ...props }, label);
  button.addEventListener("click", async () => {
    button.disabled = true;
    try { await work(); } catch (error) { toast(errorText(error), true); } finally { button.disabled = false; }
  });
  return button;
}

// A form in a dialog. "save" may throw; the message is shown and the dialog stays open.
export function ask({ title, text, fields, submit, danger, save }) {
  const inputs = {};
  const problem = h("p", { className: "error", role: "alert" });
  const button = h("button", { className: danger ? "danger" : "primary" }, submit);
  const form = h("form", { method: "dialog" },
    h("h2", {}, title), text && h("p", {}, text),
    fields.map((f) => {
      const { label, name, area, ...props } = f;
      inputs[name] = h(area ? "textarea" : "input", { name, rows: area ? 3 : undefined, ...props });
      return h("label", { className: "field" }, label, inputs[name]);
    }),
    problem,
    h("div", { className: "row" }, h("button", { type: "button", onclick: () => dialog.close() }, "Cancel"), button));
  const dialog = h("dialog", { onclose: () => dialog.remove() }, form);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    button.disabled = true;
    problem.textContent = "";
    try {
      await save(Object.fromEntries(Object.entries(inputs).map(([k, el]) => [k, el.value.trim()])));
      dialog.close();
    } catch (error) {
      problem.textContent = errorText(error);
    } finally { button.disabled = false; }
  });
  document.body.append(dialog);
  dialog.showModal();
}

export function table(headings, rows, empty) {
  if (!rows.length) return h("p", { className: "empty" }, empty);
  return h("div", { className: "scroll" }, h("table", {},
    h("thead", {}, h("tr", {}, headings.map((t) => {
      const [text, className] = Array.isArray(t) ? t : [t];
      return h("th", { className, scope: "col" }, text);
    }))),
    h("tbody", {}, rows)));
}

export function invoiceRows(invoices) {
  return invoices.map((i) => h("tr", {},
    h("td", {}, h("a", { href: `#/invoices/${i.id}` }, i.vendor || i.vendor_name || i.file_name)),
    h("td", {}, i.invoice_number || "\u2014"),
    h("td", { className: "nowrap" }, day(i.invoice_date)), h("td", { className: "nowrap" }, day(i.due_date)),
    h("td", { className: "num" }, money(i.total_cents, i.currency)),
    h("td", {}, statusTag(i.status)), h("td", {}, problemTag(i))));
}
export const INVOICE_HEADINGS = ["Vendor", "Invoice no.", "Invoice date", "Due date", ["Total", "num"], "Status", "Exceptions"];

const EVENTS = {
  "invoice.received": (d) => `Received ${d.file}`,
  "invoice.resubmitted": (d) => `The same file was sent again (${d.file})`,
  "extraction.started": () => "Reading started",
  "extraction.completed": (d) => `Read ${d.fields} fields and ${d.lines} lines (${d.provider} reader)`,
  "extraction.failed": (d) => d.message,
  "processing.failed": (d) => d.message,
  "invoice.checked": (d) => `Checks ran: ${d.critical} critical, ${d.warnings} ${d.warnings === 1 ? "warning" : "warnings"}`,
  "exception.created": (d) => `Problem found: ${d.message}`,
  "exception.reopened": (d) => `Problem reopened: ${d.message}`,
  "exception.fixed": (d) => `Problem fixed: ${d.message}`,
  "exception.accepted": (d) => `Accepted: ${d.message} Reason: ${d.reason}`,
  "field.corrected": (d) => `Changed ${label(d.field)} from ${show(d.field, d.before)} to ${show(d.field, d.after)}`,
  "field.confirmed": (d) => `Confirmed ${label(d.field)}: ${show(d.field, d.value)}`,
  "lines.corrected": () => "Changed the line items",
  "vendor.chosen": (d) => `Chose vendor ${d.vendor}`,
  "vendor.created": (d) => `Added vendor ${d.name}`,
  "vendor.alias_added": (d) => `Will recognize \u201c${d.alias}\u201d from now on`,
  "purchase_order.created": (d) => `Created ${d.po_number}`,
  "purchase_order.status_changed": (d) => `${d.po_number} changed from ${d.before} to ${d.after}`,
  "invoice.note_added": (d) => `Note: ${d.note}`,
  "invoice.approved": (d) => `Approved${d.reason ? `. ${d.reason}` : ""}`,
  "invoice.rejected": (d) => `Rejected. ${d.reason}`,
  "invoice.reopened": (d) => `Reopened. ${d.reason}`,
  "approval.refused": () => "Approval was refused because critical problems are open",
};
export const label = (name) => String(name).replace(/_cents$/, "").replaceAll("_", " ");
const show = (name, value) => (value === null ? "nothing" : name.endsWith("_cents") ? money(value) : value);

export function timeline(events, withInvoice = false) {
  if (!events.length) return h("p", { className: "empty" }, "Nothing has happened yet.");
  return h("ul", { className: "timeline" }, events.map((e) => h("li", {},
    h("div", {}, (EVENTS[e.event_type] || (() => e.event_type))(e.details)),
    h("div", { className: "when" }, `${moment(e.created_at)} \u00b7 ${e.actor}`,
      withInvoice && e.invoice_id && [" \u00b7 ", h("a", { href: `#/invoices/${e.invoice_id}` }, `Invoice ${e.invoice_number || `#${e.invoice_id}`}`)]))));
}
