# Data model

Defined in `app/models.py`, created by `migrations/`.

| Table | One row is | Changes? |
| --- | --- | --- |
| `vendors` | A supplier, with names it also goes by | Yes |
| `purchase_orders`, `purchase_order_lines` | An order and its items | Status only |
| `documents` | A file as received. Unique by content hash | No |
| `invoices` | The current values of one invoice | Yes, raising `version` |
| `invoice_lines` | A line, and the order line it is linked to | Yes |
| `extraction_runs` | What a provider returned | Insert-only |
| `check_runs` | All findings at one moment | Insert-only |
| `exceptions` | A problem and how it was resolved | Yes |
| `decisions` | An approval, rejection or reopening, with a full copy of the invoice | Insert-only |
| `audit_events` | Something that happened | Insert-only |

Relationships: a document has one invoice. An invoice has many lines, exceptions, runs, decisions and events. An invoice may have no vendor or purchase order yet.

## Design notes

- **Duplicate invoice numbers are allowed by the database.** A reviewer has to be able to see the second one in order to reject it.
- **The original value survives a correction.** It stays in `extraction_runs`, in `invoices.field_meta`, and in the audit event.
- **What was billed is calculated, not stored,** from approved invoices. A stored total could drift from them.
- **`invoice_processing_results` and `invoice_sources`** belong to the first prototype. They are kept but not used. They never recorded amounts or lines, so they could not become invoices.

After changing a model, create a migration and review it: `alembic revision --autogenerate -m "what changed"`. A test fails if models and migrations differ. Triggers are not detected automatically.
