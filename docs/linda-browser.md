# Browser WebSocket authentication

REST and native WebSocket clients authenticate with `Authorization: Bearer`.
The old `?access_token=` flow is rejected, including when a header is also
present. Primary API keys and handshake tickets stay out of URLs.

Serve `examples/linda/browser.js` from the same HTTPS origin as Linda. The helper
accepts an API base such as `/v1/s/alpha`, a plain client name, and an API key. It
POSTs to `/v1/s/alpha/ws-ticket` using the Authorization header. A successful
response sets a Secure, HttpOnly, SameSite=Strict cookie scoped to the matching
WebSocket path; the JSON response contains only the client and expiry duration.
Then it opens `/v1/s/alpha/ws?client=NAME`, with the cookie sent automatically.
The server consumes the ticket before upgrading and clears the cookie.

```javascript
import {connectLinda} from "/linda-browser.js";
const socket = await connectLinda("/v1/s/alpha", "observer", key);
socket.send(JSON.stringify({id: "read-1", op: "rdp", pattern: ["topic"]}));
```

Obtain the key through the application's trusted login/configuration flow. Do
not embed production keys in a page, URL, local storage, or logs. Browser tickets
require TLS; the helper rejects other origins and plaintext HTTP. A page and API
can share an HTTPS reverse-proxy origin. If TLS terminates at the proxy, configure
the canonical public origin explicitly through `start(allowed_origins=[...])`;
do not trust arbitrary forwarded headers. The helper intentionally supplies no
cross-origin CORS credential flow. Native header clients remain supported.

Tickets are 256-bit random values stored only by digest, valid for 30 seconds,
and bound to key/grant, space, client, origin, and handshake purpose. Each can be
consumed once. Expired entries are pruned and issuance is limited to 32 pending
tickets per key and 1000 total by default; overflow returns 429 without creating
an engine. Embedders can set `ticket_ttl` (1–60 seconds), `ticket_capacity`, and
`tickets_per_key` through `start`/`make_app`. Origin checks precede ticket issuance
and browser upgrades; same-origin is the default, with an explicit exact allowlist
available to embedders. All other space authorization still applies.

WebSockets have a maximum session lifetime of one hour by default (configurable
with `ws_session_ttl`, at most one day). The host checks the current key grant
before each message and on its ticker. Revoked, changed-grant, and expired
sessions close with policy code 1008, including idle sessions. The close handshake
has a one-second bound so an unresponsive peer cannot block the ticker.

An embedding administrator can call `KeyTable.revoke(holder)` or atomically
`KeyTable.replace(entries)` after validating an updated key file. Replacing an
old key with a new digest for the same holder rotates it; old tickets and sockets
are invalidated while the holder's scoped ownership remains. The CLI loads a
static file at startup, so file edits alone require a restart to take effect.
There is no unauthenticated key-management endpoint. Already accepted REST
operations retain their admission authorization and may finish after revocation;
restart/cancel them separately if immediate termination is required.

The supported `start()` runner uses `SafeAccessLogger`, omitting all query strings,
headers, and bodies, including on rejected requests. Embedders creating their
own `AppRunner` should pass `access_log_class=linda.auth.SafeAccessLogger`.
Proxies/telemetry must also omit Authorization, Cookie, and Set-Cookie values.
Short-lived tickets are sensitive credentials even though the primary key never
appears in the WebSocket handshake. Reconnect by minting a fresh ticket; replaying
the previous one fails. The structured authentication tests include actual HTTPS
cookie-jar handshakes and synthetic-only credential logging checks.
