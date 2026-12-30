# LucidIA: reference

Everything LucidIA does, command by command and page by page. The overview is in the [README](../README.md).

LLM memory/context/cache observability. A local mitmproxy captures every LLM call (SaaS APIs and a local llama.cpp server), normalizes it into one vendor-agnostic record, stores it in SQLite and shows it live in a web dashboard: tokens, prompt cache read/write, latency, quota, and the exact content exchanged.

```
harness (Claude Code, ...) ──HTTPS_PROXY──► mitmdump :9080 (forward) ──► api.anthropic.com, ...
harness (local)           ──────────────► mitmdump :9082 (reverse) ──► llama-server :8090
harness (Ollama)          ──────────────► mitmdump :9085 (reverse) ──► Ollama :11434
harness (via LiteLLM)     ──────────────► mitmdump :9086 (reverse) ──► LiteLLM :4000 ──► providers
                                               │ addon.py
                                               ▼
                         parsers/llm/<vendor>.py ─► LLMContract ─► lucidia.sqlite ─► dashboard :9084
```

## Install

Requires Linux, Python ≥ 3.12 and [uv](https://docs.astral.sh/uv/). The pages come built: Node.js 22 or later is needed
only to change them (`npm ci && npm run build` in `web/`).

```bash
uv sync
```

mitmproxy generates its CA in `~/.mitmproxy/` on first start. Harnesses must trust it to be intercepted (see [Harness](#harness)).

## Data folder

Everything LucidIA writes (database, rules, run files, logs, `--save` captures) lives in `~/.local/share/lucidia/`
(`$XDG_DATA_HOME/lucidia/` when set, `LUCIDIA_DATA_DIR` to move it), never in the project. **Keep it out of any synced
folder** (Synology Drive, Dropbox...): a sync client rewrites a live SQLite file without its `-wal` and corrupts it.
To keep a copy, sync a snapshot instead: `sqlite3 ~/.local/share/lucidia/lucidia.sqlite "VACUUM INTO '<dir>/lucidia.sqlite'"`.
The folder is its owner's only: every `lucidia` command sets umask 077 and removes the group and other permissions left
on it (`config.secure_data_dir`). A log over 10 MB is moved to `<name>.1` when its program starts.

## Quick start

```bash
uv run lucidia start                # proxy, collector and dashboard (http://127.0.0.1:9084) in the background;
                                    # the proxy connects the harnesses (Claude Code, Hermes, Mistral Vibe): see Harness
uv run lucidia status               # are they running and working, which harnesses go through the proxy
claude                              # a new session goes through the proxy
uv run lucidia stop                 # stops everything, and disconnects the harnesses first
```

Every call of a connected harness shows up in the dashboard as soon as its response completes.

## Proxy

```bash
uv run lucidia proxy start                # headless (mitmdump)
uv run lucidia proxy start --web          # mitmweb instead, web UI on http://127.0.0.1:9083
uv run lucidia proxy start --save         # also write every flow to ~/.local/share/lucidia/flows/<timestamp>.mitm
uv run lucidia proxy start --no-addon     # pass-through only, nothing written to SQLite
uv run lucidia proxy start --addon <file> # load another mitmproxy addon instead of the default one

uv run lucidia proxy status
uv run lucidia proxy stop
```

Options can be combined (`--web --save`). The proxy runs detached; its output goes to `~/.local/share/lucidia/mitmdump.log`.
`lucidia proxy start` waits until its listeners answer and the capture addon is loaded, and says so when it does not
(with the end of its log).

## Services: status, start, stop, restart

LucidIA runs three background programs: the **proxy** (mitmdump with the capture addon), the **collector** (reads the
harnesses' own logs) and the **dashboard**. `core/` sees and drives them, for the CLI and for the dashboard alike: it is
shared code, not a process of its own.

```bash
uv run lucidia status                     # state of the three, with a real check for each
uv run lucidia start [proxy|collector|dashboard|all]
uv run lucidia stop [proxy|collector|dashboard|all]
uv run lucidia restart [proxy|collector|dashboard|all]
```

- **States.** `running` (works), `unhealthy` (there, but a check fails), `dead` (its run file is left, its process is
  gone, or its pid now belongs to another program), `stopped`. On trouble, the end of its log.
- **Checks.** Proxy: its listeners answer (forward, llama-server's, Ollama's), and the capture addon is loaded in this very process (it leaves its pid in
  `~/.local/share/lucidia/proxy.addon` once mitmdump is up). Collector: its beat (`~/.local/share/lucidia/collector.beat`, rewritten every 10 s) is less
  than 30 s old. Dashboard: `/api/health` answers with the pid of its run file. A program started by an older LucidIA
  shows `?` on the checks it cannot pass yet: restart it once.
- **Options.** A run file per program (`~/.local/share/lucidia/lucidia.pid`, `collector.pid`, `dashboard.pid`) keeps its pid, the
  options it runs with and its command. `start` and `restart` apply its **settings** (ports and options: the
  System › Settings, or `~/.local/share/lucidia/services.json`, which holds only what differs from the defaults;
  checked before being written: no port taken twice, the proxy never forwarding to itself). Options given to
  `lucidia proxy start ...` or `lucidia dashboard ...` are for that run only, their defaults are the settings; the
  status says when a program runs with other options than its settings. `--save`: a new capture file at each start,
  never the previous one.
- **Dashboard.** Every top bar shows one dot per program (proxy, collector, dashboard, in this order) and `services`,
  or the name of the ones not running. A click opens the details, the end of the log of one in trouble, and start,
  stop, restart (`POST /api/services/{name}/{action}`, behind `X-Lucidia-Confirm: service`). The dashboard only
  restarts itself from its page: a separate process does it, the page reloads on the new one. A dashboard run in a
  terminal (`lucidia dashboard`) is seen too; restarting it moves it to the background (`~/.local/share/lucidia/dashboard.log`).
- **Restarting the proxy** cuts the harnesses routed through it for a moment.
- **`LUCIDIA_DATA_DIR`** moves the data folder elsewhere (database, run files, logs), for a second instance that never
  touches the first one (tests: also pass other ports). See [Data folder](#data-folder).

> **The reverse listeners only listen on 127.0.0.1.** They forward everything to the local servers, with no authentication: with `--agent` or `--tools`, llama-server runs tools for whoever calls `POST /tools` (shell commands, file writes), and Ollama pulls and deletes models for whoever calls `/api/pull` or `/api/delete`, so an open port does it for anyone on the network. `--reverse-host 0.0.0.0` opens both on purpose.

> **The forward listener only listens on 127.0.0.1, and never relays to this machine** (loopback, in any written form) nor
> to a link-local address such as a cloud's metadata endpoint (`capture/mitm/guard.py`): open to the network, it would
> have reached every service that listens on 127.0.0.1 only, the dashboard first. The harnesses reach this machine
> directly (`NO_PROXY`). **The dashboard answers only requests that name this machine** (a website whose name resolves to
> 127.0.0.1 is refused: DNS rebinding), and listens on the loopback only until it has authentication.

**One listener per local server.** Each local server (llama-server and Ollama today, declared in `LOCAL_SERVERS` of
`parsers/local_server.py`) has its own reverse listener. The capture addon writes in each flow which one it came in on
(`flow.metadata`, saved with the flow: a replay finds it again), and each parser only takes the flows of its own
server. A reverse flow captured before servers had their own listener has no mark: it is the first server's. Ollama's clients point at the listener instead of Ollama
(`OLLAMA_HOST=127.0.0.1:9085`). Its calls are stored as Ollama reports them (`parsers/llm/ollama.py`, written against
the real answers of `tests/fixtures/ollama/`): native `/api/chat` and `/api/generate`, OpenAI-compatible `/v1/chat/completions`
and `/v1/completions`. Ollama gives how many prompt tokens it took back from its cache, not which ones: the pages show
the counts, with no cache border.

| Port     | Role                                         | Option                  |
| -------- | -------------------------------------------- | ----------------------- |
| `9080` | forward listener, SaaS harnesses (HTTPS_PROXY), 127.0.0.1 only | `--forward-port`      |
| `9082` | reverse listener, forwards to llama-server (127.0.0.1 only) | `--reverse-port`, `--reverse-host` |
| `8090` | llama-server target                          | `--local-target-port` |
| `9085` | reverse listener, forwards to Ollama (same interface as `9082`) | `--ollama-port` |
| `11434` | Ollama target                               | `--ollama-target-port` |
| `9086` | reverse listener, forwards to LiteLLM, a gateway (same interface as `9082`; can be turned off) | `--litellm-port`, `--litellm/--no-litellm` |
| `4000` | LiteLLM target                              | `--litellm-target-port` |
| `9083` | mitmweb UI (only with`--web`)              | `--web-port`          |
| `9084` | LucidIA dashboard                            | `dashboard --port`    |

> **`--save` writes flows unredacted**, credentials included (`Authorization`, cookies, API keys). Keep `~/.local/share/lucidia/flows/` out of any shared or synced location. The SQLite copy (`raw_flows`) is redacted: credential headers (also under a proxy's prefix: `x-llama-server-proxy-header-authorization`), plus in bodies and start lines the string values of JSON keys naming a credential (`access_token`, `worker_jwt`, `client_secret`, `api_key`...) and known token formats wherever they appear, prompts included (JWTs, `sk-ant-...`). See `capture/mitm/raw.py`.

## Harness

**SaaS harnesses (Claude Code, Hermes, Mistral Vibe): `lucidia connect`.** LucidIA routes a harness through its forward
listener by writing a few variables into the file the harness reads its environment from, and puts back what was there
on `disconnect`. Nothing to export in a terminal, no service unit to change.

```bash
uv run lucidia connect              # every harness on this machine (or: connect claude_code, connect hermes, connect vibe)
uv run lucidia disconnect hermes    # one at a time
uv run lucidia status               # services, then which harnesses go through the proxy
```

The same from the dashboard: settings › Services › proxy › *Harnesses through the proxy*. The proxy connects the harnesses
that want it when it starts (`lucidia start`), and disconnects them all when it stops (`lucidia stop`): a harness is
never left pointing at a stopped proxy. A harness disconnected by hand stays off at the next start until it is
connected again. A restart of the proxy keeps them connected (rewritten if its port changed). If the machine went down
with the proxy running, `lucidia status` says the harnesses are stuck: `lucidia start proxy` or `lucidia disconnect`.

| Harness | File | When it applies |
| --- | --- | --- |
| Claude Code | `~/.claude/settings.json`, its `env` object (`$CLAUDE_CONFIG_DIR`) | the next session it opens (an editor: reload the window) |
| Hermes | `~/.hermes/.env` (`$HERMES_HOME`) | at once: its gateway service is restarted |
| Mistral Vibe | `~/.vibe/.env` (`$VIBE_HOME`), the file its `/proxy-setup` writes | the next `vibe` it starts |

The variables: `HTTPS_PROXY` (the forward port), `NO_PROXY` (this machine), `NODE_EXTRA_CA_CERTS` (the proxy's
authority, for Node), and `SSL_CERT_FILE`, `REQUESTS_CA_BUNDLE`, `CURL_CA_BUNDLE`, `GIT_SSL_CAINFO` pointing at
`ca-bundle.pem` in the data folder: this machine's authorities plus the proxy's, rewritten at each connect. The bundle
matters because the programs a harness runs (its tools, its hooks: git, curl, Python) inherit its environment: with the
proxy's authority alone, every HTTPS site would fail for them. What was there before is kept in `connections.json`, the
file is saved in `backups/` (both in the data folder, 10 per harness), and a variable changed by hand since is left alone.
A new harness = a `connect.py` in its folder (`clients/<harness>/`), listed in `clients.CONNECTORS`.

All of the harness's HTTPS traffic goes through the proxy, but only inference calls (`POST api.anthropic.com/v1/messages`, `POST api.mistral.ai/v1/chat/completions`...) are stored. Telemetry, OAuth and `count_tokens` pass through untouched.

**Local (llama-server).** Start `llama-server --port 8090`, then point the harness at `http://127.0.0.1:9082` instead of `:8090`. No TLS, no CA needed. The chat completions (`/v1/chat/completions`, `/chat/completions`, streamed or not) are stored (vendor `llamacpp`, format `openai_chat`), and so are the text completions: its own `/completion`, `/completions` and `/infill` (format `llama_completion`) and `/v1/completions` (`openai_completion`), a prompt to continue shown as one block on the session page. The tokens come from the `timings` llama-server adds to its last response object: `prompt_n` (computed on this call) as uncached input, `cache_n` (reused from the KV cache of the slot) as cache read; without them, `usage` (`prompt_tokens` minus `prompt_tokens_details.cached_tokens`). No cache write: llama-server keeps every computed token in the slot. The server's own times (`timings.prompt_ms`, `predicted_ms`) give `prefill_ms` and `generation_ms`, hence the `gen t/s` and `prefill t/s` columns. `context_window` (the `n_ctx` of one slot: what one request can hold) and `model_detail` (quantization and model file) come from the server's `/props`, read directly at most once a minute, never guessed (`/props` naming another model: left empty). Its web UI is a harness of its own, see below.

**The server's other routes** are stored as rows of kind `server` (their own tab in the table, raw request and response in the detail panel): `GET /slots` (each slot: what it holds in its KV cache), `POST /slots/<id>?action=save|restore|erase`, `/embedding`, `/embeddings`, `/v1/embeddings` (inputs, tokens, size of a vector: the vectors themselves are replaced by their size in the stored copy), `/tokenize`, `/detokenize`. `/props`, `/health` and the files of its web page go through and are not stored. **After each call** that came through the reverse listener, LucidIA reads `/slots` itself, in a thread of its own (the answer to the harness never waits): one `server` row per call, `asked by: lucidia`, `after call` = that call, so the KV cache can be followed call by call. A slot at rest shows the tokens it keeps (`n_prompt_tokens`: the prompt and reply of its last task); what it reused, computed and generated is only known while it works (the server zeroes those counts once the slot is released). A server whose `/slots` does not answer (started with `--no-slots`) is left alone for a minute.

## Gateways (LiteLLM)

A **gateway** sits between a harness and the provider that runs the model, and routes the call: an alias to a deployment,
retries, fallbacks, its own cache and price list. It builds no context (not a harness) and runs no model (not a provider).
LiteLLM is the first one LucidIA reads (`parsers/llm/litellm.py`; its card: [docs/integrations/litellm.md](integrations/litellm.md)).

```
harness ─► LucidIA reverse listener :9086 ─► LiteLLM :4000 ─► provider (Anthropic, Mistral, a local llama-server...)
```

**What is seen.** The harness's leg: the request as the harness sent it, the response LiteLLM returned, stored as one call
like any other (same `api_format`, session, tokens, cache counts and API price: an Anthropic-format call is read as the
provider's own, a chat completion as the OpenAI format). `vendor` stays who ran the model: LiteLLM says it in
`x-litellm-model-api-base`, else the model that answered says it, else it shows as `litellm`. What LiteLLM says of the call
goes into `gateway_*` fields of the record: `gateway`, `gateway_model` (the alias the harness asked for), `gateway_call_id`,
`gateway_cost` (its own price: a header, and on a stream only if LiteLLM puts it in `usage`), `gateway_overhead_ms`,
`gateway_retries`, `gateway_fallbacks`, `gateway_cache_hit` (its cache-key header) and `gateway_detail` (deployment, provider
address, version, spend of the key, rate limits, tags). Not seen: LiteLLM's own calls to the providers (its retries and
fallbacks only by its headers). Its own logs (time to first token, key, team, tags) are a possible later source.

**Four ways to reach the model.** Two choices that do not depend on each other: the route (straight to the provider, or
through the gateway) and whether LucidIA watches (through its proxy).

| way | path | what LucidIA writes in the harness's file |
| --- | --- | --- |
| `direct` | harness → provider | nothing: what was there is put back |
| `lucidia` | harness → proxy → provider | `HTTPS_PROXY` and the certificate variables |
| `litellm` | harness → LiteLLM → provider | LiteLLM's address (Claude Code: `ANTHROPIC_BASE_URL`); LucidIA does not see it |
| `litellm+lucidia` | harness → proxy → LiteLLM → provider | the variables of `lucidia`, and the address of LiteLLM's listener in the proxy |

```bash
uv run lucidia route claude_code litellm+lucidia   # or settings › Services › proxy › Harnesses through the proxy: four segments per harness
uv run lucidia connect claude_code --via litellm   # watched, through LiteLLM
uv run lucidia disconnect claude_code              # all the way back to its provider
```

The route belongs to the harness: when the proxy stops, a harness set to `litellm+lucidia` falls back to `litellm`, not to
`direct`, and is watched again when the proxy starts. LucidIA writes an address, never a credential: the key LiteLLM asks for
stays where the harness keeps it (`ANTHROPIC_CUSTOM_HEADERS`, `ANTHROPIC_AUTH_TOKEN`...); the page says when no variable of that
kind is in the file (names only are looked at). A harness that cannot go through a gateway says why (Hermes sends its
subscription token as an API key behind any address but anthropic.com, which the provider refuses).

**Pages.** Calls: a `via` column, and hidden ones (asked for, gateway cost, gateway added, retries, fallbacks, gateway cache,
gateway call id, gateway says). Session: `harness → via LiteLLM → inference → model` in its head, a `via` facet in the picker,
a `via LiteLLM` tag on each round, a `VIA` line in a round (asked for and answered by, provider address, deployment, its price
against LucidIA's, the time it added, retries, fallbacks, cache, its call id, the rest it says as it names it) and its price in
`COST`. Stack: a Gateways tab with one card (state, version, the models of its config file with the calls seen on each, the
harnesses set to use it, its settings and callbacks, a credential only as the name of its variable). The scan finds LiteLLM from
its running process (in a container too: the mounts of the container say where its `config.yaml` is on this machine) and asks it on
127.0.0.1 what it answers without a key. Integrations: the Gateways category, with the version LiteLLM reports in each answer.

**Settings.** `litellm_enabled` (the proxy opens the listener or not), `litellm_port` (9086) and `litellm_target_port` (4000):
settings › Services › proxy, or `lucidia proxy start --litellm-port ... --no-litellm`. A proxy started before the listener
existed does not have it: `lucidia restart proxy` opens it (`lucidia status` says so).

**Not checked against a recorded call yet.** The parser is written from LiteLLM's documented response headers and the providers'
own formats; `tests/fixtures/litellm/README.md` says what a recorded call must confirm, and `capture.py` there records them.
Adding a gateway: one entry with `kind="gateway"` in `LOCAL_SERVERS` (`parsers/local_server.py`), its parser in
`parsers/llm/<id>.py` and its card in `GATEWAY_INTEGRATIONS`, its scan in `capture/stack/gateways.py`, and which harness
variable carries its address in the harness's `connect.py` (`gateways`).

## Dashboard

```bash
uv run lucidia dashboard                  # http://127.0.0.1:9084, in this terminal (Ctrl+C to stop)
uv run lucidia start dashboard            # the same in the background, output in ~/.local/share/lucidia/dashboard.log
uv run lucidia dashboard --db <file>      # display another database
```

Reads the SQLite database, so it can run with or without the proxy. The pages are one React app (`web/`: Vite,
TypeScript, Tailwind, Radix, TanStack Query, Table and Virtual, React Router), built into `src/lucidia/dashboard/dist`
and served by the dashboard; every figure is computed by the server, the pages ask and display. Build it once, and
after each change in `web/`:

```bash
cd web && npm ci && npm run build        # dist/ for the dashboard (npm run dev: a dev server of its own)
```

Every page has the same frame: the pages in the top bar with one health mark (what needs a look: a program down, a
parser behind the version on this machine, the forward listener open to the network), a rail on the left and an
inspector on the right, both resizable and remembered; `Esc` closes the inspector. A link to another page opens a new
tab.

Left of the health mark, a strip says what each provider has consumed (`GET /api/usage`, `analysis/usage.py`): one
chip per provider, led by its logo (its name on hover) and tinted with its own colour. In a chip: the tokens of the
day, then what the provider reports of its plan (the share of its 5 h and 7 d windows used, with their reset, read
from the rate-limit headers of its responses), else the API price of the month. A bar turns amber from 75% and red from
95%. A click opens the detail: windows, then tokens (cache reads apart) and price for the day, the 7 days and the
month. A provider appears as soon as a call of it is stored: one whose parser fills the `ratelimit_*` fields of the
record shows its windows, one with a price list shows its cost, a local server its tokens. Nothing is declared: it is
all computed from the calls stored here, so traffic that does not pass through the proxy is not counted. The price of
a plan's calls is what the same traffic would cost through the API, not what is paid.

- **Explorer** (`/`, `/explorer`): every row stored, as a table the server filters, sorts, pages and counts
  (`GET /api/explorer`). Tabs: All, Calls (inference; `+ other requests` adds those that carried no messages),
  Gateway, Events, Server, each narrowed to one source. Find in the fields, or with `bodies` in the raw content too.
  Each column has a menu to filter it (values to keep or leave out, `contains`, or a number and an operator) and an
  edge to widen it; the columns shown and their widths are kept per tab. Counters for exactly the rows kept (rows,
  sessions, calls, context, cache share, output, API price, latency p50/p95, errors). A row opens in the inspector:
  request and response with their start line, headers and body as a JSON tree, or the log entry of a harness event.
  The view lives in the URL (`?tab=calls&f.model=…`).
- **Sessions** (`/session`): the sessions in a rail (search, sorts, filters by harness, inference, model, layer,
  period, extension), and one session as its messages, their rounds, and what each round sent, received and ran, with
  its cache, cost, and context round by round. Each row of the rail ends with the way its calls went, harness →
  gateway → provider, each by its mark (a gateway with no mark is named).
- **Stats** (`/stats`): everything the proxy and the harness logs saw, counted for a period (everything stored, today,
  the last 7 or 30 days, or two dates: `/stats?since=YYYY-MM-DD&until=YYYY-MM-DD`), from the model calls only
  (telemetry, bootstrap and heartbeats enter no figure). Six figures on top (API price, messages typed, time at work,
  sessions, price per message, cache hit), each with how it moved against the period of the same length just before.
  Then, in the order a reader asks: activity (one chart per day: price by model, messages, time at work or calls; the
  week's heatmap; where the time goes), spending (by provider and gateway, by harness, by model, by kind of call, by
  cache status), sessions (the dearest, latest or longest; the automatic ones, started by a hook or a script, on a
  switch), speed, tools, context and quota, savings (cache written and never read, pauses that emptied it, side calls
  on a dearer model, the same tokens at the other models' prices), records, and the traffic the proxy saw (hosts,
  harness versions, SDK, betas, auth: all time). How a figure is counted is in the tooltip of its ⓘ.
  `Hide names` (`/api/stats?redact=true`) replaces folders, files, commands, MCP servers, skills, hooks and session ids
  with numbered labels and leaves out every link and the proxy traffic: done on the server, so a page exported with it
  on can be shared as it is. `Export HTML` saves the page as one file (styles inline, charts as drawn, no script, no
  link); `Export PDF` opens the print dialog laid out for A4. Limits: a provider's API gives no time to the first
  token, so the output speed is tokens over the whole call; a tool's run time is what the harness reports with the
  next call; the full composition of a context is only known for the first request of a session.
- **Stack** (`/stack`): what is installed on this machine (harnesses, interfaces, layers, extensions, models,
  gateways, providers), in what state, and its last use; the declaring file and the files of an element in the
  inspector.
- **System** (`/system`): LucidIA itself, in seven sections. Running: the network map and every program on the way
  of a call, with start, restart and stop. Routing: each harness against each way to its model, and the proxy's
  listeners as switches. Data: every file of the data folder (the database table by table), what LucidIA reads and
  writes outside it, the retention of raw content, a backup and a purge per store. Rules: request types and layer
  rules. Prices: the API prices, updated from the provider's page. Settings: ports and options of the proxy, the
  collector and the dashboard. Integrations: what LucidIA knows how to read, whether each reader is behind the version
  on this machine, and for each what it gets, how to connect it, its limits.

A value the vendor did not provide is shown as `∅`, never as `0`.

## Relink sessions

Calls stored before a parser update keep their old session keys. `relink` recomputes them from the stored raw content, fills `context_window` from the model table, then links Remote Control sessions (idempotent, safe to run while the proxy records):

```bash
uv run lucidia relink            # ~/.local/share/lucidia/lucidia.sqlite
uv run lucidia relink --db <file>
```

## Stack scan

```bash
uv run lucidia stack scan              # read the AI stack of this machine now, for the /stack page
uv run lucidia stack scan --db <file>
```

Skills shared between harnesses: `~/.agents/skills` (the Agent Skills standard) is read for Claude Code (its own
section, `.agents`, beside `~/.claude/skills`) and for Vibe (last in its search order). A skill folder that is a link
also gives the folder it points to. A skill several harnesses load from the same folder stays an item of each, and
each says which others load it (`Also loaded by`). A project's `.agents/skills` is not read for Claude Code.

## Harness events (the harnesses' own logs)

```bash
uv run lucidia harness list                # the harnesses LucidIA can read: id, name, interfaces, where their logs are
uv run lucidia harness collect            # every harness, sessions the proxy has captured, new lines only
uv run lucidia harness collect --harness claude_code [--logs-dir DIR]  # one harness, its logs from another folder
uv run lucidia harness collect --follow   # keep reading while you work (Ctrl+C to stop)
# `lucidia proxy start` already runs it in the background (--no-collect to skip); `proxy stop` stops both
uv run lucidia harness collect --all-sessions
uv run lucidia harness collect --rebuild  # read every log again (after a parser update); LLM calls are kept
```

Claude Code was the first harness LucidIA read. It keeps its own record of each session in `~/.claude/projects/<project>/<session_id>.jsonl` (subagents in
`<session_id>/subagents/`). The file name is the session id the proxy captures, and each model reply carries its
`requestId`: every event joins its LLM call exactly. The proxy cannot see what the harness did around the call; the
transcript can: prompts, text injected into the context (CLAUDE.md, reminders, hook output, skill listing), tool calls
and results, hook runs (command, duration, exit code), subagents.

Hooks are named after their script (`VoiceCompletion`, `StopGates`…), the harness event that ran them is kept apart
(`trigger`: `Stop`, `PostToolUse:Bash`…); an async hook reply, which names no script, is `async <trigger>`. Hooks and
injected text run for a tool carry its tool id.

**Hermes: its hooks, through LucidIA's plugin.** `lucidia harness plugin install hermes` copies a small plugin into
`~/.hermes/plugins/lucidia/` and enables it (`hermes plugins enable lucidia`); `remove` and `status` undo and check it.
Hermes loads plugins when a process starts: a new `hermes` command has it, a running gateway or desktop app once
restarted. The plugin (`clients/hermes/hermes_plugin/`, standard library only, it runs in Hermes's Python) writes one
line per hook into `~/.hermes/lucidia/sessions/<session id>.jsonl`, at the moment it fires: the start of the session
(model, platform, folder, release), your message (`pre_llm_call`), each request just before it leaves
(`pre_api_request`: its parameters and the sha256 of its last message) with, once per shape, its system prompt and
tool definitions (`request_shape`), the reply (reasoning, text, tool calls, usage, time to first chunk), each tool's
result (run time, status), side requests (title, compression...), the end of the turn, subagents, skills, approvals.
It observes only: every callback returns nothing and swallows its errors, `pre_tool_call` (a policy hook) is not
subscribed. One setting is raised when not set: `HERMES_PLUGIN_PAYLOAD_MAX_CHARS`, the size above which Hermes cuts
what it hands to the hooks, so the tool definitions arrive whole (strings past 8,000 characters are still cut).
The collector reads these files like any log of lines. A request captured by the proxy finds its session in them by
the hash of its last message (`clients/hermes/wire.py`), its record finds its call the same way and the reply names
its record (`analysis/harness.py`, `link_requests`): the session page then shows the system prompt and the tools as
Hermes built them, before the request, and each part of the request points to that line.

**Hermes without the plugin: its state database.** Hermes keeps its sessions in `~/.hermes/state.db` (SQLite): a
session row (where it was started from: cli, oneshot, a messaging platform its gateway serves; model, folder, title)
and its messages (yours, the model's reasoning, text and tool calls in the OpenAI shape, the tools' results). The
collector reads it through a read-only connection, session by session (`Client.read_log`, `clients/hermes/log.py`: the
cursor of a session is the id of its last message read), and stores each row as an entry, redacted, like a line of a
file. A session with a hook file is read from it: the database gives only what came before the file's first message,
and the title. Hermes sends no session id, and with a Claude Code subscription presents itself as Claude Code (a second
User-Agent `claude-code/...`, a system prompt that opens "You are Claude Code", its own name rewritten, its tools
renamed `mcp__<tool>`). A request is recognised by the Python SDK without Claude Code's session header; without a hook
file it is joined to its session when its human turns are the first human messages of one of its sessions (the most
recent session when several start alike; a request matching none is left alone, other programs use that SDK too).
That log names no request either: each reply left is joined to the main call that went just before it
(`"joins": "time"` in its knowledge, `analysis/flow.py`). `lucidia relink` joins the calls captured before the log had
their message.

**Mistral Vibe: its session store.** Vibe 3 keeps each session in `~/.vibe/logs/session/unified/<session id>/`
(`session_logging.save_dir` moves it): a checkpoint (`generations/`, `chunks/`) holding the public history (your
messages, the reasoning, each tool run with its input and output, the replies, each with its id and time), and a
journal (`journal/*.jsonl`) of what happened since: the changes to that history, each model call with its usage, each
tool and hook run. The journal is a sliding window: Vibe keeps its last two segments. The collector reads a session
pass by pass (`Client.read_log`, `clients/vibe/log.py`): the history of the checkpoint with the journal's newer changes
applied, from the cursor on (the number of history entries already given), as long as each entry is settled; a tool
still running waits for the next pass. The parts of one reply (reasoning, tool runs, text) are one entry, so they join
the same call: a tool run belongs to the call that asked for it (journal), else to the reply it follows. What only the
journal says is joined while it still holds it: the usage of each call, the context a `session_start` hook added to
your message, your hooks' runs, whether a message was typed. Its requests to Mistral's API name their session and
their role in a `metadata` object (`session_id`, `call_type`: `main_call` and `secondary_call` are main calls, titles
and the approval classifier side calls, `agent_entrypoint`: the interface); to another provider only the `x-affinity`
header names the session, taken when Vibe's store has it (`clients/vibe/wire.py`). Its User-Agent
`mistral-client-python/Mistral-Vibe/<version>` gives its release. A tool's result is shown as Vibe sends it: its text
blocks when it has any, else its structured content as JSON; a `<vibe_warning>` block Vibe adds (the `AGENTS.md` of
the folder a file was read in) is an injection of its own. Vibe 3.1.3 then sends that block as the whole result: the
file's own content does not reach the model.

**Harnesses with no log on disk.** The llama.cpp web UI (the page llama-server serves) keeps its conversations in the
browser: its log is rebuilt from its traffic by the proxy (`Client.wire_log`, `capture/harness/wire.py`), then read by
its parser like a log file. Its turns name their conversation (`X-Conversation-Id`: the session of its calls), and
resend the whole history: only what follows the last assistant message is new (your message, tool results; the
system prompt once per conversation and per change). The model's reply gives its reasoning, text and tool calls. A
tool llama-server runs for the page (`POST /tools`, with `--agent` or `--tools`) or an MCP server runs through its
CORS proxy (`/cors-proxy`, JSON-RPC `tools/call`) carries no id: it is joined to the model's last call of the same
tool with the same arguments, and gives the result with its duration and outcome (the page's own tools,
`get_datetime` and `get_info` in the browser, report neither). These entries are kept in `raw_entries` (source
`wire:<flow id>`), kept by `--rebuild`, which parses them again.

Each line is redacted (same rules as the proxy), parsed into `HarnessContract` events (`harness_events` view) and kept
in `raw_entries`. Bytes already read are remembered per file (`harness_sources`): running it again only reads new
lines, a line still being written waits for the next run. A data deletion empties all three, so the next run reads the
transcripts again (while Claude Code keeps them).

**Layers.** Each event gets the layer that produced it: the harness itself, or a layer configured on top of it (a set
of hooks and instruction files installed on the harness). Layer rules are hand-written in System › Rules and kept with the request
labels in `~/.local/share/lucidia/labels.sqlite` (table `layer_rules`): harness, event kind, name pattern and path pattern (matched on the
event's `paths`: hook commands, instruction files, `$HOME` written `~`) -> layer. The most specific rule wins; no rule =
unresolved. They are applied when events are read, so a change applies to every event at once (open dashboards included).

**A layer's own logs.** A layer can also keep logs of its own; LucidIA reads them like a harness's log
(`LAYER_SOURCES` in `parsers/harness/__init__.py`) and files each record under the harness session it names, marked
with the layer. LifeOS: `~/.claude/LIFEOS/MEMORY/OBSERVABILITY/` (`parsers/harness/lifeos.py`): how it handled each
prompt, its format and writing checks (a flag is what it tells the model at the next message), its spend audits, the
subagents, its skill nudges (a short session id, completed from the transcript names), config changes and ISA
renders; not its tool logs (the harness's log already has every tool call) nor the logs that name no session. Their
words (labels, origins) join the harness's on the pages. Its layer rules on this machine (settings › Layers): every hook,
hook output, async hook reply, `~/.claude/CLAUDE.md` and its imports, LifeOS files given back, LifeOS skills.
On Hermes: its agent-importers plugin copies Claude Code's skills into `~/.hermes/skills/claude-code-imports` (shown
as copied on the stack page); its settings, `.env` variable names (never their values), command allowlist and
approvals are in its card. The stack page puts each harness's settings, variables and permissions in its card.

## Replay a capture into SQLite

Captures saved with `--save` can be parsed again offline, e.g. after changing a parser. Replays are idempotent (one row per flow id).

```bash
.venv/bin/mitmdump -n -r ~/.local/share/lucidia/flows/<file>.mitm -s src/lucidia/capture/mitm/addon.py
```

## Explore the data

```bash
uvx datasette ~/.local/share/lucidia/lucidia.sqlite
```

| Table / view      | Content                                                                                                                                                                                                                                                             |
| ----------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `events`        | one row per record (`kind` = `llm`, `harness` (internal name of harness events) or `server`), full contract as JSON in `payload`                                                                                                                                                                    |
| `llm_calls`     | view, one column per`LLMContract` field, regenerated from the dataclass on every connection                                                                                                                                                                       |
| `harness_events` | view, one column per `HarnessContract` field: harness events (prompts, injections, tool runs, hooks) |
| `raw_entries`   | source entry behind each harness event (one harness log line), secrets redacted, zlib-compressed |
| `raw_flows`     | start lines, headers and bodies of each call, credentials redacted (headers and bodies), bodies zlib-compressed (written before parsing)                                                                                                                            |
| `meta`          | key/value, kept when the data is deleted:`generation` counts the deletions made from System › Data (seq restarts at 1 after each), `pref.<name>` holds dashboard preferences as JSON (`pref.layout.<name>`: saved column layouts, `pref.layout-active`) |
| `session_links` | Remote Control session (`cse_...`) -> local session, only when certain (`NULL`: ambiguous, left unlinked)                                                                                                                                                       |

The normalized record is [`LLMContract`](../src/lucidia/contract/llm_contract.py): source, HTTP, timing, harness session and request class, model, tokens (in, out, thinking, cache read, cache write), context, tool calls, SaaS rate limits (API-key `*-remaining` or subscription 5h/7d utilization), session keys (`session_source`: header, body or remote_control, `remote_session_id`, `linked_request_ids`), and link keys: provider and client request ids, tool calls requested (`tool_use_ids`) and answered (`tool_result_ids`, new input only), tool durations since the previous call. A `tool_use_ids` entry of one call comes back in the `tool_result_ids` of the next: that chains the calls of a conversation.

## Layout

```
src/lucidia/
├── cli.py, config.py        `lucidia` command, paths and default ports
├── integrations.py          the integration cards gathered (contract/integration_contract.py): System › Integrations, CLI, docs/integrations/
├── core/                    the background programs: services.py (proxy, collector, dashboard: status, start, stop,
│                            restart, checks), process.py (run files, detached start, stop, pid and port checks), connect.py
│                            (the four ways a harness reaches its model: direct, lucidia, litellm, litellm+lucidia)
├── desktop.py               opens a file of the stack page in the text editor of this machine
├── capture/mitm/            manager.py builds the mitmdump command, addon.py runs inside it, raw.py copies flows,
│                            server.py keeps a local server's other routes and reads its state after each call (servers/: what
│                            each server says, one module per server)
├── clients/                 one folder per harness (Claude Code, llama.cpp web UI, Hermes, Mistral Vibe), registered in __init__.py: see "Adding a harness"
├── capture/stack/           the stack scan: base.py (helpers), system.py, local_models.py, gateways.py (LiteLLM: its process, its
│                            config file, what it answers), detected.py (harnesses only detected); each
│                            harness and layer LucidIA reads scans itself (clients/<id>/scan.py, parsers/harness/lifeos.py)
├── capture/harness/         collector.py reads harness logs (offsets, redaction), claude_code.py finds transcripts,
│                            wire.py rebuilds the log of a harness that keeps none from its traffic
├── capture/redact.py        secret redaction shared by both captures
├── parsers/llm/             one parser per API (matches + parse -> LLMContract), registered in __init__.py; a gateway's too (litellm.py)
├── parsers/server/          a local server's other routes (slots, embeddings, tokenize) -> ServerContract
├── parsers/local_server.py  the local servers (LOCAL_SERVERS: ports, names) and which one a reverse flow went to, marked by the addon
├── parsers/harness/         harness logs -> HarnessContract: base.py (interface, facts, started_by), one parser per harness (claude_code.py, llama_webui.py)
├── contract/                LLMContract, RawContract, ContextSnapshot, LabelRule, HarnessContract + RawEntryContract, WireExchange,
│                            ServerContract
├── storage/                 db.py (schema, WAL), repository.py (reads/writes, contracts only), rules.py (the hand-written rules:
│                            one RuleTable per kind, labels.py = request type labels, layers.py = layer rules)
├── analysis/                what the pages show, vendor-agnostic (reads the contracts): sessions.py, flow.py (a session as a tree),
│                            attribution.py (who put each block of a call there), cache.py, recap.py, tokencount.py, versions.py,
│                            profile.py (the stack page), describe.py, hooks.py, harness.py
└── dashboard/               FastAPI app (routes.py: the JSON API), dist/ (the pages, built from web/), logos/
web/                         the pages: React + TypeScript (Vite), built into src/lucidia/dashboard/dist
MODELISATION/
├── WORKFLOW.md              call graph, from `proxy start` to the dashboard
└── OBSERVABILITY_PLAN.md    the 18 planned observability features and their order
```

Adding a harness: everything LucidIA knows about a harness lives in `clients/<client>/` (its card in `integration.py`) and builds one `Client`
(`clients/base.py`): its log files, its parser (`HarnessParser`), its knowledge for the pages (how it names its events,
where each one comes from and why, how it names MCP tools, the envelope it wraps added text in, the event it runs its
hooks on when a session opens: `opening`), what its logs and its
requests show of your stack, what its request headers say (session, role of the call), and what the stack scan reads of it on
this machine (`scan.py`: its files, settings, extensions; a layer gives its own `scan`). A harness that keeps no log
LucidIA can read gives `wire_log` instead of log files: the entries of its log, rebuilt from one exchange the proxy
saw; a harness whose log is a database gives `read_log` (what is new since a cursor) and `log_kind="database"`; a harness
whose log names no request declares `"joins": "time"`. Its `connect.py` says where it reads its environment, for
`lucidia connect` (listed in `CONNECTORS`). Add it to `CLIENTS` in
`clients/__init__.py`: the collector, the engines and the pages need no change. The pages name the harness from the
server and know none: a harness with no knowledge yet shows its raw event names, with no origin. The knowledge of
Claude Code (`clients/claude_code/knowledge.py`) was read in its code, version noted there: check it when it changes.

Adding a vendor: write `parsers/llm/<vendor>.py` with `matches()`, `parse()`, its `NAME` and its `INTEGRATION` card (in `PROVIDER_INTEGRATIONS`) (plus a context reader for the session page, registered in `CONTEXT_READERS`), then add it to `LLM_PARSERS` in `parsers/llm/__init__.py`.

Adding a local server (vLLM, LM Studio...): one entry in `LOCAL_SERVERS` of `parsers/local_server.py` (id, names, the two
ports with their proxy option keys, how a harness is pointed at it). The proxy command, `proxy start` options, the settings
(fields, validation, network map), the connect steps and the models behind each listener follow from it. Then its parsers
(`parsers/llm/<id>.py` for its model calls, `parsers/server/<id>.py` for its other routes, each taking only the flows whose
`local_server(flow)` is its id) and, when LucidIA should read its state after each call, a module in `capture/mitm/servers/`
(registered in `AFTER_CALL`).

## Are the parsers up to date

Each parsed tool says in its code what its parser was last checked against, and when: `checked` in the harness's
knowledge (`clients/claude_code/knowledge.py`: Claude Code version), `CHECKED` in `parsers/llm/anthropic.py`
(`anthropic-version` and the betas known) and in `parsers/llm/llama.py` (llama-server build). What runs now is read from
the data: the `version` of the harness's latest log entries and the User-Agent of its requests, the headers of the latest
Anthropic requests, the `system_fingerprint` of the latest llama-server response (`analysis/versions.py`). Two signals:

- **newer**: a version above the one checked. The format may have changed.
- **unknown**: something the parser does not understand, first seen after the day it was checked: a log entry type it
  classes as `other`, a text or record the harness's knowledge does not describe, a field of a request body, an API
  beta. Those already there that day are known gaps: listed, never alerted on.

Either one turns the health mark of every page amber, with a line for that tool linking to its row in
System › Integrations (`/system?select=integration:claude_code#integrations`): checked against, seen now, the
unknowns, and `acknowledge` (stored in the `meta` table, kept by a clear: no alert until another version or another
unknown name shows up). The same from the terminal: `uv run lucidia parsers` (`--ack <tool>`), and a `WARNING` line in
`~/.local/share/lucidia/collector.log` when the collector meets it. After checking a parser against a new version: update its `checked`
version and date (and, for a log parser, `lucidia harness collect --rebuild`).

## Integrations

What LucidIA knows how to read (harnesses, providers, local servers, layers), each with what it gets, how to connect it
and its limits: **[docs/integrations/](integrations/README.md)**, generated from the cards the integrations
declare in their own modules, and the `integrations` page of the dashboard (the same cards, with what is seen live).

```bash
uv run lucidia integrations              # the list, with what the database has seen of each
uv run lucidia integrations check        # every harness, provider and server parser has a complete card (exit 1 if not)
uv run lucidia integrations docs         # write docs/integrations/ from the cards (--check: is it up to date)
```

## Status

| Part                                      | State                                                                                           |
| ----------------------------------------- | ----------------------------------------------------------------------------------------------- |
| Integrations                              | see [docs/integrations/](integrations/README.md)                                            |
| `context_window`                        | llama-server: its `/props` (`n_ctx` of a slot); else static table per model (`CONTEXT_WINDOWS` of each provider, `parsers/llm`), set by the addon, backfilled by `relink` |
| `model_detail`                          | llama-server: quantization and model file (`/props`); SaaS: not filled yet                     |
| TTFT/TPOT, conversation grouping          | open, see`MODELISATION/OBSERVABILITY_PLAN.md`                                                 |
