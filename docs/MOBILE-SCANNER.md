# Mobile barcode scanner

A phone camera can act as a wireless barcode reader for a cashier terminal.
The cashier pairs the phone once per shift from the POS screen; after that,
every barcode the phone sends is looked up and added to the cart by the
existing POS code — the same lookup, stock checks and cart rules the USB
scanner uses.

## How it works

1. On the till, open the shift at a till as usual, then press
   **Phone scanner** beside the barcode box on the POS screen.
2. The terminal shows a pairing QR code (valid for five minutes, usable
   once), the pairing link, and a copyable pairing code.
3. On the phone, scan the QR code with the camera app, or open the link /
   paste the code at `<your ZenPOS address>/scanner`. No cashier login is
   needed on the phone.
4. Tap **Start camera** on the phone and allow the camera permission.
   Point it at a product barcode: the phone sends it to the bound terminal,
   the terminal looks the product up, adds it to the sale, and the phone
   confirms the product name (with a beep/vibration). Unknown barcodes,
   out-of-stock items and scans sent while payment is open are reported
   back to the phone instead of being added.
5. To stop, disconnect from either screen — the button on the phone, or
   **Disconnect phone** in the terminal dialog. Closing the shift or
   signing out also disconnects the phone.

Scanning the same product twice in a row rings it twice (quantity 2), like a
USB scanner: move the phone away and back, tap **Scan again**, or use
**Type code** for a deliberate repeat. A barcode held in front of the camera
is not sent over and over.

## Supported barcodes

EAN-13, EAN-8, UPC-A, UPC-E, Code 128, Code 39 and ITF. Leading zeros are
preserved exactly as printed. Manual entry also accepts the internal
barcodes already in your catalogue.

## Transport and deployment compatibility

There is no WebSocket layer in this deployment (the API is a single-process
Gunicorn service), so the scanner uses short authenticated HTTPS polling:

- phone → `POST /api/v2/scanner/events/` (one barcode, one client-generated
  event id), then polls that event for the terminal's acknowledgement;
- terminal → polls `GET /api/v2/scanner/events/pending/` for its own till
  and shift every two seconds, resolves each barcode through the existing
  `/products/search/` lookup and cart logic, and acknowledges once.

Nothing is queued on the phone for later replay. A scan the terminal does
not answer within 30 seconds expires, and a scan attempted while offline is
reported as not sent — scan again deliberately rather than having a stale
barcode land in a later sale. This works unchanged for Docker/VPS installs,
standalone Windows/Linux installs and the hosted Render/Vercel pair, on the
LAN or over Tailscale, with no third-party relay and no CDN-hosted libraries
(the ZXing decoder is bundled by npm into the phone page only).

## HTTPS and camera access (read this)

Browsers only allow camera access in a **secure context**: HTTPS, or
`localhost` on the device itself. A plain-HTTP LAN address such as
`http://192.168.1.20:5173` will be refused by the phone browser — this is a
browser rule, not a ZenPOS setting, and it must not be worked around by
weakening TLS.

Ways to give the phone a secure origin:

- **Public/VPS install:** your normal HTTPS address (`ZENPOS_HOST` with the
  TLS certificate from the self-hosted runbook). The QR code built from the
  terminal's own origin already points there.
- **Tailscale (recommended for shops):** install Tailscale on the server
  (or the machine running ZenPOS) and on the phone, sign both in to the
  same tailnet, and serve ZenPOS over its MagicDNS HTTPS name
  (`https://<machine>.<tailnet>.ts.net`, via `tailscale serve` in front of
  the app, or your existing reverse proxy with a Tailscale-issued
  certificate). The phone then reaches the till over the encrypted tailnet
  from anywhere, with a hostname browsers trust for the camera. Devices
  outside the tailnet cannot reach it at all.
- **Local Docker/LAN install:** put the same trusted TLS termination in
  front as in the VPS runbook (a real certificate for the hostname the
  phone resolves, e.g. via shop DNS or the phone's hosts/DNS). A
  self-signed certificate only works if the phone OS/browser has been made
  to trust that CA — do not ship that to production tills; prefer
  Tailscale HTTPS or a publicly trusted certificate.

Keep `ALLOWED_HOSTS`, CORS origins and `FRONTEND_URL` set to the hostname
the phone actually uses, exactly as for the cashier browser.

## Security model

- The QR code carries only a **single-use pairing token** (5-minute expiry),
  never a cashier credential. Only SHA-256 hashes of pairing and scanner
  tokens are stored; raw tokens are never logged or written to audit rows.
- Exchanging the pairing token creates a **dedicated scanner session** bound
  to organization + branch + till + cashier + the open shift. The phone
  authenticates with that session token (`X-ZenPOS-Scanner-Token`), not with
  a JWT.
- A scanner token can do only scanner things. The project-wide permission
  class refuses scanner authentication on every ordinary endpoint, so a
  scanner token cannot read the catalogue, customers, payments, reports or
  admin — this is enforced centrally and covered by tests.
- Every request re-checks the binding server-side: cashier active, tenant
  active, till/branch active, shift still open. Closing the shift, signing
  out, or disconnecting from either side revokes the session; a second
  pairing for the same till/shift replaces the first phone.
- Pairing creation requires `sales.create` (and `products.scan` /
  `products.view` at that branch, the same right the POS lookup needs) on
  the cashier's JWT. Pairing claims and scan submissions are rate-limited,
  barcodes are length- and format-checked server-side, and each scan event
  id is unique per session, so a retried submission cannot double-add.
- Events expire after 30 seconds and are acknowledged exactly once;
  acknowledgements from another cashier, till or organization are refused.

## Troubleshooting

**"Camera needs HTTPS" / the camera will not start.**
Open the scanner page over HTTPS (or Tailscale HTTPS) as above. Check the
address bar lock icon on the phone. `localhost` only counts on the phone
itself, never for another machine's LAN address.

**Permission refused.**
Re-open the site settings for ZenPOS in the phone browser, allow Camera,
then tap **Start camera** again. On iPhone Safari, also check
Settings → Safari → Camera.

**Phone says pairing code invalid/expired.**
Codes last five minutes and work once. Generate a new code at the till
(**Regenerate code**) and scan it again. If the shift was closed or the
cashier signed out since the code was made, pair again inside the new shift.

**Scans do not arrive at the till.**
Check both devices are on the same ZenPOS deployment (same address the
terminal uses), the phone shows *connected*, and the till is on the sale
screen — scans are refused while a payment screen is open, by design.
A phone showing *reconnecting…* has lost its network path; scans are not
queued during the gap.

**Flashlight button is greyed out.**
That phone's rear camera does not expose a torch control to the browser
(common on iOS). Scanning still works without it.

**Wrong camera opens.**
Tap **Switch** to cycle cameras; the scanner prefers a rear-facing camera
when labels identify one.

**Not added — "till is taking payment".**
The sale was in payment when the scan arrived. Finish or back out of
payment, then scan the item again.
