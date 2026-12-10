# Security policy

## Supported scope

quant-lab is a local-first research and paper-trading codebase. Live/mainnet
trading is intentionally disabled (`LIVE_TRADING_ENABLED = False`), and no
mainnet order path exists.

Please report suspected vulnerabilities privately to the repository owner via
GitHub Security Advisories (the repository **Security** tab → **Report a
vulnerability**) when available, or by opening a minimal issue that contains
no secrets, credentials, or exploit-ready details and asks for a private
contact channel.

## Reporting guidance

Include:

- affected component and commit/version;
- impact and reproduction steps without real credentials or funds;
- suggested mitigation, if known.

Do **not** include API keys, `.env` contents, private keys, account data, or
third-party secrets in issues, logs, or pull requests.

## Handling commitments

Secrets must never be committed. Testnet credentials, if used locally, belong
only in the gitignored `.env` file and must be fake-funds testnet keys. If a
secret is exposed, delete exposed logs/artifacts and rotate it immediately.

## Research-integrity boundary

Security reports about research-code correctness are welcome. Requests to
enable live trading, bypass the risk gateway, reuse consumed holdout data, or
weaken marker guards are out of scope for this policy.
