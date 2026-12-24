// The review screen: original document beside its data, problems and decision.

import { get, patch, post } from "/static/api.js";
import { addVendor, orderLines } from "/static/orders.js";
import { action, ask, errorText, h, moment, money, plainMoney, statusTag, tag, timeline, toast } from "/static/ui.js";

// [name sent to the API, name in the invoice, label, input type]
const FIELDS = [
  ["vendor_name", "vendor_name", "Vendor name"], ["invoice_number", "invoice_number", "Invoice number"],
  ["po_number", "po_number", "PO number"], ["invoice_date", "invoice_date", "Invoice date", "date"],
  ["due_date", "due_date", "Due date", "date"], ["payment_terms", "payment_terms", "Payment terms"],
  ["subtotal", "subtotal_cents", "Subtotal", "money"], ["tax", "tax_cents", "Tax", "money"],
  ["other_charges", "other_charges_cents", "Shipping, discount", "money"], ["total", "total_cents", "Total", "money"],
  ["currency", "currency", "Currency"], ["vendor_contact", "vendor_contact", "Vendor contact"],
  ["vendor_address", "vendor_address", "Vendor address"],
];
const LINE_FIELDS = [["item_code", "Item code", ""], ["description", "Description", "desc"], ["quantity", "Quantity", "amount"], ["unit_price", "Unit price", "amount"], ["total", "Line total", "amount"]];
const asText = (value, type) => (type === "money" ? plainMoney(value) : value ?? "");

export async function reviewPage(page, id) {
  const [invoice, { events }, { vendors }] = await Promise.all([
    get(`/invoices/${id}`), get(`/audit-events?invoice_id=${id}&limit=200`), get("/vendors"),
  ]);
  const editable = invoice.status === "needs_review";
  const paper = await documentPanel(invoice);
  const form = invoiceForm(invoice, editable, paper, () => updateActions());
  const open = invoice.exceptions.filter((e) => e.status === "open");
  const closed = invoice.exceptions.filter((e) => e.status !== "open");
  const critical = open.filter((e) => e.severity === "critical");

  page.isDirty = form.isDirty;
  page.canLeave = () => !form.isDirty() || confirm("Leave without saving your changes?");

  // Every change goes through here. A conflict means our copy is out of date.
  async function change(work, message) {
    try {
      await work();
      form.reset();
      toast(message);
      await page.reload();
    } catch (error) {
      if (["INVOICE_CHANGED", "WRONG_STATUS", "APPROVAL_BLOCKED"].includes(error.code)) {
        toast(error.message, true);
        form.reset();
        await page.reload();
      } else throw error;
    }
  }
  const version = invoice.version;
  const url = `/invoices/${id}`;
  const correct = (body, message) => change(() => patch(url, { version, ...body }), message);
  const withReason = (title, submit, text, send, danger) => ask({
    title, submit, text, danger, fields: [{ label: "Reason", name: "reason", area: true, required: true, minLength: 3, maxLength: 1000 }],
    save: ({ reason }) => send(reason),
  });

  function problem(e) {
    const buttons = [];
    if (editable) {
      const known = FIELDS.find(([, column]) => column === e.field);
      if (["AMBIGUOUS_DATE", "LOW_CONFIDENCE"].includes(e.code) && known && !e.line_position) {
        const [name, column, , type] = known;
        buttons.push(action(`Confirm ${asText(invoice[column], type)}`, () => {
          if (form.isDirty()) throw new Error("Save or undo your changes first.");
          return correct({ fields: { [name]: asText(invoice[column], type) } }, "Confirmed.");
        }, { className: "small primary" }));
      }
      if (e.code === "LOW_CONFIDENCE" && e.line_position) {
        buttons.push(action(`Confirm line ${e.line_position}`, () => {
          if (form.isDirty()) throw new Error("Save or undo your changes first.");
          const lines = form.lines();
          lines[e.line_position - 1].confirm = true;
          return correct({ lines }, "Line confirmed.");
        }, { className: "small primary" }));
      }
      if (e.code === "LINE_MATCH_UNCONFIRMED") {
        buttons.push(action("Confirm link", () => {
          if (form.isDirty()) throw new Error("Save or undo your changes first.");
          return correct({ lines: form.lines(e.line_position) }, "Link confirmed.");
        }, { className: "small primary" }));
      }
      if (["VENDOR_NOT_RECOGNIZED", "VENDOR_AMBIGUOUS"].includes(e.code)) buttons.push(vendorChooser());
      if (known || e.line_position) {
        buttons.push(h("button", { type: "button", className: "small", onclick: () => form.focus(e) }, "Go to field"));
      }
      if (e.severity === "critical" && e.waivable) {
        buttons.push(h("button", { type: "button", className: "small", onclick: () => {
          if (form.isDirty()) { toast("Save or undo your changes first.", true); return; }
          withReason("Accept this problem", "Accept", e.message,
            (reason) => change(() => post(`/exceptions/${e.id}/accept`, { version, reason }), "Accepted."));
        } }, "Accept with reason"));
      }
    }
    if (e.related_invoice_id) buttons.push(h("a", { href: `#/invoices/${e.related_invoice_id}` }, "Open the other invoice"));
    return h("div", { className: `problem ${e.severity}` },
      h("p", {}, h("strong", {}, e.message)),
      (e.expected || e.actual) && h("div", { className: "compare" },
        e.expected && h("div", {}, h("span", {}, "Expected "), e.expected), e.actual && h("div", {}, h("span", {}, "On the invoice "), e.actual)),
      e.recommendation && h("p", { className: "advice" }, e.recommendation),
      buttons.length > 0 && h("div", { className: "row" }, buttons));
  }

  function vendorChooser() {
    const select = h("select", { "aria-label": "Vendor" }, h("option", { value: "" }, "Choose a vendor"), vendors.map((v) => h("option", { value: v.id }, v.name)));
    const remember = h("input", { type: "checkbox" });
    return [select,
      action("Use this vendor", () => {
        if (!select.value) throw new Error("Choose a vendor first.");
        if (form.isDirty()) throw new Error("Save or undo your changes first.");
        return correct({ vendor_id: Number(select.value), remember_vendor_name: remember.checked }, "Vendor linked.");
      }, { className: "small" }),
      h("label", { className: "check" }, remember, "Remember this name"),
      h("button", { type: "button", className: "small", onclick: () => {
        if (form.isDirty()) { toast("Save or undo your changes first.", true); return; }
        addVendor(invoice.vendor_name, () => { toast("Vendor added."); return page.reload(); });
      } }, "Add as new vendor")];
  }

  const save = action("Save changes", () => correct(form.changes(), "Saved. All checks ran again."), { className: "primary" });
  const undo = h("button", { type: "button", onclick: () => { form.reset(); page.reload(); } }, "Undo");
  const approve = h("button", { type: "button", className: "primary", onclick: () => ask({
    title: `Approve ${money(invoice.total_cents, invoice.currency)}?`, submit: "Approve",
    text: `${invoice.vendor || invoice.vendor_name}, invoice ${invoice.invoice_number}.${open.length ? ` ${open.length} warning(s) are open.` : ""} Approval is final. It does not send a payment.`,
    fields: [{ label: "Note (optional)", name: "note", maxLength: 500 }],
    save: ({ note }) => change(() => post(`${url}/approve`, { version, note: note || null }), "Approved."),
  }) }, "Approve");
  const reject = h("button", { type: "button", className: "danger", onclick: () => withReason("Reject this invoice", "Reject", null,
    (reason) => change(() => post(`${url}/reject`, { version, reason }), "Rejected."), true) }, "Reject");
  const reprocess = h("button", { type: "button", onclick: () => ask({
    title: "Read the document again?", submit: "Read again", fields: [],
    text: "This replaces all current values, including corrections you made.",
    save: () => change(() => post(`${url}/reprocess`, { version }), "The document was read again."),
  }) }, "Read again");
  const hint = h("p", {});

  function updateActions() {
    const dirty = form.isDirty();
    save.hidden = undo.hidden = !dirty;
    approve.disabled = dirty || critical.length > 0;
    reject.disabled = reprocess.disabled = dirty;
    hint.textContent = dirty ? "Save your changes to run the checks again."
      : critical.length ? `${critical.length} critical problem${critical.length > 1 ? "s" : ""} must be resolved before approval.`
        : "All critical checks pass. Ready for your decision.";
  }

  let bar = null;
  if (editable) bar = h("div", { className: "actions" }, hint, save, undo, reprocess, reject, approve);
  if (invoice.status === "processing_failed") bar = h("div", { className: "actions" }, h("p", {}, "Try again, or reject it."), reprocess, reject);
  if (invoice.status === "rejected") {
    bar = h("div", { className: "actions" }, h("p", {}, "Rejected by mistake?"), h("button", { type: "button", onclick: () => withReason("Reopen this invoice", "Reopen", "The rejection stays in the history.",
      (reason) => change(() => post(`${url}/reopen`, { version, reason }), "Reopened.")) }, "Reopen"));
  }
  if (editable) updateActions();

  const last = invoice.decisions.at(-1);
  const po = invoice.purchase_order;
  const failed = invoice.status === "processing_failed";
  return h("div", {},
    h("div", { className: "head" },
      h("div", { className: "grow" }, h("h1", {}, `${invoice.vendor || invoice.vendor_name || "Unknown vendor"} \u00b7 ${invoice.invoice_number || "no number"}`),
        h("p", { className: "sub" }, `${invoice.document.name} \u00b7 received ${moment(invoice.created_at)}`)),
      statusTag(invoice.status),
      h("button", { type: "button", onclick: () => ask({
        title: "Add a note", submit: "Add note", text: "Notes are kept in the history. The invoice stays where it is.",
        fields: [{ label: "Note", name: "note", area: true, required: true, minLength: 3, maxLength: 1000 }],
        save: async ({ note }) => {
          await post(`${url}/notes`, { note });
          toast("Note added.");
          if (!form.isDirty()) await page.reload();
        },
      }) }, "Add note")),
    failed && h("div", { className: "notice bad" }, h("p", {}, invoice.failure_message)),
    last && !editable && !failed && h("div", { className: `notice ${last.action === "approved" ? "good" : "bad"}` },
      h("p", {}, `${last.action === "approved" ? "Approved" : "Rejected"} by ${last.actor} on ${moment(last.created_at)}.${last.reason ? ` ${last.reason}` : ""}`)),
    h("div", { className: "review" }, paper.element, h("div", {},
      !failed && h("section", { className: "card" }, h("h2", {}, `Problems to resolve (${open.length})`),
        open.length ? [...critical, ...open.filter((e) => e.severity !== "critical")].map(problem)
          : h("p", { className: "sub" }, `None. Checked ${moment(invoice.last_checked_at)}.`),
        closed.length > 0 && h("details", {}, h("summary", {}, `Resolved (${closed.length})`),
          closed.map((e) => h("div", { className: "problem" }, h("p", {}, e.message, " ", tag(e.status === "accepted" ? "Accepted" : "Fixed", "good")),
            h("p", { className: "advice" }, `${e.resolved_by}, ${moment(e.resolved_at)}${e.resolution_note ? `: ${e.resolution_note}` : ""}`))))),
      !failed && form.element,
      po && h("section", { className: "card" }, h("h2", {}, h("a", { href: `#/purchase-orders/${po.id}` }, po.po_number), ` \u00b7 ${money(po.remaining_cents, po.currency)} left to bill`), orderLines(po)),
      h("details", { className: "card" }, h("summary", {}, `History (${events.length})`), timeline(events)),
      bar)));
}

async function documentPanel(invoice) {
  const none = (text) => ({ element: h("section", { className: "card paper" }, h("p", { className: "empty" }, text)), show() {}, hide() {} });
  if (invoice.document.media_type !== "application/pdf") return none("This invoice was sent as data, so there is no document to show.");
  const url = `/invoices/${invoice.id}`;
  const link = h("p", {}, h("a", { href: `/api/v1${url}/document`, target: "_blank", rel: "noopener" }, "Open the original PDF"));
  let pages;
  try { ({ pages } = await get(`${url}/pages`)); } catch (error) {
    const panel = none(errorText(error));
    panel.element.append(link);
    return panel;
  }
  const holders = pages.map((p) => h("div", { className: "page" }, h("img", { src: `/api/v1${url}/pages/${p.number}.png`, alt: `Page ${p.number} of the original invoice`, width: Math.round(p.width), height: Math.round(p.height), loading: p.number > 1 ? "lazy" : "eager" })));
  const mark = h("div", { className: "mark", hidden: true });
  return {
    element: h("section", { className: "card paper", "aria-label": "Original document" }, link, holders),
    show(meta) {
      const size = pages[(meta?.page || 0) - 1];
      if (!meta?.bbox || !size) { mark.hidden = true; return; }
      const [x0, y0, x1, y1] = meta.bbox;
      const percent = (v, whole) => `${(100 * v) / whole}%`;
      Object.assign(mark.style, {
        left: percent(x0 - 3, size.width), top: percent(y0 - 3, size.height),
        width: percent(x1 - x0 + 6, size.width), height: percent(y1 - y0 + 6, size.height),
      });
      mark.hidden = false;
      holders[meta.page - 1].append(mark);
    },
    hide() { mark.hidden = true; },
  };
}

function invoiceForm(invoice, editable, paper, changed) {
  const inputs = {};
  let clean = false;
  let linesTouched = false;
  const openFields = new Set(invoice.exceptions.filter((e) => e.status === "open" && e.severity === "critical" && !e.line_position).map((e) => e.field));
  const watch = (input, meta) => {
    input.addEventListener("focus", () => paper.show(meta));
    input.addEventListener("blur", () => paper.hide());
    return input;
  };

  const fields = FIELDS.map(([name, column, text, type]) => {
    const meta = invoice.field_meta[column];
    const original = asText(invoice[column], type);
    const input = watch(h("input", { type: type === "date" ? "date" : "text", value: original, disabled: !editable, inputMode: type === "money" ? "decimal" : "text", maxLength: 5000 }), meta);
    const holder = h("label", { className: `field ${openFields.has(column) ? "bad" : ""}` }, text, input,
      meta?.raw && meta.raw !== original && meta.confidence !== "provided" && type !== "money" ? h("small", {}, `Document says: ${meta.raw}`) : null);
    input.addEventListener("input", () => { holder.classList.toggle("changed", input.value !== original); clean = false; changed(); });
    inputs[column] = { name, input, original };
    return holder;
  });

  const poLines = invoice.purchase_order?.lines || [];
  const body = h("tbody", {});
  const rows = [];
  function addRow(line) {
    const row = { line, inputs: {} };
    const touch = () => { linesTouched = true; clean = false; changed(); };
    const original = line ? { ...line, total: plainMoney(line.total_cents) } : {};
    const cells = LINE_FIELDS.map(([name, text, className]) => {
      const input = watch(h("input", { value: original[name] ?? "", "aria-label": `${text}, line ${body.children.length + 1}`, disabled: !editable, inputMode: className === "amount" ? "decimal" : "text", maxLength: 5000 }), line?.field_meta?.[name === "total" ? "total_cents" : name]);
      const cell = h("td", { className }, input);
      input.addEventListener("input", () => { cell.classList.toggle("changed", input.value !== (original[name] ?? "")); touch(); });
      row.inputs[name] = input;
      return cell;
    });
    const manual = line?.match_method === "manual" ? line.purchase_order_line_id : null;
    const linked = poLines.find((p) => p.id === line?.purchase_order_line_id);
    const automatic = linked && !manual ? `${linked.item_code} (${line.match_method === "suggested" ? "suggested" : "matched"})` : "Match automatically";
    row.select = h("select", { "aria-label": "PO line", disabled: !editable || !poLines.length, onchange: touch },
      h("option", { value: "" }, automatic), poLines.map((p) => h("option", { value: p.id, selected: p.id === manual }, p.item_code)));
    row.element = h("tr", {}, cells, h("td", {}, row.select),
      editable && h("td", {}, h("button", { type: "button", className: "small", "aria-label": "Remove line", onclick: () => { rows.splice(rows.indexOf(row), 1); row.element.remove(); touch(); } }, "Remove")));
    rows.push(row);
    body.append(row.element);
  }
  invoice.lines.forEach(addRow);

  const changedFields = () => Object.values(inputs).filter(({ input, original }) => input.value !== original);
  const element = h("div", {},
    h("section", { className: "card" }, h("h2", {}, "Invoice details"), h("div", { className: "fields" }, fields)),
    h("section", { className: "card" }, h("h2", {}, "Line items"),
      h("div", { className: "scroll" }, h("table", { className: "lines" },
        h("thead", {}, h("tr", {}, LINE_FIELDS.map(([, text]) => h("th", { scope: "col" }, text)), h("th", { scope: "col" }, "PO line"), editable && h("th", {}))), body)),
      editable && h("button", { type: "button", className: "small", onclick: () => { addRow(null); linesTouched = true; clean = false; changed(); } }, "Add line")));

  const form = {
    element,
    isDirty: () => !clean && (linesTouched || changedFields().length > 0),
    reset() { clean = true; linesTouched = false; for (const f of Object.values(inputs)) f.input.value = f.original; },
    // confirmPosition turns that line's suggested link into a confirmed one.
    lines: (confirmPosition) => rows.map(({ line, inputs: cells, select }) => ({
      id: line?.id ?? null,
      ...Object.fromEntries(Object.entries(cells).map(([name, input]) => [name, input.value])),
      po_line_id: select.value ? Number(select.value) : line && line.position === confirmPosition ? line.purchase_order_line_id : null,
    })),
    changes: () => ({
      fields: Object.fromEntries(changedFields().map(({ name, input }) => [name, input.value])),
      ...(linesTouched && { lines: form.lines() }),
    }),
    focus(e) {
      const column = e.field === "total_cents" && e.line_position ? "total" : e.field;
      const target = e.line_position ? (rows[e.line_position - 1]?.inputs[column] || rows[e.line_position - 1]?.inputs.item_code) : inputs[e.field]?.input;
      target?.scrollIntoView({ block: "center" });
      target?.focus({ preventScroll: true });
    },
  };
  return form;
}
