# Business rules

**Critical** problems block approval. **Warnings** do not. A critical problem marked "must fix" cannot be accepted with a reason.

## The invoice itself (`app/domain/validation.py`)

| Code | Severity | When |
| --- | --- | --- |
| `MISSING_FIELD` | Critical, must fix | No vendor name, invoice number, invoice date, currency or total |
| `INVALID_VALUE` | Critical; must fix for the fields above | Text is there but cannot be understood, such as February 31 |
| `AMBIGUOUS_DATE` | Critical | 03/04/2026 could be two dates |
| `LOW_CONFIDENCE` | Critical | The value needs a person to confirm it |
| `DUE_BEFORE_INVOICE_DATE` | Critical | |
| `UNSUPPORTED_CURRENCY` | Critical | Never converted |
| `NEGATIVE_AMOUNT` | Critical; must fix for the total | Any amount, including a line total |
| `ZERO_TOTAL`, `SUSPICIOUS_QUANTITY` | Critical | Quantity of zero or less |
| `NO_LINE_ITEMS`, `INCOMPLETE_LINE` | Critical | |
| `LINE_TOTAL_MISMATCH` | Critical | Quantity x unit price is not the line total |
| `SUBTOTAL_MISMATCH` | Critical | Lines do not add up to the subtotal |
| `TOTAL_MISMATCH` | Critical | Subtotal + tax + other charges is not the total |
| `MISSING_DUE_DATE`, `FUTURE_INVOICE_DATE` | Warning | |
| `NO_READABLE_TEXT`, `EXTRACTION_FALLBACK` | Warning | A scan, or the AI provider failed |

Amounts may differ by `AMOUNT_TOLERANCE_CENTS` (1 by default).

## Vendor (`app/domain/vendors.py`)

Names match ignoring case, punctuation and endings such as LLC or Inc. An alias also counts.

| Code | Severity | When |
| --- | --- | --- |
| `VENDOR_NOT_RECOGNIZED` | Critical, must fix | Not in the vendor list. A vendor is never added without a person |
| `VENDOR_AMBIGUOUS` | Critical, must fix | Two vendors share the name |

## Duplicates (`app/domain/duplicates.py`)

An identical file returns the invoice that already exists. Otherwise, against the same vendor's invoices that are not rejected:

| Code | Severity | When |
| --- | --- | --- |
| `DUPLICATE_INVOICE` | Critical | Same invoice number, ignoring case and separators |
| `POSSIBLE_DUPLICATE` | Critical | Same date and total, different number |
| `SIMILAR_INVOICE` | Warning | Lookalike characters (O and 0), an added suffix, or one typo at the same total |

Only the later invoice is flagged, unless the later one is approved first. INV-1001 and INV-1002 are not similar by themselves.

## Purchase order (`app/domain/reconciliation.py`)

An order can be billed over several invoices. Only **approved** invoices use it up. Everything is compared with what is left.

| Code | Severity | When |
| --- | --- | --- |
| `NO_PO_NUMBER`, `PO_NOT_FOUND` | Critical | |
| `PO_VENDOR_MISMATCH`, `PO_NOT_OPEN`, `PO_CURRENCY_MISMATCH` | Critical | |
| `PO_BILLING_UNCLEAR` | Critical | An approved invoice for this order cannot be counted: no quantity, or another currency |
| `LINE_NOT_ON_PO` | Critical | |
| `LINE_MATCH_UNCONFIRMED` | Critical | Matched only by a similar description |
| `QUANTITY_EXCEEDS_PO`, `QUANTITY_NOT_STATED` | Critical | |
| `UNIT_PRICE_MISMATCH` | Critical if higher, warning if lower | Beyond `PRICE_TOLERANCE_PERCENT` (0 by default). Worked out from the line total if no price is shown |
| `AMOUNT_EXCEEDS_PO` | Critical | Compared before tax and shipping |
| `QUANTITY_BELOW_PO`, `PO_LINE_NOT_INVOICED` | Warning | Normal for a partial delivery |
| `PO_HAS_PENDING_INVOICES` | Warning | Others for this order are waiting |

A line is matched by the reviewer's choice first, then its item code, then an identical description. A similar description is only suggested, and only when one order line clearly stands out.

## Decisions

- Approval is an explicit action, is final, and never sends a payment.
- Rejecting, reopening and accepting a problem all need a reason.
- An acceptance covers the facts at the time. If the amounts, items, dates or vendor behind it change, the problem reopens.
- Every correction runs all checks again.
