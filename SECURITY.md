# Security and privacy

Never commit credentials, a rendered SinusBot plugin containing a real shared secret, Telegram session databases, YouTube cookies, Deezer credentials, logs, audio caches, or live VPS configuration. Use the template and keep all operator settings outside the repository. `.gitignore` is a convenience, not a secret scanner.

The reference deployment used a dedicated service identity, loopback-only HTTP, an egress firewall and a local Unix socket. This snapshot does not contain the live firewall configuration. A clean deployment must establish and test equivalent restrictions before accepting untrusted media input. Keep bot permissions limited to trusted users.

Report vulnerabilities through the repository's private vulnerability reporting feature if available, or request a private contact channel without posting exploitation details or secrets in a public issue. Include only sanitized diagnostics.
