"""Local stand-ins for tests: a scripted OpenAI-compatible model and a Sentry envelope sink."""
import gzip
import json
import threading
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def _serve(handler_cls):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


class ScriptedModel:
    """Answers each /chat/completions request with the next scripted assistant turn."""

    def __init__(self, script):
        self.script = list(script)
        self.requests = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append(body)
                step = outer.script.pop(0)
                msg = {"role": "assistant", "content": step.get("content")}
                if step.get("calls"):
                    msg["tool_calls"] = [
                        {"id": f"call_{len(outer.requests)}_{i}", "type": "function",
                         "function": {"name": n, "arguments": json.dumps(a)}}
                        for i, (n, a) in enumerate(step["calls"])
                    ]
                reply = {
                    "id": f"chatcmpl-{len(outer.requests)}", "object": "chat.completion", "created": 0,
                    "model": body["model"],
                    "choices": [{"index": 0, "message": msg,
                                 "finish_reason": "tool_calls" if step.get("calls") else "stop"}],
                    "usage": {"prompt_tokens": 1000 * len(outer.requests), "completion_tokens": 50,
                              "total_tokens": 1000 * len(outer.requests) + 50},
                }
                data = json.dumps(reply).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = _serve(H)
        self.base_url = f"http://127.0.0.1:{self.server.server_port}/v1"


class SentrySink:
    """Accepts Sentry envelopes and keeps every span it can find in them."""

    def __init__(self):
        self.envelopes = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                enc = self.headers.get("Content-Encoding", "")
                if enc == "gzip":
                    raw = gzip.decompress(raw)
                elif enc == "deflate":
                    raw = zlib.decompress(raw)
                elif enc == "br":
                    import brotli  # only if the SDK picked brotli
                    raw = brotli.decompress(raw)
                outer.envelopes.append(raw)
                self.send_response(200)
                self.end_headers()

        self.server = _serve(H)
        self.dsn = f"http://public@127.0.0.1:{self.server.server_port}/1"

    def items(self):
        for env in self.envelopes:
            lines = env.split(b"\n")
            i = 1
            while i < len(lines):
                if not lines[i].strip():
                    i += 1
                    continue
                header = json.loads(lines[i])
                payload = lines[i + 1] if i + 1 < len(lines) else b""
                i += 2
                try:
                    yield header, json.loads(payload)
                except ValueError:
                    continue

    def spans(self):
        """Every span as a flat dict: name, op, status, attributes."""
        out = []

        def attrs(d):
            a = {}
            for k, v in (d or {}).items():
                a[k] = v.get("value") if isinstance(v, dict) and "value" in v else v
            return a

        def walk(o):
            if isinstance(o, dict):
                if "span_id" in o and ("name" in o or "description" in o):
                    a = attrs(o.get("attributes") or o.get("data"))
                    out.append({"name": o.get("name") or o.get("description"),
                                "op": a.get("sentry.op") or o.get("op"),
                                "status": o.get("status"), "attributes": a,
                                "span_id": o.get("span_id"), "parent": o.get("parent_span_id")})
                for v in o.values():
                    walk(v)
            elif isinstance(o, list):
                for v in o:
                    walk(v)

        for _, payload in self.items():
            walk(payload)
        return out
