# Running the AP workflow

The public queue is a per-session sandbox. Opening **Data Import** and signing in with the operator token switches to the single central AP workspace. Only that workspace uses the connected mailbox and purchasing source. Use synthetic invoices for this case study. A configured model receives rendered PDF pages, including those in the demo. No outgoing mail, payments or ERP writes are performed.

## Local setup

Run `./run.ps1` from the project directory for the existing SQLite demo. For a fresh Windows environment use Python 3.12, install the packages in requirements.txt and install Tesseract with English data. The app discovers Tesseract on PATH or in the standard Windows install folders. Run one web process. Restart after configuration changes.

For a local PostgreSQL deployment copy .env.example to .env and configure POSTGRES_PASSWORD and SESSION_SECRET using separate random URL-safe values. Run `docker compose up --build`. Open http://127.0.0.1:8765. The PostgreSQL volume persists across restarts. The database URL is injected by Compose. The standalone server uses SQLite when DATABASE_URL is empty.

For deployment use Dockerfile or render.yaml with a private repository, one service and a managed PostgreSQL database. Use a stable SESSION_SECRET, HTTPS_ONLY=1 on HTTPS, a separate random AP_ACCESS_TOKEN of at least 24 characters and a private connection URL in DATABASE_URL. Configure the public origin before connecting Google. The health endpoint /healthz checks database connectivity. Keep the hosted demo restricted to synthetic test data and limit access and model spend at the host. The shared operator credential is for the demo and does not establish individual enterprise identities.

## Purchases and advances

Set exactly one of the following in the server environment.

- PROCUREMENT_XLSX points to an absolute path on the server, such as a read-only mounted workbook refreshed by the source system. Use the six-sheet template. Save changes by atomic replacement.
- PROCUREMENT_SQL is a read-only PostgreSQL connection string or a SQLite URL beginning with sqlite:/// followed by an absolute path. Use the six table names and columns from samples/csv. PostgreSQL uses unquoted names in the configured search path. Use text for identifiers, decimal fields for quantities and money, and ISO dates. Include an empty Advances table if there are no advances.

The server reads every 60 seconds and before central approval. Failed validation preserves the last good records, raises a warning and blocks posting. Pending reviews refresh when a snapshot changes. A stale approval attempt returns the updated review. Keep opening approvals and opening advance applications separate from allocations already posted by this app. Do not feed this app's postings back into opening balances.

Advances.csv contains advance_id, vendor_id, po_id, paid_amount, amount_applied and currency. For the local reader, print a separate row such as `Advance ADV-7: 4,000.00` below the gross invoice total. The advance must appear in the independent reading and on the same vendor and order in the register. Missing, repeated, unclear or excessive deductions stop approval. A smaller explicit deduction can use part of the available balance. The gross goods value and PPV stay unchanged. The application is recorded in the same transaction as approval.

## Google connection

### Mode 1 · Local / sandbox OAuth polling (active default — no Pub/Sub needed)

1. Configure a Google Cloud project with the **Gmail API** enabled, a **Web application** OAuth client, and a dedicated test mailbox (e.g. `vanzerltd@gmail.com`). Add the mailbox under **OAuth consent screen / Audience → Test users** while in Testing status.
2. Register `http://127.0.0.1:8765/google/callback` as an Authorized redirect URI and set `PUBLIC_URL=http://127.0.0.1:8765` in `.env` (no trailing slash).
3. Configure `GMAIL_ADDRESS`, `GMAIL_CLIENT_ID`, `GMAIL_CLIENT_SECRET`, `AP_ACCESS_TOKEN` (24+ chars), and `GMAIL_TOKEN_KEY` (generated once with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`). Leave `GMAIL_TOPIC` and `PUBSUB_SERVICE_ACCOUNT` blank.
4. Sign in via **Data Import** and click **Connect Gmail**. The app requests `gmail.readonly`, verifies the configured inbox, encrypts the refresh token, and automatically polls Gmail `history.list` every `GMAIL_POLL_SECONDS` (default **15s**, minimum 5s) for both `messageAdded` (new inbox mail) and `labelAdded` (`INBOX` — so legitimate invoices rescued from Spam via **"Not spam"** auto-sync without duplicates). Untouched Spam is never ingested.
5. For PDFs already sitting in the inbox before connecting, click **Import existing inbox PDFs** once.

### Mode 2 · Optional hosted HTTPS + Cloud Pub/Sub push

1. Set `PUBLIC_URL` to the app’s public HTTPS origin (no trailing slash) and register `PUBLIC_URL/google/callback` as the redirect URI.
2. Create a Pub/Sub topic in the same project, grant Publisher access to `gmail-api-push@system.gserviceaccount.com`, and set `GMAIL_TOPIC` to `projects/PROJECT/topics/TOPIC`.
3. Create an authenticated push subscription pointing to `PUBLIC_URL/google/push` with OIDC audience set to the exact same URL, and set `PUBSUB_SERVICE_ACCOUNT`. When both are set, `mailbox_sync.push_configured()` enables `watch()` registration and `/google/push` instant wakeups alongside polling.
4. Run a controlled test from a separate supplier mailbox: verify clean delivery, thread replay deduplication, discrepancy follow-up/rejection, and linked correction (`INV-44` → `INV-44-R1`). If a run stops mid-read, open it after three minutes and use Retry.

Official references
- [Gmail push notifications](https://developers.google.com/workspace/gmail/api/guides/push)
- [Mailbox synchronization](https://developers.google.com/workspace/gmail/api/guides/sync)
- [Google OAuth for web servers](https://developers.google.com/identity/protocols/oauth2/web-server)
- [Authenticated push](https://cloud.google.com/pubsub/docs/authenticate-push-subscriptions)

## Hosted acceptance run

Use one clean central workspace with the original procurement workbook connected before the first supplier message. Keep the advance example in a separate demo session. Sign in as the AP operator and open Data Import to see the hosted checks. They use recorded notifications, sync times, the source PDF hashes, Gmail attachment records, the recorded reader, explicit reviewer decisions and the posted allocations. They show no token values.

1. For the clean thread use the original INV-45-unfamiliar.pdf. The delivery reference DC-719 should resolve to PO-C without a printed PO. Confirm six units and ₹14,160 gross. The reviewer approves once.
2. For a separate thread use INV-44.pdf. Check the 20% overcharge, review the draft and reject with a reason. The corrected attachment INV-44-R1.pdf must arrive from the same supplier in the same thread. Verify the revision link before approving ten units worth ₹11,800 against PO-A.
3. Reopen Data Import and verify the two posting checks. Restart the service and check they remain verified. Confirm the signed-out browser cannot see the central workspace. Never use the synthetic inbox to make payments.

The local walkthrough uses INV-42 and a fresh session for INV-44. In one live workspace INV-42 would consume the receipt needed by INV-44-R1. This is why the hosted checklist uses INV-45. The checklist complements the disposable database and live model tests. It cannot independently prove provider identity or verify manual correspondence.

## Verification

Run the full local SQLite suite:
- `python -m unittest discover -s tests -v` (**54 tests** covering matching, contention, advances, Gmail OAuth polling, `"Not spam"` `labelAdded` auto-sync, pending clarification, and approval routing).
- `python scripts/evaluate.py` (**95/95** scored extraction and verification checks across 7 synthetic PDFs).
- `python scripts/release_checks.py` (**6/6** release regression checks).

The extra unfamiliar scan test reads an existing `invoice_ssum.pdf` from local history when present and skips when unavailable. Tesseract is required for scan tests.

*(Optional / deferred for submission scope)* For an isolated PostgreSQL test with Docker, run `docker compose -f compose.test.yaml up --build --abort-on-container-exit --exit-code-from tests`. Set `GEMINI_API_KEY` and `AP_TEST_DATABASE_URL` to run `python scripts/verify_live.py` against a disposable PostgreSQL database.

