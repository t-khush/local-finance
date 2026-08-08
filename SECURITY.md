# Security policy

## Current deployment boundary

Local Finance is intended for one person or household on a trusted machine,
private LAN, or protected tailnet. It currently has no application-level login.
The default public configuration binds to `127.0.0.1`; changing the bind address
to `0.0.0.0` exposes it to every interface permitted by the host firewall.

Do not publish the port directly to the public internet. Use a private VPN,
Tailscale ACLs, or an authenticated HTTPS reverse proxy.

## Sensitive data

- `.env`, `data/`, statement PDFs/CSVs, extracted text, SQLite files, and
  bank-provider credentials must not be committed.
- The SimpleFIN access URL contains a provider username and password. It is
  stored in plaintext in the private local SQLite database and never returned
  to the browser.
- Brokerage statements are parsed locally.
- Market quote requests disclose ticker symbols to the configured provider.
- Bank synchronization discloses the linked remote account IDs and requested
  date window to SimpleFIN as required by its API.

## Reporting

Do not open a public issue containing statements, account numbers, credentials,
or database files. Remove sensitive data and provide the smallest reproducible
sample.
