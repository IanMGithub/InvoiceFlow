# API

Everything is under `/api/v1`. The running application has a full reference at `/docs`.

| Method and path | Purpose |
| --- | --- |
| `POST /invoices/upload` | Send a PDF as `file`. 201 if new, 200 if already received |
| `POST /invoices` | Send structured data |
| `GET /invoices` | List. Filters: `status`, `search`, `with_exceptions`, `limit`, `offset` |
| `GET /invoices/{id}` | Everything about one invoice |
| `GET /invoices/{id}/document`, `/pages`, `/pages/{n}.png` | The original |
| `PATCH /invoices/{id}` | Correct or confirm values, replace lines, choose a vendor |
| `POST /invoices/{id}/reprocess` | Read the document again |
| `POST /invoices/{id}/approve` | Approve. Optional `note` |
| `POST /invoices/{id}/reject`, `/reopen` | Needs a `reason` |
| `POST /invoices/{id}/notes` | Add a note to the history |
| `POST /exceptions/{id}/accept` | Accept a problem. Needs a `reason` |
| `GET, POST /purchase-orders`, `GET, PATCH /purchase-orders/{id}` | `PATCH` changes the status |
| `GET, POST /vendors` | |
| `GET /dashboard`, `GET /audit-events` | |

**Versions.** Send the `version` you last read with every change. If the invoice changed since, the answer is 409 `INVOICE_CHANGED`.

**Who.** The `X-Actor` header is recorded as the reviewer. It is a label for development, not proof of identity.

**Values.** Send amounts as text: `"1,250.00"`. Dates in corrections are `YYYY-MM-DD`. Responses give totals in cents.

**Errors** always look like this:

```json
{"code": "APPROVAL_BLOCKED", "message": "1 critical exception(s) must be resolved first.", "details": {}}
```

## Example

```bash
API=http://localhost:8000/api/v1
curl -F file=@fixtures/pdfs/missing_invoice_number.pdf $API/invoices/upload
curl -X PATCH $API/invoices/1 -H 'Content-Type: application/json' -H 'X-Actor: Dana' \
  -d '{"version": 1, "fields": {"invoice_number": "INV-7"}}'
curl -X POST $API/invoices/1/approve -H 'Content-Type: application/json' -H 'X-Actor: Dana' \
  -d '{"version": 2}'
```
