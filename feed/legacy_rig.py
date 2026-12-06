import argparse
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import sqlite3
from threading import Lock


class RigError(Exception):
    def __init__(self, code, message):
        self.code = code
        self.message = message


class LegacyRig:
    """A clamp, an unnumbered press, a scanner and a test delivery line."""

    def __init__(self, path):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.lock = Lock()
        with self.db:
            self.db.execute("CREATE TABLE IF NOT EXISTS rig (id INTEGER PRIMARY KEY, data TEXT NOT NULL)")
            initial = {"mount": None, "stroke": None, "marks": {}, "clamp_no": 0,
                       "reads": [], "hold": None, "held": [], "port": None}
            self.db.execute("INSERT OR IGNORE INTO rig VALUES (1, ?)", (json.dumps(initial),))

    def close(self):
        self.db.close()

    @staticmethod
    def _forward(port, message):
        if port is None:
            return 503, {"error": "line_unlinked"}
        link = HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            link.request("POST", message["path"], json.dumps(message["body"]),
                         {"Content-Type": "application/json"})
            response = link.getresponse()
            return response.status, json.loads(response.read())
        except (OSError, ValueError, HTTPException):
            return 503, {"error": "no_delivery_reply"}
        finally:
            link.close()

    def dispatch(self, method, path, data=None):
        try:
            with self.lock, self.db:
                self.db.execute("BEGIN IMMEDIATE")
                state = json.loads(self.db.execute("SELECT data FROM rig WHERE id=1").fetchone()[0])
                if (method, path) == ("GET", "/state"):
                    return 200, {"mount": state["mount"], "busy": state["stroke"] is not None}
                if method != "POST":
                    raise RigError(404, "unknown_route")
                result, forward = self._post(state, path, data)
                self.db.execute("UPDATE rig SET data=? WHERE id=1", (json.dumps(state),))
                port = state["port"]
            return self._forward(port, forward) if forward is not None else result
        except RigError as error:
            return error.code, {"error": error.message}

    @staticmethod
    def _post(state, path, data):
        required = {
            "/mount": {"sheet_id"}, "/unmount": set(), "/engage": {"cell", "page_id"},
            "/scan": {"cell"}, "/wire": {"path", "body"}, "/fixture/link": {"port"},
            "/fixture/hold": {"drop_reply"}, "/fixture/deliver": set(),
            "/fixture/finish": set(), "/fixture/paper": {"sheet_id"}, "/fixture/reading": {"read_id"},
        }.get(path)
        if required is None:
            raise RigError(404, "unknown_route")
        if not isinstance(data, dict) or data.keys() != required:
            raise RigError(400, "invalid_fields")
        for field in required & {"sheet_id", "page_id", "read_id"}:
            if not isinstance(data[field], str) or not data[field].strip():
                raise RigError(400, "invalid_label")
        if "cell" in required and data["cell"] not in ("L", "R"):
            raise RigError(400, "invalid_cell")
        mount, stroke = state["mount"], state["stroke"]
        if path == "/mount":
            if mount is not None:
                raise RigError(409, "occupied")
            state["clamp_no"] += 1
            mount = {"sheet_id": data["sheet_id"], "clamp_id": str(state["clamp_no"])}
            state["mount"] = mount
            return (200, mount), None
        if path == "/unmount":
            if stroke is not None:
                raise RigError(409, "busy")
            state["mount"] = None
            return (200, {"status": "empty"}), None
        if path in ("/engage", "/scan"):
            if mount is None:
                raise RigError(409, "empty_clamp")
            if path == "/engage":
                if stroke is not None:
                    raise RigError(409, "busy")
                state["stroke"] = {**mount, **data}
                return (200, {"status": "engaged"}), None
            rows = state["marks"].get(mount["sheet_id"], [])
            page = next((row["page_id"] for row in reversed(rows) if row["cell"] == data["cell"]), None)
            reading = {**mount, **data, "page_id": page, "read_id": str(len(state["reads"]) + 1)}
            state["reads"].append(reading)
            return (200, reading), None
        if path == "/fixture/finish":
            if stroke is None:
                raise RigError(409, "idle")
            state["marks"].setdefault(stroke["sheet_id"], []).append(stroke)
            state["stroke"] = None
            return (200, {"status": "finished"}), None
        if path == "/fixture/paper":
            return (200, {"marks": state["marks"].get(data["sheet_id"], [])}), None
        if path == "/fixture/reading":
            reading = next((item for item in state["reads"] if item["read_id"] == data["read_id"]), None)
            if reading is None:
                raise RigError(404, "unknown_reading")
            return (200, reading), None
        if path == "/fixture/link":
            port = data["port"]
            if type(port) is not int or not 1 <= port <= 65535:
                raise RigError(400, "invalid_port")
            state["port"] = port
            return (200, {"status": "linked"}), None
        if path == "/fixture/hold":
            if type(data["drop_reply"]) is not bool:
                raise RigError(400, "invalid_fault")
            state["hold"] = data["drop_reply"]
            return (200, {"status": "armed"}), None
        if path == "/fixture/deliver":
            if not state["held"]:
                raise RigError(409, "no_held_message")
            return None, state["held"].pop(0)
        route = data["path"]
        if (not isinstance(route, str) or not route.startswith("/device/legacy/")
                or not isinstance(data["body"], dict) or any(ord(ch) <= 32 for ch in route)):
            raise RigError(400, "invalid_delivery")
        if state["hold"] is None:
            return None, data
        drop = state["hold"]
        state["hold"] = None
        state["held"].append(data)
        return (None if drop else (202, {"status": "held"})), None


def serve(rig, port=0):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def handle_request(self):
            try:
                body = None
                if self.command == "POST":
                    length = int(self.headers.get("Content-Length", "0"))
                    if not 0 < length <= 65536:
                        raise ValueError
                    body = json.loads(self.rfile.read(length))
            except (ValueError, RecursionError):
                result = 400, {"error": "invalid_json"}
            else:
                result = rig.dispatch(self.command, self.path, body)
            if result is None:
                self.close_connection = True
                return
            code, payload = result
            encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            try:
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)
            except (BrokenPipeError, ConnectionResetError):
                pass

        do_GET = do_POST = handle_request

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def main():
    parser = argparse.ArgumentParser(description="Legacy press test fixture")
    parser.add_argument("--db", required=True)
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args()
    rig = LegacyRig(args.db)
    try:
        with serve(rig, args.port) as server:
            print(f"http://127.0.0.1:{server.server_port}", flush=True)
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        rig.close()


if __name__ == "__main__":
    main()
