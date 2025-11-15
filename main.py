import json
import os
import socket
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs
from pathlib import Path
from multiprocessing import Process

# ---------- Paths & Consts ----------
ROOT = Path(__file__).parent.resolve()
TEMPLATES = ROOT / "templates"
STATIC = ROOT / "static"
DATA_DIR = ROOT / "data"
DATA_FILE = DATA_DIR / "data.json"

HTTP_HOST = os.getenv("HTTP_HOST", "127.0.0.1")
HTTP_PORT = int(os.getenv("HTTP_PORT", "3000"))
SOCK_HOST = os.getenv("SOCK_HOST", "127.0.0.1")
SOCK_PORT = int(os.getenv("SOCK_PORT", "5000"))

# Mongo settings (можеш змінити через змінні середовища)
MONGO_URI = os.getenv("MONGO_URI", "mongodb://127.0.0.1:27017/")
MONGO_DB = os.getenv("MONGO_DB", "goit_cs_hw_06")
MONGO_COLLECTION = os.getenv("MONGO_COLLECTION", "messages")

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".svg": "image/svg+xml; charset=utf-8",
    ".ico": "image/x-icon",
    ".json": "application/json; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
}

# ---------- Helpers (local JSON fallback) ----------
def ensure_data_file():
    DATA_DIR.mkdir(exist_ok=True)
    if not DATA_FILE.exists():
        DATA_FILE.write_text("[]", encoding="utf-8")

def load_messages():
    """Safe load: always returns a list, even if file had {} or was broken."""
    ensure_data_file()
    try:
        raw = DATA_FILE.read_text(encoding="utf-8").strip() or "[]"
        data = json.loads(raw)
        if isinstance(data, list):
            return data
        if isinstance(data, dict):
            return [data]  # normalize single object to list
        return []
    except Exception:
        DATA_FILE.write_text("[]", encoding="utf-8")
        return []

def save_message_locally(doc: dict):
    """Temporary local persistence (fallback if Mongo is unavailable)."""
    msgs = load_messages()
    if not isinstance(msgs, list):
        msgs = []
    msgs.append(doc)
    DATA_FILE.write_text(json.dumps(msgs, ensure_ascii=False, indent=2), encoding="utf-8")

def read_file(path: Path) -> bytes:
    return path.read_bytes()

def guess_content_type(path: Path) -> str:
    return CONTENT_TYPES.get(path.suffix.lower(), "application/octet-stream")

# ---------- HTTP Handler ----------
class AppHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        print(f"[{self.address_string()}] {self.command} {self.path} -> " + (format % args))

    def _send_bytes(self, body: bytes, status=200, content_type="text/plain; charset=utf-8"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_html_file(self, template_name: str, status=200):
        path = TEMPLATES / template_name
        if not path.exists():
            return self._send_404()
        self._send_bytes(read_file(path), status=status, content_type="text/html; charset=utf-8")

    def _send_404(self):
        path_404 = TEMPLATES / "error.html"
        if path_404.exists():
            self._send_html_file("error.html", status=404)
        else:
            self._send_bytes(b"404 Not Found", status=404)

    def do_GET(self):
        parsed = urlparse(self.path)
        route = parsed.path

        # Static
        if route.startswith("/static/"):
            rel = route.lstrip("/")
            file_path = ROOT / rel.replace("/", os.sep)
            if file_path.exists() and file_path.is_file():
                return self._send_bytes(read_file(file_path), content_type=guess_content_type(file_path))
            return self._send_404()

        # Minimal favicon to avoid 404 noise
        if route == "/favicon.ico":
            return self._send_bytes(b"", status=204, content_type="image/x-icon")

        # Pages
        if route in ("/", "/index"):
            return self._send_html_file("index.html")
        if route == "/message":
            return self._send_html_file("message.html")

        return self._send_404()

    def do_POST(self):
        parsed = urlparse(self.path)
        route = parsed.path

        if route == "/submit":
            length = int(self.headers.get("Content-Length", "0") or "0")
            raw = self.rfile.read(length).decode("utf-8", errors="ignore")
            data = parse_qs(raw)

            username = (data.get("username", [""])[0]).strip()
            message = (data.get("message", [""])[0]).strip()

            if not username or not message:
                self.send_response(302)
                self.send_header("Location", "/message")
                self.end_headers()
                return

            # Send to UDP socket-server
            payload = {"username": username, "message": message}
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
                    udp.sendto(json.dumps(payload).encode("utf-8"), (SOCK_HOST, SOCK_PORT))
            except Exception as e:
                print(f"[ERROR] UDP send failed: {e}")

            # Redirect back to home
            self.send_response(302)
            self.send_header("Location", "/")
            self.end_headers()
            return

        return self._send_404()

# ---------- Mongo integration ----------
def try_get_mongo_collection():
    """
    Повертає (collection, None) якщо Mongo доступна, інакше (None, reason).
    Не піднімаємо виняток — просто повідомляємо причину у лог.
    """
    try:
        from pymongo import MongoClient
        client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=2000)
        # швидкий ping перевіряє доступність
        client.admin.command("ping")
        db = client[MONGO_DB]
        col = db[MONGO_COLLECTION]
        return col, None
    except Exception as e:
        return None, str(e)

# ---------- UDP Socket Server ----------
def udp_socket_server():
    """
    Приймає UDP-повідомлення, конвертує у dict і зберігає:
    - пріоритет: MongoDB (messages collection)
    - fallback: data/data.json
    """
    ensure_data_file()
    col, reason = try_get_mongo_collection()
    if col is None:
        print(f"[Mongo] Unavailable, fallback to data.json. Reason: {reason}")

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as srv:
        srv.bind((SOCK_HOST, SOCK_PORT))
        print(f"UDP socket server listening at {SOCK_HOST}:{SOCK_PORT}")
        while True:
            data, addr = srv.recvfrom(65535)
            try:
                obj = json.loads(data.decode("utf-8"))
                doc = {
                    # date у форматі, сумісному з вимогами
                    "date": datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f"),
                    "username": str(obj.get("username", "")).strip(),
                    "message": str(obj.get("message", "")).strip(),
                }

                if col is not None:
                    try:
                        col.insert_one(doc)
                        print(f"[UDP] Saved to Mongo from {addr}: {doc}")
                    except Exception as me:
                        print(f"[Mongo ERROR] {me}; fallback to file")
                        save_message_locally(doc)
                        print(f"[UDP] Saved to file from {addr}: {doc}")
                else:
                    save_message_locally(doc)
                    print(f"[UDP] Saved to file from {addr}: {doc}")

            except Exception as e:
                print(f"[UDP ERROR] {e}; raw={data!r} from {addr}")

# ---------- Run ----------
def run_http():
    server = ThreadingHTTPServer((HTTP_HOST, HTTP_PORT), AppHandler)
    print(f"HTTP server running at http://{HTTP_HOST}:{HTTP_PORT}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nHTTP shutting down...")
    finally:
        server.server_close()

def run():
    # Run UDP socket server in separate process
    p = Process(target=udp_socket_server, daemon=True)
    p.start()
    run_http()
    p.join(0)

if __name__ == "__main__":
    run()
