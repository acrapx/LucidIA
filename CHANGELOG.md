# Changelog

## Unreleased

- **Stack.** Claude Code's skills in `~/.agents/skills`, the folder shared between harnesses, are now listed. A linked
  skill folder also shows where it points. A skill loaded by several harnesses says which (`Also loaded by`).
- **Stack.** A lone group (one harness, one type) folds like the others.
- **Only what is on this machine.** System › Running and its map, and System › Routing, leave out a harness whose
  folder is not there and a program (llama.cpp, Ollama, LiteLLM) with nothing of it here: no answer, no port, no
  process, not on the PATH (`installed` in `/api/runtime`). A line under the rows names what is left out; a program
  installed later appears at the next refresh. The consumption detail of the top bar lists only the providers used
  this month.

## 0.1.0 · 2026-12-03

First public preview, to try LucidIA and say what breaks.

- **Capture.** A local mitmproxy proxy: a forward listener for the provider APIs, reverse listeners in front of
  llama.cpp, Ollama and LiteLLM. One vendor-agnostic record per call, stored in SQLite.
- **Providers.** Anthropic, llama.cpp, Ollama (partial), Mistral (partial), LiteLLM as a gateway (partial).
- **Harnesses.** Claude Code, the llama.cpp web UI, Hermes (partial), Mistral Vibe (partial). LifeOS as a layer on
  top of Claude Code (partial).
- **Dashboard.** Sessions, Explorer, Stats, Stack and System pages, served locally on port 9084.
- **CLI.** `lucidia start`, `stop`, `status`, `connect`, `disconnect`, `route`, `parsers` and `--version`.
- **Security.** Loopback-only listeners, credentials removed before anything is written (best effort), raw bodies kept
  30 days by default.
