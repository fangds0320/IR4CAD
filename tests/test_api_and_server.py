import json
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import pytest
from ir4cad.pipeline import pipeline
from ir4cad.server import make_handler

ROOT = Path(__file__).resolve().parents[1]


def test_multi_agent_calls_over_http(monkeypatch, tmp_path):
    requests = []

    class Provider(BaseHTTPRequestHandler):
        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append(data)
            payload = json.loads(data["messages"][1]["content"])
            content = {"steps": [{"id": entry["id"]} for entry in payload.get("deterministic_steps", [])],
                       "topology": []}
            response = {
                "choices": [{"message": {"content": json.dumps(content)}}],
                "usage": {"total_tokens": 42},
            }
            content = json.dumps(response).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("IR4CAD_LLM_BASE_URL", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("IR4CAD_LLM_MODEL", "test-model")
    monkeypatch.setenv("IR4CAD_LLM_API_KEY", "secret-never-log-this")
    try:
        result = pipeline(ROOT / "examples/block.ir.json", tmp_path / "run", mode="multi-agent")
        assert result["status"] == "ok"
        assert len(requests) == 2
        log = (tmp_path / "run/llm_calls.json").read_text()
        assert "secret-never-log-this" not in log
        assert "total_tokens" in log
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_dashboard_blocks_path_traversal(tmp_path):
    runs = tmp_path / "runs"
    runs.mkdir()
    (tmp_path / "secret.json").write_text("{}")
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(runs))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        with urllib.request.urlopen(base + "/") as response:
            assert "IR4CAD" in response.read().decode()
        with urllib.request.urlopen(base + "/api/index") as response:
            assert json.load(response) == []
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(base + "/artifacts/%2e%2e/secret.json")
        assert error.value.code == 404
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)