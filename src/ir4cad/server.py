"""Local, read-only artifact viewer. Does not serve source code or .env files."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse


def make_handler(root):
    root = Path(root).resolve()

    class Handler(BaseHTTPRequestHandler):
        def send(self, content, content_type="application/json", status=200):
            if isinstance(content, str):
                content = content.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(content)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(content)

        def do_GET(self):
            path = unquote(urlparse(self.path).path)
            if path == "/":
                self.send(
                    Path(__file__).with_name("web").joinpath("index.html").read_bytes(),
                    "text/html; charset=utf-8",
                )
            elif path == "/api/index":
                runs = []
                for file in sorted(root.rglob("summary.json"), key=lambda p: p.stat().st_mtime, reverse=True):
                    try:
                        record = json.loads(file.read_text(encoding="utf-8"))
                        runs.append(
                            {
                                "path": file.parent.relative_to(root).as_posix(),
                                "model_id": record["model_id"],
                                "status": record["status"],
                                "partial": record["partial"],
                                "mode": record["mode"],
                            }
                        )
                    except (ValueError, KeyError, OSError):
                        continue
                self.send(json.dumps(runs, ensure_ascii=False))
            elif path.startswith("/artifacts/"):
                relative = Path(path[len("/artifacts/") :])
                target = (root / relative).resolve()
                allowed = {".json", ".stl", ".step", ".stp", ".fcstd", ".csv", ".md", ".log"}
                if (
                    not target.is_relative_to(root)
                    or any(p.startswith(".") for p in relative.parts)
                    or target.suffix.lower() not in allowed
                    or not target.is_file()
                ):
                    self.send("Not found", "text/plain", 404)
                    return
                kind = "application/json" if target.suffix == ".json" else "application/octet-stream"
                self.send(target.read_bytes(), kind)
            else:
                self.send("Not found", "text/plain", 404)

        def log_message(self, format, *args):
            pass

    return Handler


def serve(root="runs", port=8765):
    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(root))
    print(f"IR4CAD viewer: http://127.0.0.1:{port} (read-only, {root})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
