<div align="center">

<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/logo-dark.svg">
    <img alt="LucidIA" src="docs/images/logo-light.svg" height="64">
  </picture>
</h1>

**See what the AI on your machine is actually doing.**

Which agents run, how each one reaches its model, what it sends call by call, what is installed around it, and what it all costs. One local dashboard, nothing to instrument.

[![version](https://img.shields.io/badge/version-0.1.0-5eead4)](CHANGELOG.md) [![license](https://img.shields.io/badge/license-MIT-5eead4)](LICENSE) [![python](https://img.shields.io/badge/python-3.12%2B-5eead4)](pyproject.toml) [![platform](https://img.shields.io/badge/platform-Linux-5eead4)](#limits) [![status](https://img.shields.io/badge/status-public%20preview-f5a524)](#roadmap)

![The live map of the machine: harnesses, LucidIA's proxy, gateways, local servers and providers](docs/images/system-map.png)

</div>

Your machine runs a whole AI ecosystem: agent harnesses in the terminal and the editor, a chat page, local models on Ollama or llama.cpp, a gateway such as LiteLLM, MCP servers, skills, hooks and plugins. Each piece builds context, calls a model and spends tokens. None of them shows you the whole picture.

LucidIA does. It watches the AI traffic of the machine from the outside, as a local proxy, and reads what the harnesses log and declare. Nothing is installed in the programs it watches, and nothing leaves the machine. From the map of who talks to which model down to each block of a single prompt, it shows what runs, what it sends, what the cache keeps and what it costs, the same way for SaaS APIs and local models.

## Quick start

```bash
git clone https://github.com/LAM0269/LucidIA.git lucidia && cd lucidia
uv sync                   # Linux, Python 3.12+, uv: no Node needed, the pages come built
uv run lucidia start      # proxy, collector and dashboard in the background
uv run lucidia connect    # route the harnesses of this machine through the proxy
```

Open **http://127.0.0.1:9084**, use your AI tools as usual, and watch their calls arrive as each answer completes. `uv run lucidia stop` stops everything and points the harnesses back to their model first.

## What you get

### The whole machine, then down to one prompt

- **System**: a live map of the AI traffic (harnesses, proxy listeners, gateways, local servers, providers), how each harness reaches its model, the programs running, the price lists and the settings.
- **Stack**: what is installed and used around the models (skills, hooks, MCP servers, plugins, local models), where each is declared, and when it was last used.
- **Stats**: a period at a glance against the one before: spending by provider, harness and model, cache savings, speed, tool use, context and quota. The top bar keeps today's consumption in view.
- **Explorer**: every call and event stored, to filter, sort and search, raw content included.
- **Sessions**: one conversation as its messages, the rounds of the agent loop inside each, and what every round sent, received and ran, with the context and the price round by round.

### Every call, in one table

![Explorer: one row per call, with context, cache hit, output and latency](docs/images/explorer.png)

### Every conversation, round by round

![A Mistral Vibe session on a local model: context, cache, cost and calls, then each message](docs/images/sessions.png)

### Every block of a prompt, traced to its origin

Open a round of the agent loop: each line of the request says who put it there (you, the harness, a hook, a tool, a skill), why, and when. The cache bar shows what was read back and what was computed again.

![One round of a session: where each block comes from, what the cache kept](docs/images/provenance.png)

<sub>Screenshots: a Mistral Vibe session on gemma4, run locally through Ollama. Nothing left the machine.</sub>

## How it works

```
harness (SaaS)        ──HTTPS_PROXY──► mitmdump :9080 (forward) ──► provider APIs
harness (local)       ──────────────► mitmdump :9082 (reverse) ──► llama-server
harness (Ollama)      ──────────────► mitmdump :9085 (reverse) ──► Ollama
harness (via LiteLLM) ──────────────► mitmdump :9086 (reverse) ──► LiteLLM ──► providers
                                            │
                                            ▼
              parser per provider ─► one record per call ─► SQLite ─► dashboard :9084
harness logs ─► collector ───────────────────────────────────┘
```

A [mitmproxy](https://mitmproxy.org/) addon reads every inference call that goes through. A parser per provider turns it into one vendor-agnostic record (tokens, cache read and write, latency, quota, model, exact content), and SQLite keeps it. A collector reads the harnesses' own logs (sessions, hooks, tool runs) and links them to the calls. A scan of the machine finds the harnesses, local servers and gateways, and what each one declares. The dashboard is a FastAPI server and a React app.

`lucidia connect` points a harness at the proxy by writing a few environment variables into the file it reads them from, and `disconnect` restores them. Nothing is changed system-wide.

## Supported

| Kind                | What                                                | Status                                |
| ------------------- | --------------------------------------------------- | ------------------------------------- |
| Harness             | Claude Code (terminal, VS Code, SDK)                | done                                  |
| Harness             | llama.cpp web UI                                    | done                                  |
| Harness             | Hermes (Nous Research)                              | partial                               |
| Harness             | Mistral Vibe                                        | partial                               |
| Provider            | Anthropic API                                       | done                                  |
| Provider            | llama.cpp (`llama-server`)                        | done                                  |
| Provider            | Mistral API                                         | partial: no recorded call checked yet |
| Provider            | Ollama                                              | partial                               |
| Gateway             | LiteLLM                                             | partial                               |
| Local server routes | llama.cpp slots (KV cache), Ollama models in memory | done                                  |
| Layer               | LifeOS (hooks and skills on top of Claude Code)     | partial                               |

"partial" means it works on what was tested, with known gaps. Each integration has a card listing what it captures and what it does not: [docs/integrations](docs/integrations/README.md), or System › Integrations in the dashboard. `lucidia parsers` says whether a parser was checked against the version installed on your machine.

For a local model, start `llama-server` or Ollama as usual and point the harness at LucidIA's reverse listener instead of the server's own port. The [reference](docs/REFERENCE.md) covers every command, listener and page.

## Roadmap

- **macOS** (Apple Silicon): the same capture and pages, and LucidIA as a background service (systemd on Linux, a LaunchAgent on macOS).
- **Agents**: more agents and agent frameworks followed the way harnesses are today, and subagents drawn in the session they belong to.
- **MCP call proxying**: the calls between a harness and its MCP servers routed through LucidIA, to see each tool call, its arguments and its result next to the model calls.
- **Deeper measures**: time to first token and generation speed per call, the token-by-token cut of a prompt, and where a local model sits in RAM or VRAM.

Ideas and requests are welcome in the issues.

## Security and privacy

LucidIA is a TLS-intercepting proxy: it reads everything a connected harness sends and receives, prompts, files, answers and tool results included. Use it on your own traffic and accounts only.

- **Trust.** mitmproxy creates its certificate authority in `~/.mitmproxy/` on first start. `lucidia connect` makes only the connected harnesses (and the programs they run) trust it, through their own environment. The system's trust store is not touched.
- **Where data lives.** Everything is written to `~/.local/share/lucidia/` (`LUCIDIA_DATA_DIR` to move it), with owner-only permissions, never to the project folder. Keep it out of synced folders (Dropbox, Synology Drive...): a sync client corrupts a live SQLite database.
- **Secrets.** Credentials are removed before anything is written to disk: values of JSON fields named like a token, key, secret or password, and known key formats (JWTs, `sk-...` keys). This is pattern-based and best effort, not a guarantee.
- **Retention.** Raw request and response bodies are kept 30 days by default (System › Settings). The metadata of each call stays.
- **No authentication.** The dashboard and the listeners listen on the loopback interface only. Do not open them to a network.

## Limits

- **Linux only** for now: macOS is on the [roadmap](#roadmap).
- **One machine.** Each install sees its own machine's traffic; there is no central server.
- **Only what goes through the proxy.** Calls made before it started are not captured. An editor session opened before the proxy cannot reach its remote MCP servers until it is reloaded: start LucidIA first.
- **Prices are API list prices.** A call made on a subscription is shown at what the same traffic would cost through the API. A model with no price row has no price: LucidIA never guesses.
- **Some figures are estimates, and say so.** Providers report tokens per request, not per block: a block's tokens are estimated from its share of the characters, and an exact recount can be asked for where the provider has a counting endpoint.
- **Undocumented formats.** Harness logs change with releases. The parsers are checked against given versions, and `lucidia parsers` warns when yours is newer.
- **A public preview.** Version 0.1.0: the record format, the API and the pages will still change. Issues and feedback are welcome.

## Development

```bash
uv sync
uv run python -m unittest discover -s tests       # Python tests
cd web && npm ci && npm run typecheck && npm run build
```

The pages are built into `src/lucidia/dashboard/dist/` and committed, so running LucidIA needs no Node. **Changing the pages does**: Node.js 22 or later, then `npm run build` in `web/` and commit the new `dist/` with your change. `npm run dev` serves the pages live against a running dashboard.

`src/lucidia/` holds the proxy addon, the parsers (`parsers/llm/<vendor>.py`), what is specific to each harness (`clients/<harness>/`), storage, analysis and the dashboard server; `web/` holds the pages. Adding a provider, a harness or a gateway is described in [docs/REFERENCE.md](docs/REFERENCE.md#layout) and [docs/integrations](docs/integrations/README.md).

## License

[MIT](LICENSE)
