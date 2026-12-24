# Architecture

One application, one database. Business rules never touch HTTP, the database or a PDF.

| Part | Responsibility |
| --- | --- |
| `app/api/` | Requests, responses, errors. No rules |
| `app/services/` | Workflow steps and transactions |
| `app/domain/` | Rules, as functions from plain data to findings |
| `app/extraction/` | PDF to raw text fields |
| `app/models.py`, `app/db.py`, `migrations/` | Storage |
| `static/app/` | The browser interface |

Dependencies point one way: `api -> services -> domain`. `domain` imports nothing from the rest, which is why `tests/test_rules.py` needs no database.

## Following one invoice

1. `services/ingestion.py` checks the file, stores it under its SHA-256 hash, and creates the document and invoice in one transaction. A repeated file returns the existing invoice.
2. `services/processing.py` opens the PDF (`extraction/document.py`) and asks a provider for the fields.
3. `extraction/interpret.py` turns the provider's text into dates, cents and decimals. Text it cannot read becomes "unreadable", never zero.
4. `services/checks.py` runs every rule and updates the exceptions.
5. `services/review.py` handles corrections, accepted exceptions and decisions.

## Decisions and their tradeoffs

### Providers copy text; one place converts it

A provider returns text exactly as printed, plus where it was. The rules reader and OpenAI then share the same conversion and checks. The alternative, letting the model return numbers, hides mistakes: `$1,250` returned as `125` looks perfectly valid. Text that cannot be found in the document is marked low confidence, so invented values always reach a person.

### Findings and exceptions are different things

A *finding* is what a rule says now. An *exception* is a problem someone works on over time. Each finding has a fingerprint (rule, field, line, related invoice), so the same problem stays one exception across repeated checks. It closes itself when the problem goes away.

Accepting an exception covers the values seen at the time. If they change, or the facts behind them do (`_basis` in `services/checks.py`), it reopens. Otherwise, accepting a $5 difference would also accept a later $5,000 one.

### Approval checks everything again

An invoice can be fine when it is checked and wrong an hour later, because another one used up the purchase order. So approval claims the invoice, reruns all checks on current data, and decides in the same transaction.

The claim is `UPDATE ... WHERE id = ? AND version = ?`. It takes SQLite's write lock before the checks read anything, so two approvals cannot both use the last of an order. On PostgreSQL this would also need a lock on the purchase order row, or serializable transactions.

### One decision can change other invoices

Approving, rejecting or correcting an invoice rechecks waiting invoices with the same order or vendor. If their findings change, their version goes up, so a reviewer who still has the old findings on screen cannot act on them.

### Money

Totals are whole cents. Quantities and unit prices are `Decimal`, stored as text because SQLite has no exact decimal type. That allows 1.5 hours and $0.0125 each. Rounding is half up, to the cent.

### History

`audit_events`, `decisions`, `check_runs` and `extraction_runs` are insert-only. Triggers refuse changes, which stops mistakes in code. They do not stop someone with direct access to the file, who can remove a trigger.

An event is saved in the same transaction as the change it describes, so neither exists without the other.

### Upgrading the database

SQLite cannot reliably undo half a schema change. The upgrade therefore runs on a copy, which replaces the original only when finished. The original is kept as a backup.

### Processing during the request

Simple, and enough for one person. The cost is that a slow AI call holds the upload open. Work interrupted by a restart is marked as failed at the next start, and can be retried.

## Security

In place: size, type and page limits; stored names that never come from the user; requests from other websites refused; a host allowlist; a strict content security policy; no invoice contents in logs or error messages.

Not in place: sign-in, permissions, encryption at rest, malware scanning.

## Where new parts would go

| Addition | Where |
| --- | --- |
| Email or cloud intake | A new caller of `ingest_pdf` with its own `source_type` |
| Another AI provider, or OCR | A class with `extract()`, added in `extraction/registry.py` |
| Another check | A function listed in `RULES` in `domain/validation.py` |
| Sign-in | Replace `get_actor` in `api/deps.py` |
| Accounting export | A service that reads approved invoices and their decision snapshots |
| Background processing | Call `process_document` from a worker. It already takes only an id |
