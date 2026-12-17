# heliox-cli

GPU cost visibility for ML infrastructure teams — in your terminal.

## Install

The CLI isn't on PyPI yet. Install it from this repository (Python 3.9 or newer):

```bash
pip install ./cli
```

## Quick start

```bash
heliox config set api-url https://heliox.your-company.com
heliox auth login
heliox costs summary --days 30
```

`heliox auth login` creates an API key for this computer. That takes an owner or admin of a team on
the Growth plan or higher. Signing in again on the same computer replaces it. `heliox auth logout` removes it from
this computer; revoke it under Settings to disable it.

If someone else manages your team's keys, skip the login and set `HELIOX_API_KEY` to a
full-access key. An ingest-only key can send data but not read it.

## Commands

| Command | Description |
|---------|-------------|
| `heliox auth login` | Sign in and store an API key |
| `heliox auth logout` | Remove the stored key |
| `heliox auth whoami` | Show the current team |
| `heliox costs summary` | Total spend, top GPU type, budgets, anomalies |
| `heliox costs by-gpu` | Spend, hours and utilization per provider and GPU type |
| `heliox costs history` | Daily cost trend |
| `heliox jobs list` | GPU jobs, newest first |
| `heliox jobs show <id>` | One job in detail |
| `heliox budgets list` | All budgets |
| `heliox budgets set <project> <amount>` | Set a project's monthly budget |
| `heliox budgets status` | How much of each budget is used |
| `heliox anomalies list` | Recent cost and utilization spikes |
| `heliox inference models` | Tracked inference models |
| `heliox inference summary` | Daily inference cost per model |
| `heliox inference top` | Most expensive inference models |
| `heliox agent deploy` | Deploy the GPU agent DaemonSet |
| `heliox agent status` | Check agent pod health |
| `heliox agent logs` | Show agent logs |
| `heliox config set` / `list` | Change or show the configuration |

## Configuration

Config is stored at `~/.heliox/config.json`. The API key is stored in the OS keyring (Keychain on macOS, Secret Service on Linux, Credential Manager on Windows). Where there is no keyring, such as a server without a desktop, it goes to `~/.heliox/.credentials`, readable by your user only.

Override at runtime with environment variables:

```bash
HELIOX_API_URL=https://my-heliox.internal heliox costs summary
HELIOX_API_KEY=hx_... heliox costs summary
```

## Output Formats

Commands that show data take `--output json`, and most lists also take `--output csv`:

```bash
# Pipe to jq
heliox costs by-gpu --output json | jq '.[].cost_usd'

# Export to CSV
heliox costs by-gpu --output csv > costs.csv
```

## Shell Completion

```bash
heliox --install-completion   # auto-detects bash/zsh/fish
```

## PyPI Publish

```bash
python -m build
twine upload dist/*
```

Or use the Makefile: `make publish`
