# InvoiceFlow

InvoiceFlow takes a vendor's PDF invoice, reads it, checks it, compares it with the purchase order, and puts what is wrong in front of a person who approves or rejects it.

**The problem.** Someone in accounts payable has to read each invoice, retype it, check the arithmetic, find the purchase order, and notice if it was already billed. That is slow, and mistakes cost money.

**The approach.** Software does the reading and checking. A person makes every decision. Nothing is approved automatically, and an invoice with an unresolved critical problem cannot be approved, even by calling the API directly.

## Quick start

You need Python 3.11 or 3.12. No API key is required.

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m scripts.seed_data
.venv/bin/uvicorn app.main:create_app --factory --port 8000
```

Open http://localhost:8000. API reference: http://localhost:8000/docs.

An `invoiceflow.db` from the earlier prototype is upgraded on first start. The old file is kept beside it as `invoiceflow.backup-<time>.db`.

## Five-minute demonstration

The sample files are in `fixtures/pdfs/`. Use a fresh database, and upload each file from the Overview page.

1. **`valid.pdf`** reads cleanly and matches PO-1001. Click a field to see where its value is on the page. Leave this one unapproved for now.
2. **`price_over_po.pdf`** charges $125 for something ordered at $120. Approve is disabled. Accepting the problem needs a written reason.
3. **`ambiguous_date.pdf`** shows 03/04/2026. InvoiceFlow asks which date is meant instead of guessing.
4. **`same_number_different_file.pdf`** is flagged as a duplicate of the first invoice.
5. Go back and approve the first invoice. The others now report that PO-1001 is already fully billed.
6. **`scanned.pdf`** has no readable text, so its details can be typed in beside the image.
7. **Activity** shows every step, with who did it.

## How it works

```
PDF -> store original -> extract text -> typed values -> checks -> exceptions -> person -> decision
                         (rules or AI)                   |  arithmetic and dates
                                                         |  vendor
                                                         |  duplicates
                                                         |  purchase order
```

| Status | Meaning |
| --- | --- |
| `uploaded`, `processing` | Being read |
| `needs_review` | Waiting for a person, with or without problems |
| `approved`, `rejected` | Decided. A rejection can be reopened |
| `processing_failed` | The file could not be read. It can be retried or rejected |

Main features:

- Reads tables using the position of words on the page, not just their order.
- Keeps missing and zero apart, and keeps the original text behind each value.
- Tracks what each purchase order has been billed over several invoices.
- Runs all checks again after each correction, and once more at approval.
- Refuses changes based on an out-of-date view, so two reviewers cannot overwrite each other.
- Keeps an insert-only history, enforced by the database.

More detail: [architecture](docs/architecture.md), [business rules](docs/business_rules.md), [data model](docs/data_model.md), [API](docs/api.md).

## Technology

| Choice | Why |
| --- | --- |
| FastAPI, Pydantic | Typed requests and generated API docs |
| SQLite, SQLAlchemy, Alembic | No server to run; versioned schema changes |
| PyMuPDF | Gives word positions. Used in one module only, so it can be replaced |
| Plain JavaScript modules | A handful of screens do not need a build step |
| OpenAI (optional) | For unusual layouts. Off unless you switch it on |

## Optional AI extraction

Copy `.env.example` to `.env` and set `EXTRACTION_PROVIDER=openai` and `OPENAI_API_KEY`. The text of each invoice, including any bank details printed on it, is then sent to OpenAI. A key alone does not enable this. Values the model returns that are not in the document are flagged, and the built-in reader takes over if OpenAI fails.

## Tests

```bash
.venv/bin/python -m pytest
```

No test uses the network. `tests/test_scenarios.py` follows the 22 required scenarios from upload to decision. `scripts/generate_test_pdfs.py` recreates the sample PDFs.

To import files without the browser: `.venv/bin/python -m scripts.import_invoice FILE ...` (PDF or JSON).

## Limitations

- **No sign-in.** The reviewer name is whatever is typed in. Run it on your own computer only.
- **Local storage.** Files and database are not encrypted by InvoiceFlow.
- **Layouts vary.** The built-in reader handles labelled fields and tables with a header row. It was developed against a small set of samples, so expect to correct some invoices by hand.
- **No OCR.** Scans are typed in.
- **One currency.** USD by default. Other currencies are flagged, never converted.
- **No credit notes, payments or goods-received check.**
- **Large volumes are untested.** Files are read during the upload request.
- **PyMuPDF is licensed under AGPL or commercially.** Check which applies to you before offering InvoiceFlow as a service.

## What could come next

Sign-in and roles, OCR, email intake, accounting system export, and a background queue. The [architecture notes](docs/architecture.md#where-new-parts-would-go) say where each would fit.

## The public sample demo

`app/demo/` is a separate, frozen demo of the first prototype that shows three stored results. It accepts no uploads and shares no code with the application above. It is deployed from the `release/public-demo` branch. See [docs/public_demo.md](docs/public_demo.md).
