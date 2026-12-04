# Security design

What JobFinder protects, how, and where the limits are. It is a self-hosted tool meant for you and a few people you trust; this document is written so you can judge whether that fits your situation.

## Threat model

| Protected against | Mechanism |
|---|---|
| One user reading or changing another user's data | PostgreSQL **row-level security** (forced, on every per-user table) plus a single data-access layer; the application connects as an unprivileged role |
| The administrator reading users' content or keys | There is no admin read path to that data; the Admin page shows accounts and totals computed by a SQL function that returns numbers only |
| Leaked database or backup | API keys are **encrypted**, passwords are **argon2id** hashes, sessions are stored as **hashes** |
| Leaked API keys in logs, errors, responses | Redaction filter for known key formats and for the exact keys in use; errors are sanitised |
| Server-side request forgery from crawled or user-supplied URLs | `netguard`: see below |
| Cross-site attacks | Strict CSP (no inline scripts), CSRF token + `Origin` check, `SameSite` cookies, no third-party scripts |
| Brute force | Database-backed rate limiting per IP and per account, temporary lockout |
| Runaway cost | Per-run and per-month limits enforced before every AI call |
| A compromised web or worker container | Non-root, read-only filesystem, all capabilities dropped, `no-new-privileges`; database on a network without Internet access |

## Authentication and sessions

Passwords: argon2id; at least 10 characters; refused if identical to the email address, all digits, or with fewer than 4 distinct characters (there is no breached-password list, so choose a long passphrase). Sessions are server-side: the cookie holds a random 256-bit value and only its SHA-256 is stored. The cookie is `__Host-` prefixed, `HttpOnly`, `Secure`, `SameSite=Lax`; a new session is created at every sign-in; sessions expire after 7 days idle / 30 days absolute and are revoked when the password changes or the account is disabled. Every state-changing request needs the per-session CSRF token and a matching `Origin`.

## Tenant isolation

Every per-user table has `user_id` with `ON DELETE CASCADE`, and a row-level-security policy that is **forced** (it applies even to the table owner). The application role is created without superuser or `BYPASSRLS` and the setup refuses to continue if it has either. Each request sets `app.user_id` for its transaction. A test fails if any code outside the data-access layer imports the business models. Ownership checks answer "not found" rather than "forbidden", so IDs cannot be probed. The suite contains A/B isolation tests (read, update, delete, guessed IDs, lists, exports, bulk actions).

## API keys

Fernet (AES + HMAC) with a master key from the environment, never from the database or code. Every ciphertext is bound to *(user, provider)*; copied to another account it is refused. Keys are decrypted only for the duration of a provider call and are never sent back to the browser. Master-key rotation is supported (`APP_ENCRYPTION_KEY_OLD`, `rotate-encryption-key`). Provider base URLs can only be set by the administrator and must be HTTPS before a key is sent.

## Server-side request forgery (SSRF)

Everything that fetches a URL derived from a user or a web page goes through `netguard`:

- only `http`/`https`, ports 80/443/8080/8443, no credentials in the URL;
- non-public addresses are refused for IPv4 and IPv6, including loopback, private ranges, link-local/cloud-metadata (`169.254.169.254`), multicast, `::ffff:` mapped, 6to4, Teredo and NAT64 forms, and obfuscated forms (`2130706433`, `0x7f.1`, `127.1`); internal names (`db`, `*.local`, `*.internal`, `localhost`) are refused;
- the name is resolved **once**, every answer must be public, and the connection goes to the **validated address** (no DNS rebinding); TLS is still verified for the original name;
- redirects are followed manually (max 5) and re-validated at every hop; response bodies are size-capped.

**Headless Chromium** resolves names itself, which would reopen the rebinding window. It is therefore launched with an internal proxy (`egressproxy`) that performs the same resolve-once/validate/pin steps for every connection (HTTPS via `CONNECT`, without decrypting anything), in addition to a request filter in the browser. Verified inside the container: with the filter deliberately disabled, a bare Chromium could not reach the database host, the web host, the Docker gateway, the metadata address or a public name that resolves to `127.0.0.1`, while public sites worked.

## Polite crawling

`robots.txt` is obeyed (a missing one, HTTP 4xx, means allowed; one that answers with a server error or cannot be fetched means "do not crawl" for a few minutes); at least 2 s between requests to the same site, coordinated through the database so that all users and workers share it; a shared cache of **public** pages only (no user data); identifying User-Agent with your `CRAWLER_CONTACT`; caps on pages and offers per company.

## Web hardening

`script-src 'self'` everywhere with no inline scripts or handlers (a test fails if one is reintroduced); the main page additionally allows `style-src-attr 'unsafe-inline'` for dynamically computed colours (style attributes cannot run code); `frame-ancestors 'none'`, `object-src 'none'`, `base-uri 'none'`, HSTS, `X-Content-Type-Options`, `Referrer-Policy: no-referrer`. Request bodies are size-limited and validated strictly (unknown fields are rejected). Excel exports neutralise formula injection. Uploaded SQLite files (import) are opened read-only, size/row/time-limited, and every value is cleaned before it is stored.

## Containers and network

`web`, `worker` and the migration job run as an unprivileged user with a read-only root filesystem, all capabilities dropped and `no-new-privileges`. PostgreSQL sits on a Docker network marked `internal` (no route to the Internet) and publishes no port. The web port is published on `127.0.0.1` only; reaching it from other devices is up to your VPN (`tailscale serve`).

## Residual risks and limits

- **Chromium runs without its sandbox** inside Docker (it cannot create one). The mitigations above reduce but do not eliminate the risk of a browser exploit from a hostile site; keep Docker and the images updated.
- **The operator is trusted.** Whoever controls the machine or the database can read user data (but API keys stay encrypted without the master key). Do not host accounts for people you do not trust with that.
- **Your tailnet is the perimeter.** Anyone on it who can reach the address can attempt to sign in; sign-in is rate-limited and accounts lock out, but there is **no two-factor authentication**.
- **AI providers receive** profile text, criteria and job-posting extracts for the models you use; their terms apply.
- Administrator actions are written to the server log but there is no dedicated audit table.
- Dependencies are pinned (`requirements.lock`) but not updated automatically; rebuild periodically.
- This is beta software and has not had an independent security review.

Report problems privately: see [SECURITY.md](../SECURITY.md).
