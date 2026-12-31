# Security

Please report problems privately through GitHub's "Report a vulnerability". Do not open an issue.

## Protections

| Risk | Protection | Test |
|---|---|---|
| Access to other tenants | Every route checks project and role. Strangers get 404 | Every project route is called as a stranger and as a guest |
| Stolen or forged sessions | Random token, stored as hash, HttpOnly and SameSite cookie, custom header on writes | yes |
| Password guessing | Argon2, equal answers, limits in API and gateway | yes |
| Stolen access keys and account links | Stored as hashes. Keys read one project, expire and can be deleted. Links work once, are checked again when opened and never reach another organization | yes |
| Harmful files | Format check, size limits, archive entry and expansion limits, safe names | yes |
| Attacks through parsers | Worker runs as user 10001, read-only system, no capabilities, memory limit, no internet | checked in the running container |
| SQL injection | Bound parameters only. Attribute filters use a fixed set of operators | yes |
| Server-side requests | No endpoint accepts an address to fetch. Map services are contacted by the browser, and only on hosts in `GEOTWIN_MAP_HOSTS`. Archives cannot refer to outside files | partly |
| Script injection | Content Security Policy, no raw HTML | header is tested |
| Assistant misuse | Only read-only typed tools with the user's rights. Areas come from the user's drawing only | yes, including invented tools |
| Data leaving the system | No project data by default. Online base maps, once chosen, see which area you look at. The offline maps do not. With a language model, question texts and tool descriptions are sent, never records | yes |

## Dependencies

CI runs `pip-audit` and `npm audit`. Result on 2026-12-30: no known problems in npm packages, one in
Python. CVE-2026-137940 (Pillow 13.0.0, a crash in `ImageMath`) has no fixed release. Nothing in
this application or its packages calls `ImageMath`, so CI has an exception for it. Remove the
exception once a fix is out.

## Your part

Use HTTPS, set your own database password, switch off registration after setup, keep backups
elsewhere and encrypted. Stored files are not encrypted by the application.
