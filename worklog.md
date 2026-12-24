# Worklog

## December 2026: revamp

- Invoices, documents, exceptions, decisions and history are now stored. The prototype kept only a verdict.
- Reads PDFs by word position, with no API key. OpenAI is optional and off by default.
- New checks for dates, tax, totals, duplicates, and orders billed over several invoices.
- Review interface with corrections, approval and rejection.
- Database migrations that upgrade a prototype database and keep a backup.
- The public sample demo moved to `app/demo/`, otherwise unchanged.
- An adversarial review found ten defects, six of which allowed approval without a visible problem. All are fixed, with tests in `tests/test_review_findings.py`.

Not done: sign-in, OCR, accounting integrations, background processing. The OpenAI provider has been tested only with a stand-in, never the real service.
