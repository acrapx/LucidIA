# Ollama after a call: GET /api/ps (the models in memory: context, VRAM), and GET /api/version once per server.
from ....parsers.server import ollama as ollama_server
from . import AfterCall


class OllamaAfterCall(AfterCall):
    def reads(self, base, versioned):
        return [("/api/ps", "loaded")] + ([] if versioned else [("/api/version", "version")])

    def build(self, route, path, status, body, started, latency_ms, base, raw_ref, call):
        return ollama_server.build(route, "GET", path, status, None, body, started, latency_ms, raw_ref, 0, len(body),
                                   origin="lucidia", after_call=call)
