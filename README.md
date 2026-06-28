# Tokopedia Crawler

Small Playwright utility for logging in to Tokopedia with Chromium and saving the
authenticated browser session under `output/`.

## Setup

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m playwright install chromium
```

## Login

### QR login

```bash
python login_tokopedia.py --qr
```

The script runs Chromium headless by default, prints the QR in your terminal,
saves the QR image to `output/tokopedia-qr.png`, and waits up to 2 minutes
for you to scan and approve the login in the Tokopedia mobile app.

After login succeeds it saves:

- `output/tokopedia-state.json` for Playwright `storage_state`
- `output/tokopedia-cookies.json` for raw browser cookies

To wait longer:

```bash
python login_tokopedia.py --qr --login-timeout 300000
```

To choose a custom QR screenshot path:

```bash
python login_tokopedia.py --qr --qr-path /tmp/tokopedia-qr.png
```

To save cookies somewhere else:

```bash
python login_tokopedia.py --qr --cookies /tmp/tokopedia-cookies.json
```

If Chromium fails on the first Tokopedia navigation with
`ERR_HTTP2_PROTOCOL_ERROR`, the script disables HTTP/2 by default and retries.
You can still test without that workaround:

```bash
python login_tokopedia.py --qr --allow-http2
```

To skip terminal QR output:

```bash
python login_tokopedia.py --qr --no-cli-qr
```

To make the terminal QR smaller or larger:

```bash
python login_tokopedia.py --qr --cli-qr-width 64
```

The saved QR screenshot keeps its normal size; this flag only changes terminal
rendering. Use at least `48`; smaller QR output can become unscannable.

To print a copy-pasteable QR image URL/data URL for a VM where you cannot open
a browser:

```bash
python login_tokopedia.py --qr --print-qr-url --no-cli-qr
```

To also print the current Tokopedia login page URL:

```bash
python login_tokopedia.py --qr --print-login-url --print-qr-url --no-cli-qr
```

If the QR page only works in a visible browser on your machine:

```bash
python login_tokopedia.py --qr --headful
```

Headful mode prints the current login page URL automatically so it can be copied
from a VM terminal.

### Logout

Log out the saved Tokopedia session and remove local state/cookie files:

```bash
python login_tokopedia.py --logout
```

To attempt the remote logout but keep local files:

```bash
python login_tokopedia.py --logout --keep-files
```

### Email or phone login

```bash
export TOKOPEDIA_IDENTIFIER="email@example.com"
export TOKOPEDIA_PASSWORD="your-password"
python login_tokopedia.py
```

The script runs Chromium headless by default. If Tokopedia asks for OTP, set
`TOKOPEDIA_OTP` before running or enter the code when prompted:

```bash
TOKOPEDIA_OTP="123456" python login_tokopedia.py
```

If Tokopedia shows a CAPTCHA or other manual security check, run a visible browser:

```bash
python login_tokopedia.py --headful
```

Use the saved session in another Playwright script:

```python
context = await browser.new_context(storage_state="output/tokopedia-state.json")
```

## Check Orders

After login creates `output/tokopedia-state.json`, check orders with:

```bash
python check_orders.py --allow-http2
```

This opens Tokopedia using the saved session, captures order-related
`fetch`/`xhr` JSON API responses, replays the `GetOrderHistory` GraphQL request
directly when the browser request fails, prints API summaries, saves parsed output to
`output/tokopedia-orders.json`, saves matched raw API payloads to
`output/tokopedia-order-api.json`, saves simplified order data to
`output/tokopedia-orders-simple.json`, saves a human-readable active-order report to
`output/tokopedia-orders-report.md`, saves WhatsApp-ready text to
`output/tokopedia-orders-message.txt`, and saves a screenshot to
`output/tokopedia-orders.png`. It does not parse orders from rendered HTML.

The simplified JSON contains product names, prices, order status, and tracking
details when the tracking API is available. It only includes active orders
and keeps the latest tracking history item.

The report includes:

```text
Nama produk
Status terakhir
ETA
Total harga
```

To print only the human-readable report in the terminal:

```bash
python check_orders.py --print-report
```

If `output/tokopedia-orders-simple.json` or `output/tokopedia-orders-report.md`
already exists, this prints local output without opening Chromium or calling
Tokopedia. To force fresh API data:

```bash
python check_orders.py --allow-http2 --print-report --refresh
```

To print WhatsApp-ready message text for BOWAS:

```bash
python check_orders.py --print-message
```

This uses local `output/tokopedia-orders-simple.json` when available, writes
`output/tokopedia-orders-message.txt`, and does not call Tokopedia unless you pass
`--refresh`. BOWAS accepts `POST /send` with JSON `{ "to": "...", "message": "..." }`.
Example:

```bash
MESSAGE=$(python check_orders.py --print-message)
curl -X POST http://localhost:3000/send \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d "$(node -e 'const [to,msg]=process.argv.slice(1); console.log(JSON.stringify({to,message:msg}))' 6281234567890 "$MESSAGE")"
```

To fetch all orders, including completed/canceled orders, with a date filter:

```bash
python check_orders.py --allow-http2 --all-orders --date-from 2026-06-01 --date-to 2026-06-28 --refresh
```

To print the refreshed full-order report:

```bash
python check_orders.py --allow-http2 --all-orders --date-from 2026-06-01 --date-to 2026-06-28 --print-report --refresh
```

The date flags are passed to Tokopedia's `CreateTimeStart` and `CreateTimeEnd`
GraphQL variables. Use `--max-pages` and `--page-limit` if you need to control
how many order-history pages are replayed.

If Tokopedia requires a visible browser:

```bash
python check_orders.py --headful
```
