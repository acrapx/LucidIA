# Changelog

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
