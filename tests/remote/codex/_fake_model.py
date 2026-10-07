from __future__ import annotations

import http.server
import json
import socketserver
import threading
from pathlib import Path


def mcp_call(server: str, tool: str, arguments: dict) -> dict:
    code = (
        f"const r = await tools.mcp__{server}__{tool}({json.dumps(arguments)});\n"
        "text(JSON.stringify(r).slice(0, 4000));\n"
    )
    return {"type": "custom_tool_call", "name": "exec", "input": code}


def shell_call(command: str) -> dict:
    code = (
        f"const r = await tools.exec_command({json.dumps({'cmd': command})});\n"
        "text(JSON.stringify(r).slice(0, 4000));\n"
    )
    return {"type": "custom_tool_call", "name": "exec", "input": code}


class FakeModel:
    def __init__(self, logdir: Path, calls: list[dict]):
        self.logdir = logdir
        logdir.mkdir(parents=True, exist_ok=True)
        self.count = 0
        self.calls = calls
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def do_GET(self):
                body = json.dumps({"data": [], "models": []}).encode()
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("content-length") or 0))
                outer.count += 1
                (outer.logdir / f"req{outer.count}.json").write_bytes(raw)
                try:
                    request = json.loads(raw)
                except ValueError:
                    request = {}
                outputs = [
                    item
                    for item in request.get("input", [])
                    if isinstance(item, dict) and str(item.get("type", "")).endswith("_output")
                ]
                index = len(outputs)
                if index < len(outer.calls):
                    item = dict(outer.calls[index])
                    item.setdefault("id", f"fc_{index}")
                    item.setdefault("call_id", f"call_{index}")
                else:
                    item = {
                        "type": "message",
                        "role": "assistant",
                        "id": "msg_done",
                        "content": [{"type": "output_text", "text": "E2E-DONE"}],
                    }
                usage = {
                    "input_tokens": 100,
                    "input_tokens_details": {"cached_tokens": 20},
                    "output_tokens": 7,
                    "output_tokens_details": {"reasoning_tokens": 0},
                    "total_tokens": 107,
                }
                events = [
                    ("response.created", {"type": "response.created", "response": {"id": f"resp_{outer.count}"}}),
                    ("response.output_item.done", {"type": "response.output_item.done", "item": item}),
                    (
                        "response.completed",
                        {"type": "response.completed", "response": {"id": f"resp_{outer.count}", "usage": usage}},
                    ),
                ]
                body = "".join(f"event: {name}\ndata: {json.dumps(data)}\n\n" for name, data in events).encode()
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
            daemon_threads = True

        self.server = Server(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def flags(self) -> list[str]:
        provider = f'{{name="fake",base_url="http://127.0.0.1:{self.port}/v1",wire_api="responses"}}'
        return ["-c", 'model_provider="fake"', "-c", f"model_providers.fake={provider}"]

    def tool_outputs(self) -> list[str]:
        requests = sorted(self.logdir.glob("req*.json"), key=lambda p: int(p.stem[3:]))
        if not requests:
            return []
        last = json.loads(requests[-1].read_bytes())
        return [
            json.dumps(item.get("output"))
            for item in last.get("input", [])
            if isinstance(item, dict) and str(item.get("type", "")).endswith("_output")
        ]

    def stop(self) -> None:
        self.server.shutdown()
