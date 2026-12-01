#!/usr/bin/env python3
"""
Cross-platform loopback-only local bridge (127.0.0.1:47821) for the
BetterGravity Move Conversation plugin (v2.1.4). Works on macOS, Windows, and
Linux using Python standard library only.
"""

import json
import os
import re
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HOST = "127.0.0.1"
PORT = 47821
MAX_REQUEST_BYTES = 1_048_576
VALID_CONV_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")
SCRIPT_DIR = Path(__file__).resolve().parent
MOVE_SCRIPT = SCRIPT_DIR / "move_conversation.py"


def get_bettergravity_dir() -> Path:
    home = Path.home()
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / "BetterGravity"
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA", str(home / "AppData" / "Roaming"))
        return Path(appdata) / "BetterGravity"
    xdg = os.environ.get("XDG_CONFIG_HOME", str(home / ".config"))
    return Path(xdg) / "BetterGravity"


DATA_DIR = Path(
    os.environ.get(
        "MOVE_CONVERSATION_DATA_DIR",
        str(get_bettergravity_dir() / "plugin-data" / "move-conversation"),
    )
)
STATUS_FILE = DATA_DIR / "move_status.json"


def _is_valid_conv_id(cid: str) -> bool:
    return bool(cid and VALID_CONV_ID_RE.fullmatch(cid))


def _parse_json_stdout(out: str) -> tuple:
    try:
        return json.loads(out), None
    except json.JSONDecodeError as exc:
        return None, f"Invalid JSON from helper: {exc}"


def run_move_script(args: list, timeout: int = 20) -> tuple:
    kwargs = {"capture_output": True, "text": True, "timeout": timeout}
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    try:
        r = subprocess.run([sys.executable, str(MOVE_SCRIPT), *args], **kwargs)
        return r.returncode, r.stdout.strip(), r.stderr.strip()
    except subprocess.TimeoutExpired:
        return 1, "", f"Helper timed out after {timeout}s"


class ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


class BridgeHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        return

    def _send_json(self, code: int, payload: dict):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if path == "/health":
            self._send_json(200, {"ok": True, "service": "move-conversation-bridge", "version": "2.1.4", "platform": sys.platform})
            return

        if path == "/projects":
            rc, out, err = run_move_script(["--list-projects"])
            if rc != 0:
                self._send_json(500, {"ok": False, "error": err or out})
                return
            projects_data, jerr = _parse_json_stdout(out)
            if jerr:
                self._send_json(500, {"ok": False, "error": jerr})
                return
            self._send_json(200, {"ok": True, "projects": projects_data})
            return

        if path == "/conv-info":
            raw_ids = []
            if "ids" in qs:
                for chunk in qs["ids"]:
                    raw_ids.extend([x.strip() for x in chunk.split(",") if x.strip()])
            if "id" in qs:
                for chunk in qs["id"]:
                    if chunk.strip():
                        raw_ids.append(chunk.strip())
            unique_ids = list(dict.fromkeys(raw_ids))
            if not unique_ids:
                self._send_json(400, {"ok": False, "error": "id or ids parameter required"})
                return
            if not all(_is_valid_conv_id(cid) for cid in unique_ids):
                self._send_json(400, {"ok": False, "error": "invalid conversation id"})
                return
            cli_args = []
            for cid in unique_ids:
                cli_args.extend(["--conv-info", cid])
            rc, out, err = run_move_script(cli_args)
            if rc != 0:
                self._send_json(500, {"ok": False, "error": err or out})
                return
            parsed_out, jerr = _parse_json_stdout(out)
            if jerr:
                self._send_json(500, {"ok": False, "error": jerr})
                return
            if len(unique_ids) == 1:
                parsed_out["ok"] = True
                parsed_out["conversations"] = [parsed_out.copy()]
                self._send_json(200, parsed_out)
            else:
                parsed_out["ok"] = True
                self._send_json(200, parsed_out)
            return

        if path == "/move-history":
            cid = (qs.get("id") or [""])[0].strip()
            if not cid:
                self._send_json(400, {"ok": False, "error": "id is required"})
                return
            if not _is_valid_conv_id(cid):
                self._send_json(400, {"ok": False, "error": "invalid conversation id"})
                return
            rc, out, err = run_move_script(["--move-history", cid])
            if rc != 0:
                self._send_json(500, {"ok": False, "error": err or out})
                return
            data, jerr = _parse_json_stdout(out)
            if jerr:
                self._send_json(500, {"ok": False, "error": jerr})
                return
            data["ok"] = True
            self._send_json(200, data)
            return

        if path == "/check-active":
            rc, out, err = run_move_script(["--check-active"])
            if rc != 0:
                self._send_json(500, {"ok": False, "error": err or out})
                return
            data, jerr = _parse_json_stdout(out)
            if jerr:
                self._send_json(500, {"ok": False, "error": jerr})
                return
            data["ok"] = True
            self._send_json(200, data)
            return

        if path == "/move-status":
            if not STATUS_FILE.exists():
                self._send_json(200, {"ok": True, "state": "idle"})
                return
            try:
                data = json.loads(STATUS_FILE.read_text(encoding="utf-8"))
                data["ok"] = True
                self._send_json(200, data)
            except Exception as e:
                self._send_json(500, {"ok": False, "error": str(e)})
            return

        self._send_json(404, {"ok": False, "error": "not found"})

    def do_POST(self):
        if urlparse(self.path).path != "/move":
            self._send_json(404, {"ok": False, "error": "not found"})
            return
        try:
            ln = int(self.headers.get("Content-Length", "0"))
            if ln <= 0 or ln > MAX_REQUEST_BYTES:
                self._send_json(400, {"ok": False, "error": "Invalid Content-Length"})
                return
            req = json.loads(self.rfile.read(ln).decode("utf-8"))
        except Exception as e:
            self._send_json(400, {"ok": False, "error": f"Invalid JSON: {e}"})
            return

        conv_ids = []
        if isinstance(req.get("convIds"), list):
            conv_ids.extend([str(x).strip() for x in req["convIds"] if str(x).strip()])
        if req.get("convId"):
            conv_ids.append(str(req["convId"]).strip())
        conv_ids = list(dict.fromkeys(conv_ids))

        target = (req.get("target") or "").strip()
        wait_for_idle = bool(req.get("waitForIdle", False))
        desktop_notifications = req.get("desktopNotifications", True)
        max_backups = req.get("maxBackups")
        if max_backups is not None:
            try:
                max_backups = max(1, min(100, int(max_backups)))
            except (TypeError, ValueError):
                self._send_json(400, {"ok": False, "error": "maxBackups must be an integer"})
                return
        if not conv_ids or not target:
            self._send_json(400, {"ok": False, "error": "convId(s) and target are required"})
            return
        if not all(_is_valid_conv_id(cid) for cid in conv_ids):
            self._send_json(400, {"ok": False, "error": "invalid conversation id"})
            return

        if not wait_for_idle:
            rc_chk, out_chk, _ = run_move_script(["--check-active"])
            if rc_chk == 0:
                chk = json.loads(out_chk)
                if not chk.get("idle", True):
                    self._send_json(409, {
                        "ok": False,
                        "blocked": True,
                        "active_conversations": chk.get("active_conversations", []),
                        "error": "Active conversations are currently running.",
                    })
                    return

        info_args = []
        for cid in conv_ids:
            info_args.extend(["--conv-info", cid])
        rc_info, out_info, _ = run_move_script(info_args)
        if rc_info == 0:
            parsed_info = json.loads(out_info)
            items = parsed_info.get("conversations", [parsed_info]) if isinstance(parsed_info, dict) else []
            conv_ids = [item["id"] for item in items if (item.get("project_id") or "outside-of-project") != target]
        if not conv_ids:
            self._send_json(400, {"ok": False, "error": "All selected conversations are already in that project."})
            return

        dry_args = ["--target", target, "--mode", "dry-run"]
        for cid in conv_ids:
            dry_args.extend(["--conv-id", cid])
        rc, out, err = run_move_script(dry_args)
        if rc != 0:
            self._send_json(400, {"ok": False, "error": f"Dry-run failed: {err or out}"})
            return

        cmd_args = ["--target", target, "--mode", "live", "--detach"]
        if wait_for_idle:
            cmd_args.append("--wait-for-idle")
        if max_backups is not None:
            cmd_args.extend(["--max-backups", str(max_backups)])
        if desktop_notifications is False:
            cmd_args.append("--no-notify")
        for cid in conv_ids:
            cmd_args.extend(["--conv-id", cid])
        rc2, out2, err2 = run_move_script(cmd_args)
        if rc2 != 0:
            self._send_json(500, {"ok": False, "error": err2 or out2})
            return

        result_data, jerr = _parse_json_stdout(out2)
        if jerr:
            self._send_json(500, {"ok": False, "error": jerr})
            return
        self._send_json(200, {"ok": True, "result": result_data})


def main():
    server = ReusableThreadingHTTPServer((HOST, PORT), BridgeHandler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
