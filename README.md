# Harvest

> **Languages:** [English](README.md) · [Русский](README.ru.md)

QA stand for EVM testnets: wallet fleets with behavioral profiles, transaction
scenarios, network health metrics and run reports. It includes a web portal and a
Telegram bot. The full Russian documentation is in [README.ru.md](README.ru.md).

**Site:** https://ssrjkk.github.io/harvest/  
**Bot:** https://t.me/harvest_testnet_bot  
**Source:** https://github.com/ssrjkk/harvest

## Screenshot

![Harvest](docs/screenshots/shot-hero.png)

Testnets only. The project does not promise airdrops, points or profit; networks can
close and activity may not be counted.

Transaction execution is limited to the built-in testnet registry (including Arc).
Unknown chain IDs, production IDs and the Flop placeholder are refused before
broadcast. Harvest checks the RPC chain ID before signing and on every broadcast
attempt; use an approved testnet configuration. This check prevents accidental
misconfiguration but is not proof of a malicious RPC's identity.

## Features

- Read-only RPC smoke scenario with versioned JSON evidence.
- Bounded sequential RPC soak observation with explicit progress checks.
- Offline synthetic load and fault-injection checks with explicit verdicts.
- Configurable wallet cycle execution; real endpoint load and failover verdicts are not implemented.
- Multi-wallet execution with configurable concurrency and cycles.
- Multi-RPC failover, EIP-1559 fallback and faucet handling.
- Local and published dashboards with PnL aggregates and health metrics.
- Telegram control, history, configuration helpers and wallet export.
- Optional encrypted wallet publication for a cloud bot.
- Windows-first CLI and PyInstaller distribution.

## Quick start

```powershell
pip install -r requirements.txt
python main.py
python auto.py --wallets 3 --cycles 5
python auto.py --doctor
```

Use `config.example.yaml` as the base for a network configuration. The repository
also contains network-specific configs and a transfer-only preset.
Contract actions with invalid or placeholder addresses are refused, never silently
replaced by transfers. Configure valid contracts or explicitly select transfer actions.

## Portal

```powershell
pip install -r requirements-portal.txt
python -m portal
```

The portal runs on http://127.0.0.1:8080. Configure `PORTAL_SECRET`,
`TELEGRAM_BOT_TOKEN`, `FARMER_MASTER_KEY` and `WALLETS_KEY` through environment
variables. Never commit wallet keys or bot tokens.

### Separate web authentication from database encryption

For existing installations, back up the database and preserve the exact current
encryption key; do **not** generate a replacement key for an encrypted database.
If an existing SQLite encrypted record is readable but none of the available keys
can decrypt it, startup refuses to select or generate a replacement key.
New local key files are published atomically without replacing an existing file;
concurrent initialization preserves the winning key. Use a filesystem supporting
hard links for local key creation, or provision the original key explicitly.
Set `HARVEST_DB_MASTER_KEY` to that 64-hex key, or keep the existing key file.
Generate a verifier locally using a separate strong passphrase:

```bash
python -c "from getpass import getpass; from portal.auth import make_password_hash; print(make_password_hash(getpass('Portal password: ')))"
```

Set `PORTAL_PASSWORD_HASH` to the resulting entire string. Use literal quoting
when configuring the value in a shell (it contains dollar signs). Remove the
legacy `FARMER_MASTER_KEY` variable after preserving the database key.
When the separate verifier or database key variable is configured, the legacy
master-key login is disabled. The old configuration remains supported for
migration only; avoid it for network-facing installations.

The web API's decrypted wallet export is disabled by default. For a private,
trusted installation only, explicitly set `PORTAL_ALLOW_SECRET_EXPORT=1` and
use HTTPS. Configure `PORTAL_PASSWORD_HASH` as above: every export requires
re-entering that separate portal password in the JSON POST body. A legacy DB
key or an authenticated session alone cannot export secrets. Password checks
share the login rate limit. Open-access installations cannot use this endpoint.
Telegram and Mini App secret export are separately disabled by default. Enable
`PORTAL_ALLOW_TELEGRAM_SECRET_EXPORT=1` only for an isolated testnet installation,
set `TELEGRAM_OWNER_ID` and include that owner in `TELEGRAM_ALLOW_IDS`. Other
users cannot export or reveal secrets; group chats cannot reveal keys or collect
export passwords. Telegram spoilers and auto-deletion are not encryption.
Mini App export confirmations expire after five minutes, are single-use and
are invalidated by a portal process restart. The portal is a single-process
service; multi-worker operation would require a shared confirmation store.

Google OAuth validates ID-token claims and its RS256 signature against Google's
fixed HTTPS JWKS endpoint. Missing keys or an unavailable endpoint deny login;
no unsigned fallback is used. Verified key sets may be cached for up to five
minutes, subject to Google's Cache-Control and Age headers. Expired keys are
never accepted when refresh fails; unknown key IDs wait for cache expiry.

## Read-only RPC smoke check

```bash
python tools/run_rpc_scenario.py --config config_arc.yaml
```

The command verifies chain ID, block height and retrieval of that exact block.
It emits a JSON run ID, per-step evidence, timings and a final verdict. Exit 0
means pass, 1 means a failed assertion, and 2 means blocked or inconclusive.
It does not send transactions, access wallets or prove long-term chain health.
Only approved testnet IDs are accepted; the Flop placeholder is blocked.

To keep a local history (use a separate QA archive, never a wallet database):

```bash
python tools/run_rpc_scenario.py --config config_arc.yaml --store qa-runs.db
python tools/run_rpc_scenario.py --history --store qa-runs.db --limit 20
```

All completed verdicts, including blocked configuration attempts, can be stored.
The archive is opt-in, preserves run IDs without overwriting, and is not published.
Existing wallet or unrelated SQLite databases are refused rather than modified.
History reads are bounded to 100 reports, with a 128 KiB per-report limit.
Malformed or mismatched archived reports fail closed rather than being displayed. Exit 3 signals an archive I/O error;
a generated run report remains on stdout even if storage fails. No automatic
retention is implemented yet. To view reports in the private portal, set
`PORTAL_QA_ARCHIVE` to the same trusted local QA archive path. The read-only
history panel is disabled by default and unavailable in open-access mode.
Only point it at an archive generated by the local QA runner. The portal
can filter the latest 20, 50 or 100 reports and download individual QA JSON.

### Short RPC observation window

```bash
python tools/run_rpc_scenario.py --config config_arc.yaml --scenario soak --samples 3 --interval 10 --store qa-runs.db
```

Runs 2–12 sequential smoke samples, with 5–60 seconds between samples and
at most three RPC calls per sample. A pass requires every sample to pass
and at least one observed block-height increase. A height regression or
contradictory RPC response fails this strict observation policy; legitimate
reorganizations can cause such a result. No progress or transport errors
are inconclusive. This is a short read-only observation, not a stress or
long-duration production soak test. Reports can be viewed in the same archive.

### Offline fault injection

```bash
python tools/run_rpc_scenario.py --chaos-offline --store qa-runs.db
```

Checks the actual smoke runner against six deterministic fixtures: baseline,
wrong chain, transport failure, injected timeout, malformed block and recovery.
PASS means classification and dependent-step blocking matched expectations.
The report is explicitly synthetic; it does not measure a real RPC or validate
network failover. No endpoint or wallet is accessed.

### Offline concurrency check

```bash
python tools/run_rpc_scenario.py --load-offline --runs 12 --concurrency 3 --store qa-runs.db
```

Up to 24 synthetic smoke runs with at most four simultaneous fixture calls.
The check verifies per-run isolation, expected request sequences, unique IDs,
and concurrency bounds. Local sample timings (nearest-rank p50/p95) are
diagnostic, not network latency or an endpoint throughput benchmark.
No external requests or transactions are made. Reports are marked synthetic.

## Network discovery safety

`python -m core.netdiscovery --scan --hunt --max-blocks 10 --out config_auto.yaml`
produces a local template for an approved testnet. Observed addresses and
selectors are unverified metadata only: they are not executable contract
calls. Review ABI and arguments independently. The generated template has
only the transfer action and disables faucet funding by default. Discovery
does not authorize a run or prove contract identity. Block scans are capped
at 30; failed discovery never reports an unwritten configuration as saved.
Discovery and QA share a read-only HTTPS transport with no redirects, strict
JSON-RPC response IDs and bounded bodies (8 MiB discovery, 1 MiB QA).

## Checks

```bash
python tools/verify_site.py
pytest -q
```

For responsive screenshots across viewports, themes and languages:

```bash
python tools/shoot_site.py --matrix
```

## Documentation

- [Russian README](README.ru.md)
- [Full documentation](DOCUMENTATION.md)
- [Site docs](https://ssrjkk.github.io/harvest/docs.html)
- [Demo](https://ssrjkk.github.io/harvest/demo.html)
- [Security policy](SECURITY.md)

## License

MIT — see [LICENSE](LICENSE).

**Made by [ssrjkk](https://github.com/ssrjkk).**
