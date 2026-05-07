import json
import mimetypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from app import DEFAULT_CONFIG, load_config, translate_text, unique_text_path


HOST = "127.0.0.1"
PORT = 8765
STATIC_DIR = Path(__file__).resolve().parent


class FreeTransHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        if path in {"/", "/index.html"}:
            self.send_file(STATIC_DIR / "index.html")
            return
        self.send_error(404)

    def do_POST(self) -> None:
        if self.path != "/translate":
            self.send_error(404)
            return

        try:
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            source_text = str(payload.get("text", "")).strip()
            title = str(payload.get("title", "")).strip() or "translated"
            language = str(payload.get("language", "auto"))
            should_save = bool(payload.get("save", True))
            if not source_text:
                raise ValueError("번역할 내용이 없습니다.")

            config = load_config()
            config.setdefault("output_dir", DEFAULT_CONFIG["output_dir"])
            translated = translate_text(source_text, language, config, lambda current, total: None)

            result = {"translated": translated}
            if should_save:
                output_path = unique_text_path(Path(config["output_dir"]), title)
                output_path.write_text(translated, encoding="utf-8")
                result.update(
                    {
                        "path": str(output_path.resolve()),
                        "filename": output_path.name,
                    }
                )

            self.send_json(result)
        except Exception as exc:
            self.send_json({"error": str(exc)}, status=500)

    def send_file(self, path: Path) -> None:
        content = path.read_bytes()
        content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        self.send_response(200)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def send_json(self, payload: dict, status: int = 200) -> None:
        content = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def log_message(self, format: str, *args) -> None:
        print("%s - %s" % (self.address_string(), format % args))


def main() -> None:
    server = ThreadingHTTPServer((HOST, PORT), FreeTransHandler)
    print(f"FreeTrans running at http://{HOST}:{PORT}")
    server.serve_forever()


if __name__ == "__main__":
    main()
