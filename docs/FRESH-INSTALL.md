# Fresh-host qualification preview

The next deployment target is a fresh Ubuntu 24.04 host with an existing
SinusBot service. Do not run a fresh installer on a production StreamBot host.

From a reviewed checkout, run the **read-only** check:

```sh
sudo python3 tools/preflight.py
```

The check reports only status labels (or JSON with `--json`); it does not
read session files, cookies, tokens, private configuration, or print addresses.
It checks dedicated service identity, required tools, occupied paths/units,
nftables table conflicts, TCP port, a single default IPv4 route, and supported DNS.
A blocked existing installation is expected and should not be overwritten.

The next install candidate must install the reviewed source and local credentials
outside Git, create a dedicated engine account and egress rules, verify actual
blocked connections before activation, and roll back only resources it created.
It must not disable or replace existing firewall rules or restart SinusBot
without the operator's approval. This preflight does not create any of those
resources and does not prove live firewall isolation.

To run all fixture suites locally (requires Python, Node.js, FFmpeg and ffprobe):

```sh
python3 tools/qualify.py
```

The runner reports failures and timeouts explicitly. These fixtures do not use
real media accounts, and a passing run is not a clean-server deployment test.
Do not enable additional catalogs without authorization. The current public
snapshot is still source-only; a fresh installer, live qualification and
redistribution license are outstanding.
