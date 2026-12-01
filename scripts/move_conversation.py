#!/usr/bin/env python3
"""
Move Conversation — Cross-Platform Antigravity Plugin Engine (v2.1.4)

Supports macOS, Windows, and Linux using Python standard library only.
Relocates one or more Antigravity conversations in-place across projects (even
from multiple different source projects into one destination in a single batch)
or to/from No Project ('outside-of-project')—with zero duplicates, lossless
protobuf editing, lightweight timestamped backups with automatic housekeeping
(keeping the newest 10), persistent move history for in-chat timeline markers,
active-turn & background-task detection, and race-free live sync.
"""

import argparse
import ctypes
import json
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

IS_WINDOWS = sys.platform == "win32"
IS_MACOS = sys.platform == "darwin"

HOME = Path.home()
AGY_DIR = HOME / ".gemini" / "antigravity"
PROJECTS_DIR = HOME / ".gemini" / "config" / "projects"


def get_bettergravity_dir() -> Path:
    if IS_MACOS:
        return HOME / "Library" / "Application Support" / "BetterGravity"
    if IS_WINDOWS:
        appdata = os.environ.get("APPDATA", str(HOME / "AppData" / "Roaming"))
        return Path(appdata) / "BetterGravity"
    xdg = os.environ.get("XDG_CONFIG_HOME", str(HOME / ".config"))
    return Path(xdg) / "BetterGravity"


DATA_DIR = Path(
    os.environ.get(
        "MOVE_CONVERSATION_DATA_DIR",
        str(get_bettergravity_dir() / "plugin-data" / "move-conversation"),
    )
)
BACKUP_ROOT = DATA_DIR / "backups"
LOG_FILE = DATA_DIR / "last_move.log"
STATUS_FILE = DATA_DIR / "move_status.json"
HISTORY_FILE = DATA_DIR / "move_history.json"

MAX_BACKUPS_TO_KEEP = 10
OUTSIDE = "outside-of-project"
VALID_CONV_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def validate_conv_id(cid: str) -> str:
    """Validate that a conversation ID is a safe single-segment identifier."""
    cleaned = (cid or "").strip()
    if not cleaned or not VALID_CONV_ID_RE.fullmatch(cleaned):
        raise ValueError(f"Invalid conversation ID: {cid!r}")
    return cleaned


# ---------------------------------------------------------------------------
# Cross-platform process & spawn helpers
# ---------------------------------------------------------------------------

def popen_detached(cmd: list[str]) -> subprocess.Popen:
    kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if IS_WINDOWS:
        flags = getattr(subprocess, "DETACHED_PROCESS", 0x00000008) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200) | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        kwargs["creationflags"] = flags
    else:
        kwargs["start_new_session"] = True
    return subprocess.Popen(cmd, **kwargs)


def pid_is_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if IS_WINDOWS:
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return False
        try:
            exit_code = ctypes.c_ulong()
            ok = ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
            return bool(ok and exit_code.value == STILL_ACTIVE)
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def get_ls_pids() -> list[int]:
    if IS_WINDOWS:
        ps_cmd = (
            "Get-CimInstance Win32_Process | "
            "Where-Object { ($_.Name -like 'language_server*' -or $_.CommandLine -like '*language_server*') "
            "-and $_.CommandLine -like '*--standalone*' } | "
            "Select-Object -ExpandProperty ProcessId"
        )
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if r.returncode != 0:
            return []
        return [int(x.strip()) for x in r.stdout.splitlines() if x.strip().isdigit()]

    if shutil.which("pgrep"):
        r = subprocess.run(["pgrep", "-f", "language_server.*--standalone"], capture_output=True, text=True, timeout=5)
        if r.returncode == 0:
            return [int(x) for x in r.stdout.strip().splitlines() if x.strip().isdigit()]

    # Fallback for Linux environments without pgrep
    ps = subprocess.run(["ps", "-eo", "pid,args"], capture_output=True, text=True, timeout=5)
    if ps.returncode != 0:
        return []
    pids = []
    for line in ps.stdout.splitlines():
        if "language_server" in line and "--standalone" in line:
            parts = line.strip().split(None, 1)
            if parts and parts[0].isdigit():
                pids.append(int(parts[0]))
    return pids


def terminate_pids(pids: list[int]) -> None:
    for pid in pids:
        if IS_WINDOWS:
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/F"],
                capture_output=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        else:
            try:
                os.kill(pid, signal.SIGTERM)
            except ProcessLookupError:
                pass


def antigravity_app_running() -> bool:
    if IS_WINDOWS:
        r = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq Antigravity.exe"],
            capture_output=True,
            text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return "Antigravity.exe" in r.stdout
    if IS_MACOS:
        if not shutil.which("pgrep"):
            return False
        r = subprocess.run(["pgrep", "-f", "/Applications/Antigravity.app"], capture_output=True, timeout=5)
        return r.returncode == 0
    if not shutil.which("pgrep"):
        return False
    r = subprocess.run(["pgrep", "-f", "antigravity"], capture_output=True, timeout=5)
    return r.returncode == 0


def notify(title: str, body: str):
    if IS_MACOS:
        safe_body = body.replace('"', "'")
        safe_title = title.replace('"', "'")
        subprocess.run(
            ["osascript", "-e", f'display notification "{safe_body}" with title "{safe_title}"'],
            check=False,
        )
    elif not IS_WINDOWS and shutil.which("notify-send"):
        subprocess.run(["notify-send", title, body], check=False)


# ---------------------------------------------------------------------------
# Minimal lossless Protobuf wire codec (Python stdlib only)
# ---------------------------------------------------------------------------

def encode_varint(val: int) -> bytes:
    out = bytearray()
    while True:
        b = val & 0x7F
        val >>= 7
        if val:
            out.append(b | 0x80)
        else:
            out.append(b)
            break
    return bytes(out)


def parse_proto(data: bytes) -> list[tuple[int, int, Any]]:
    """Decode wire-format protobuf bytes into (field_num, wire_type, value) tuples."""
    i = 0
    fields = []
    n = len(data)
    while i < n:
        key, shift = 0, 0
        while True:
            b = data[i]; i += 1
            key |= (b & 0x7F) << shift
            if not (b & 0x80):
                break
            shift += 7
        fnum, wire = key >> 3, key & 7
        if wire == 0:
            val, shift = 0, 0
            while True:
                b = data[i]; i += 1
                val |= (b & 0x7F) << shift
                if not (b & 0x80):
                    break
                shift += 7
            fields.append((fnum, wire, val))
        elif wire == 1:
            fields.append((fnum, wire, data[i:i + 8]))
            i += 8
        elif wire == 2:
            ln, shift = 0, 0
            while True:
                b = data[i]; i += 1
                ln |= (b & 0x7F) << shift
                if not (b & 0x80):
                    break
                shift += 7
            fields.append((fnum, wire, data[i:i + ln]))
            i += ln
        elif wire == 5:
            fields.append((fnum, wire, data[i:i + 4]))
            i += 4
        else:
            raise ValueError(f"Unsupported protobuf wire type: {wire}")
    return fields


def encode_proto(fields: list[tuple[int, int, Any]]) -> bytes:
    """Encode (field_num, wire_type, value) tuples back to protobuf wire bytes."""
    out = bytearray()
    for fnum, wire, val in fields:
        out.extend(encode_varint((fnum << 3) | wire))
        if wire == 0:
            out.extend(encode_varint(val))
        elif wire == 2:
            out.extend(encode_varint(len(val)))
            out.extend(val)
        elif wire in (1, 5):
            out.extend(val)
        else:
            raise ValueError(f"Unsupported wire type: {wire}")
    return bytes(out)


def make_workspace_msg(folder_uri: str) -> bytes:
    return encode_proto([
        (1, 2, folder_uri.encode("utf-8")),
        (3, 2, b""),
    ])


def update_metadata_blob(blob: bytes, target_project_id: str, target_folder_uri: str) -> bytes:
    # Fields: 1=workspace_msg, 7=folder_uri, 18=project_id (stripped when OUTSIDE)
    fields = parse_proto(blob)
    kept = [(f, w, v) for (f, w, v) in fields if f not in (1, 7, 18)]
    in_project = target_project_id != OUTSIDE and bool(target_folder_uri)

    new_fields = []
    if in_project:
        new_fields.append((1, 2, make_workspace_msg(target_folder_uri)))
    for item in kept:
        if item[0] < 7:
            new_fields.append(item)
    if in_project:
        new_fields.append((7, 2, target_folder_uri.encode("utf-8")))
    for item in kept:
        if 7 <= item[0] < 18:
            new_fields.append(item)
    new_fields.append((18, 2, target_project_id.encode("utf-8")))
    for item in kept:
        if item[0] >= 18:
            new_fields.append(item)
    return encode_proto(new_fields)


def update_raw_summary(blob: bytes, target_project_id: str, target_folder_uri: str) -> bytes:
    # Fields: 9=workspace_msg, 17=embedded trajectory_metadata_blob
    fields = parse_proto(blob)
    in_project = target_project_id != OUTSIDE and bool(target_folder_uri)
    new_fields = []
    inserted_f9 = False
    for fnum, wire, val in fields:
        if fnum == 9:
            continue
        if not inserted_f9 and fnum > 9 and in_project:
            new_fields.append((9, 2, make_workspace_msg(target_folder_uri)))
            inserted_f9 = True
        if fnum == 17 and wire == 2:
            val = update_metadata_blob(val, target_project_id, target_folder_uri)
        new_fields.append((fnum, wire, val))
    if not inserted_f9 and in_project:
        new_fields.append((9, 2, make_workspace_msg(target_folder_uri)))
    return encode_proto(new_fields)


def update_hub_proto(pb_bytes: bytes, updates: dict[str, bytes]) -> tuple[bytes, set[str]]:
    top = parse_proto(pb_bytes)
    updated_ids = set()
    new_top = []
    bytes_map = {cid.encode("utf-8"): raw for cid, raw in updates.items()}
    for fnum, wire, val in top:
        if fnum == 1 and wire == 2:
            entry_fields = parse_proto(val)
            entry_cid = None
            for ef, ew, ev in entry_fields:
                if ef == 1 and ew == 2:
                    entry_cid = ev
                    break
            if entry_cid in bytes_map:
                new_entry = []
                for ef, ew, ev in entry_fields:
                    if ef == 2 and ew == 2:
                        new_entry.append((2, 2, bytes_map[entry_cid]))
                    else:
                        new_entry.append((ef, ew, ev))
                val = encode_proto(new_entry)
                updated_ids.add(entry_cid.decode("utf-8"))
        new_top.append((fnum, wire, val))
    return encode_proto(new_top), updated_ids


# ---------------------------------------------------------------------------
# Project, daemon & conversation discovery
# ---------------------------------------------------------------------------

def load_projects() -> dict:
    projects = {
        OUTSIDE: {"id": OUTSIDE, "name": "No Project", "folderUri": ""},
    }
    if PROJECTS_DIR.exists():
        for p in sorted(PROJECTS_DIR.glob("*.json")):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                continue
            pid = data.get("id") or p.stem
            resources = data.get("projectResources", {}).get("resources", [])
            folder_uri = resources[0].get("folderUri", "") if resources else ""
            projects[pid] = {
                "id": pid,
                "name": data.get("name", pid),
                "folderUri": folder_uri,
            }
    return projects


def resolve_project(query: str, projects: dict) -> dict:
    q = query.strip()
    if q.lower() in ("outside-of-project", "no project", "none", "outside", "unassigned", ""):
        return projects[OUTSIDE]
    if q in projects:
        return projects[q]
    matches = [p for p in projects.values() if p["name"].lower() == q.lower()]
    if len(matches) == 1:
        return matches[0]
    sub = [p for p in projects.values() if q.lower() in p["name"].lower()]
    if len(sub) == 1:
        return sub[0]
    available = ", ".join(f"{p['name']} ({p['id']})" for p in projects.values())
    raise ValueError(f"Could not uniquely match project {query!r}. Available: {available}")


def discover_ls_connection() -> tuple:
    ls_addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "")
    csrf = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "")
    if ls_addr and csrf:
        return ls_addr, csrf

    daemon_dir = AGY_DIR / "daemon"
    if not daemon_dir.exists():
        return "", ""
    candidates = sorted(daemon_dir.glob("hub_*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    for c in candidates:
        try:
            d = json.loads(c.read_text(encoding="utf-8"))
            port = d.get("httpPort") or d.get("port") or d.get("extensionServerPort")
            token = d.get("csrfToken") or d.get("csrf_token") or ""
            pid = d.get("pid")
            if pid and not pid_is_alive(int(pid)):
                continue
            if port and token:
                addr = f"127.0.0.1:{port}"
                try:
                    with urllib.request.urlopen(f"http://{addr}/healthz", timeout=1.5) as r:
                        if r.status == 200:
                            return addr, token
                except Exception:
                    continue
        except Exception:
            continue
    return "", ""


def list_conversations_snapshot() -> list:
    db = AGY_DIR / "conversation_summaries.db"
    if not db.exists():
        return []
    projects = load_projects()
    with tempfile.TemporaryDirectory() as td:
        for s in ("", "-wal", "-shm"):
            src = Path(str(db) + s)
            if src.exists():
                shutil.copy2(src, Path(td) / (db.name + s))
        conn = sqlite3.connect(str(Path(td) / db.name))
        rows = conn.execute(
            """
            SELECT conversation_id, title, project_id, last_modified_time, not_fully_idle, step_count
            FROM conversation_summaries
            WHERE parent_conversation_id = ''
            ORDER BY last_modified_time DESC
            """
        ).fetchall()
        conn.close()
    out = []
    for cid, title, pid, mtime, not_idle, step_count in rows:
        norm_pid = pid or OUTSIDE
        pname = projects.get(norm_pid, {}).get("name", norm_pid)
        out.append({
            "id": cid,
            "title": title or "(Untitled)",
            "project_id": norm_pid,
            "project_name": pname,
            "last_modified_time": mtime,
            "not_fully_idle": bool(not_idle),
            "step_count": step_count or 0,
        })
    return out


def get_conversations_info(conv_ids: list) -> list:
    projects = load_projects()
    by_id = {c["id"]: c for c in list_conversations_snapshot()}
    result = []
    for cid in conv_ids:
        if cid in by_id:
            result.append(by_id[cid])
            continue
        ann = AGY_DIR / "annotations" / f"{cid}.pbtxt"
        title = "(Untitled)"
        if ann.exists():
            txt = ann.read_text(encoding="utf-8", errors="replace")
            if 'title:"' in txt:
                title = txt.split('title:"', 1)[1].split('"', 1)[0]
        result.append({
            "id": cid,
            "title": title,
            "project_id": OUTSIDE,
            "project_name": projects[OUTSIDE]["name"],
            "not_fully_idle": False,
            "step_count": 0,
        })
    return result


def get_active_other_conversations(caller_id: str = "") -> list:
    active_by_id = {}

    ls_addr, csrf = discover_ls_connection()
    if ls_addr and csrf:
        url = f"http://{ls_addr}/product.v1.ConversationService/ListConversations"
        page_token = ""
        while True:
            payload = {"pageSize": 100, "includeArchived": True}
            if page_token:
                payload["pageToken"] = page_token
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "Connect-Protocol-Version": "1",
                    "x-antigravity-csrf-token": csrf,
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=5) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
            except Exception:
                break
            for c in data.get("conversations", []):
                cid = c.get("id", "")
                if not cid or cid == caller_id:
                    continue
                rstate = c.get("state", {}).get("runState", "RUN_STATE_IDLE")
                if rstate in ("RUN_STATE_RUNNING", "RUN_STATE_CANCELLING"):
                    title = (
                        c.get("annotations", {}).get("title")
                        or c.get("state", {}).get("summary")
                        or "(Untitled)"
                    )
                    active_by_id[cid] = {
                        "id": cid,
                        "title": title,
                        "runState": rstate,
                        "reason": "Active turn in progress",
                    }
            page_token = data.get("nextPageToken", "")
            if not page_token:
                break

    db = AGY_DIR / "conversation_summaries.db"
    if db.exists():
        try:
            with tempfile.TemporaryDirectory() as td:
                for s in ("", "-wal", "-shm"):
                    src = Path(str(db) + s)
                    if src.exists():
                        shutil.copy2(src, Path(td) / (db.name + s))
                conn = sqlite3.connect(str(Path(td) / db.name))
                rows = conn.execute(
                    """
                    SELECT conversation_id, title, parent_conversation_id
                    FROM conversation_summaries
                    WHERE not_fully_idle = 1
                    """
                ).fetchall()
                conn.close()
            for cid, title, parent_id in rows:
                effective_id = parent_id or cid
                if effective_id == caller_id or cid == caller_id:
                    continue
                if effective_id not in active_by_id:
                    active_by_id[effective_id] = {
                        "id": effective_id,
                        "title": title or "(Untitled)",
                        "runState": "BACKGROUND_TASK_RUNNING",
                        "reason": "Background task or turn still active",
                    }
        except Exception:
            pass

    return list(active_by_id.values())


# ---------------------------------------------------------------------------
# Move history log (zero-risk metadata stored outside Antigravity DBs)
# ---------------------------------------------------------------------------

def load_move_history() -> dict:
    if not HISTORY_FILE.exists():
        return {}
    try:
        data = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def record_move_history(moved_items: list, target: dict):
    projects = load_projects()
    hist = load_move_history()
    now_iso = datetime.now(timezone.utc).isoformat()
    for item in moved_items:
        cid = item["conversation_id"]
        from_pid = item.get("from_project") or OUTSIDE
        from_name = projects.get(from_pid, {}).get("name", from_pid or "No Project")
        entry = {
            "timestamp": now_iso,
            "from_project_id": from_pid,
            "from_project_name": from_name,
            "to_project_id": target["id"],
            "to_project_name": target["name"],
            "step_count": item.get("step_count", 0),
        }
        hist.setdefault(cid, []).append(entry)
    HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = HISTORY_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(hist, indent=2), encoding="utf-8")
    os.replace(tmp, HISTORY_FILE)


# ---------------------------------------------------------------------------
# Core surgical move
# ---------------------------------------------------------------------------

def perform_moves(base_dir: Path, conv_ids: list[str], target: dict[str, Any]) -> dict[str, Any]:
    """Atomically update per-conversation DB, summaries DB, FTS index, and hub proto."""
    target_pid = target["id"]
    target_uri = target["folderUri"]
    target_name = target["name"]

    summaries_db = base_dir / "conversation_summaries.db"
    hub_pb = base_dir / "agyhub_summaries_proto.pb"

    sconn = sqlite3.connect(str(summaries_db), timeout=15)
    raw_updates = {}
    details = []

    try:
        for cid in conv_ids:
            conv_db = base_dir / "conversations" / f"{cid}.db"
            if not conv_db.exists():
                raise RuntimeError(f"Conversation database not found: {conv_db}")

            cconn = sqlite3.connect(str(conv_db), timeout=15)
            try:
                row = cconn.execute("SELECT data FROM trajectory_metadata_blob WHERE id='main'").fetchone()
                if not row:
                    raise RuntimeError(f"No trajectory_metadata_blob row for {cid}")
                old_meta = bytes(row[0])
                new_meta = update_metadata_blob(old_meta, target_pid, target_uri)
                cconn.execute("UPDATE trajectory_metadata_blob SET data=? WHERE id='main'", (new_meta,))
                cconn.commit()
            finally:
                cconn.close()

            srow = sconn.execute(
                "SELECT project_id, raw_summary, step_count FROM conversation_summaries WHERE conversation_id=?",
                (cid,),
            ).fetchone()
            if not srow:
                raise RuntimeError(f"Conversation {cid} not found in conversation_summaries.db")
            old_pid, old_raw, step_count = srow[0], bytes(srow[1]), srow[2] or 0
            new_raw = update_raw_summary(old_raw, target_pid, target_uri)
            new_ws_uris = json.dumps([target_uri]) if (target_pid != OUTSIDE and target_uri) else ""
            sconn.execute(
                "UPDATE conversation_summaries SET project_id=?, workspace_uris=?, raw_summary=? WHERE conversation_id=?",
                (target_pid, new_ws_uris, new_raw, cid),
            )
            ws_label = target_name if (target_pid != OUTSIDE and target_uri) else ""
            proj_label = target_name if target_pid != OUTSIDE else ""
            sconn.execute(
                "UPDATE conversations_fts SET workspace=?, project=? WHERE conversation_id=? AND title != ''",
                (ws_label, proj_label, cid),
            )
            raw_updates[cid] = new_raw
            details.append({
                "conversation_id": cid,
                "from_project": old_pid or OUTSIDE,
                "to_project": target_pid,
                "step_count": step_count,
                "meta_bytes": f"{len(old_meta)}->{len(new_meta)}",
            })
        sconn.commit()
    finally:
        sconn.close()

    hub_updated = []
    if hub_pb.exists():
        old_pb = hub_pb.read_bytes()
        new_pb, updated_ids = update_hub_proto(old_pb, raw_updates)
        tmp_pb = hub_pb.with_suffix(".pb.tmp")
        tmp_pb.write_bytes(new_pb)
        os.replace(tmp_pb, hub_pb)
        hub_updated = sorted(updated_ids)

    return {"moved": details, "hub_cache_updated": hub_updated}


def run_dry_run(conv_ids: list, target: dict) -> dict:
    with tempfile.TemporaryDirectory() as td:
        tpath = Path(td)
        (tpath / "conversations").mkdir()
        for cid in conv_ids:
            for suffix in ("", "-wal", "-shm"):
                src = AGY_DIR / "conversations" / f"{cid}.db{suffix}"
                if src.exists():
                    shutil.copy2(src, tpath / "conversations" / src.name)
        for rel in (
            "conversation_summaries.db",
            "conversation_summaries.db-wal",
            "conversation_summaries.db-shm",
            "agyhub_summaries_proto.pb",
        ):
            src = AGY_DIR / rel
            if src.exists():
                shutil.copy2(src, tpath / rel)

        res = perform_moves(tpath, conv_ids, target)

        sconn = sqlite3.connect(str(tpath / "conversation_summaries.db"))
        for cid in conv_ids:
            cconn = sqlite3.connect(str(tpath / "conversations" / f"{cid}.db"))
            parse_proto(cconn.execute("SELECT data FROM trajectory_metadata_blob WHERE id='main'").fetchone()[0])
            cconn.close()
            row = sconn.execute(
                "SELECT project_id, raw_summary FROM conversation_summaries WHERE conversation_id=?",
                (cid,),
            ).fetchone()
            assert row[0] == target["id"], f"Mismatch after dry-run for {cid}"
            parse_proto(row[1])
        sconn.close()
        if (tpath / "agyhub_summaries_proto.pb").exists():
            parse_proto((tpath / "agyhub_summaries_proto.pb").read_bytes())
        return res


# ---------------------------------------------------------------------------
# Lightweight backups + automatic housekeeping
# ---------------------------------------------------------------------------

def prune_old_backups(keep: int = MAX_BACKUPS_TO_KEEP) -> int:
    if not BACKUP_ROOT.exists():
        return 0
    dirs = sorted(
        [d for d in BACKUP_ROOT.iterdir() if d.is_dir() and d.name.startswith("move_")],
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    removed = 0
    for old_dir in dirs[keep:]:
        try:
            shutil.rmtree(old_dir)
            removed += 1
        except OSError:
            pass
    return removed


def backup_targets(conv_ids: list, keep_backups: int = MAX_BACKUPS_TO_KEEP) -> Path:
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    bdir = BACKUP_ROOT / f"move_{ts}"
    (bdir / "conversations").mkdir(parents=True, exist_ok=True)
    for cid in conv_ids:
        for suffix in ("", "-wal", "-shm"):
            src = AGY_DIR / "conversations" / f"{cid}.db{suffix}"
            if src.exists():
                shutil.copy2(src, bdir / "conversations" / src.name)
    for rel in (
        "conversation_summaries.db",
        "conversation_summaries.db-wal",
        "conversation_summaries.db-shm",
        "agyhub_summaries_proto.pb",
    ):
        src = AGY_DIR / rel
        if src.exists():
            shutil.copy2(src, bdir / rel)
    keep = max(1, min(100, int(keep_backups)))
    pruned = prune_old_backups(keep)
    if pruned:
        log_msg(f"Backup housekeeping pruned {pruned} old backup(s); keeping latest {keep}.")
    return bdir


def write_status(state: str, **extra):
    payload = {
        "state": state,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        **extra,
    }
    STATUS_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATUS_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    os.replace(tmp, STATUS_FILE)


def log_msg(msg: str):
    ts = datetime.now(timezone.utc).isoformat()
    line = f"[{ts}] {msg}"
    print(line, flush=True)
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def verify_persisted(conv_ids: list, target_pid: str) -> bool:
    db = AGY_DIR / "conversation_summaries.db"
    with tempfile.TemporaryDirectory() as td:
        for s in ("", "-wal", "-shm"):
            src = Path(str(db) + s)
            if src.exists():
                shutil.copy2(src, Path(td) / (db.name + s))
        conn = sqlite3.connect(str(Path(td) / db.name))
        ok = True
        for cid in conv_ids:
            row = conn.execute(
                "SELECT project_id FROM conversation_summaries WHERE conversation_id=?",
                (cid,),
            ).fetchone()
            if not row or row[0] != target_pid:
                ok = False
        conn.close()
        return ok


def execute_live_bounce(
    conv_ids: list[str],
    target: dict[str, Any],
    caller_id: str = "",
    wait_for_idle: bool = False,
    max_backups: int = MAX_BACKUPS_TO_KEEP,
    send_notify: bool = True,
) -> None:
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    LOG_FILE.write_text("", encoding="utf-8")
    write_status("starting", conv_ids=conv_ids, target_id=target["id"], target_name=target["name"], message="Preparing move…")
    log_msg(f"Starting LIVE move of {len(conv_ids)} conversation(s) -> {target['name']} ({target['id']})")

    try:
        busy = get_active_other_conversations(caller_id)
        if busy and not wait_for_idle:
            names = ", ".join(b["title"] for b in busy)
            log_msg(f"BLOCKED: Active conversations running: {names}")
            write_status("blocked", active_conversations=busy, message="Blocked by active conversations")
            print(json.dumps({"status": "busy", "active_conversations": busy}, indent=2))
            sys.exit(2)

        if busy and wait_for_idle:
            write_status("waiting", active_conversations=busy, message="Waiting for active turns to finish…")
            while True:
                time.sleep(2.0)
                busy = get_active_other_conversations(caller_id)
                if not busy:
                    log_msg("All other conversations are now idle. Proceeding with move...")
                    break

        write_status("moving", conv_ids=conv_ids, target_name=target["name"], message="Validating and backing up…")
        run_dry_run(conv_ids, target)
        log_msg("Dry-run passed.")

        bdir = backup_targets(conv_ids, keep_backups=max_backups)
        log_msg(f"Lightweight backup saved to {bdir}")

        old_pids = get_ls_pids()
        write_status("restarting", conv_ids=conv_ids, target_name=target["name"], message="Applying move and restarting background server…")
        log_msg(f"Stopping language server PID(s): {old_pids}")
        terminate_pids(old_pids)

        deadline = time.time() + 5.0
        while time.time() < deadline:
            if not any(pid_is_alive(pid) for pid in old_pids):
                break
            time.sleep(0.05)

        t0 = time.time()
        res = perform_moves(AGY_DIR, conv_ids, target)
        elapsed_ms = int((time.time() - t0) * 1000)
        log_msg(f"Surgical move applied in {elapsed_ms}ms: {json.dumps(res)}")

        new_pids = []
        respawn_deadline = time.time() + 20.0
        while time.time() < respawn_deadline:
            cur = [p for p in get_ls_pids() if p not in old_pids]
            if cur:
                new_pids = cur
                addr, _ = discover_ls_connection()
                if addr:
                    break
            time.sleep(0.3)

        time.sleep(1.5)
        persisted = verify_persisted(conv_ids, target["id"])
        log_msg(f"Respawned LS PID(s): {new_pids} | Persisted check: {persisted}")

        if persisted:
            record_move_history(res["moved"], target)
            write_status(
                "done",
                persisted=True,
                conv_ids=conv_ids,
                moved_count=len(res["moved"]),
                target_id=target["id"],
                target_name=target["name"],
                message=f"Moved {len(res['moved'])} conversation(s) to {target['name']}",
            )
            if send_notify:
                notify("Move Conversation", f"Moved {len(res['moved'])} conversation(s) to {target['name']}.")
        else:
            write_status(
                "error",
                persisted=False,
                error="Background server reloaded before changes persisted. Please retry.",
            )
    except Exception as e:
        log_msg(f"ERROR during live move: {e}")
        write_status("error", error=str(e))
        raise


def execute_cold_bounce(
    conv_ids: list[str],
    target: dict[str, Any],
    max_backups: int = MAX_BACKUPS_TO_KEEP,
    send_notify: bool = True,
) -> None:
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    LOG_FILE.write_text("", encoding="utf-8")
    log_msg(f"Starting COLD move of {conv_ids} -> {target['name']} ({target['id']})")
    run_dry_run(conv_ids, target)
    bdir = backup_targets(conv_ids, keep_backups=max_backups)
    log_msg(f"Lightweight backup saved to {bdir}")

    if IS_MACOS:
        subprocess.run(["osascript", "-e", 'quit app "Antigravity"'], check=False)
    elif IS_WINDOWS:
        subprocess.run(["taskkill", "/IM", "Antigravity.exe"], check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    else:
        subprocess.run(["pkill", "-f", "antigravity"], check=False)

    deadline = time.time() + 15.0
    while time.time() < deadline and antigravity_app_running():
        time.sleep(0.25)
    time.sleep(1.0)

    res = perform_moves(AGY_DIR, conv_ids, target)
    record_move_history(res["moved"], target)
    log_msg(f"Surgical move applied: {json.dumps(res)}")
    if IS_MACOS:
        subprocess.run(["open", "-a", "Antigravity"], check=False)
    if send_notify:
        notify("Move Conversation", f"Moved {len(res['moved'])} conversation(s) to {target['name']}.")


def main():
    p = argparse.ArgumentParser(description="Move Antigravity conversations in-place.")
    p.add_argument("--list-projects", action="store_true")
    p.add_argument("--list-conversations", action="store_true")
    p.add_argument("--conv-info", action="append", default=[], help="Conversation ID(s) to inspect (repeatable)")
    p.add_argument("--move-history", default="", help="Return move history entries for a conversation ID (or 'all')")
    p.add_argument("--prune-backups", action="store_true", help="Prune per-move backups to latest MAX_BACKUPS_TO_KEEP")
    p.add_argument("--check-active", action="store_true")
    p.add_argument("--caller-id", default="")
    p.add_argument("--conv-id", action="append", default=[])
    p.add_argument("--target")
    p.add_argument("--mode", choices=["dry-run", "live", "cold"], default="dry-run")
    p.add_argument("--wait-for-idle", action="store_true")
    p.add_argument("--max-backups", type=int, default=MAX_BACKUPS_TO_KEEP, help="Number of timestamped backups to retain (1-100)")
    p.add_argument("--no-notify", action="store_true", help="Disable OS desktop notifications on completion")
    p.add_argument("--detach", action="store_true")
    args = p.parse_args()

    projects = load_projects()
    if args.list_projects:
        print(json.dumps(list(projects.values()), indent=2))
        return
    if args.list_conversations:
        print(json.dumps(list_conversations_snapshot(), indent=2))
        return
    if args.prune_backups:
        removed = prune_old_backups(MAX_BACKUPS_TO_KEEP)
        print(json.dumps({"pruned": removed, "kept_max": MAX_BACKUPS_TO_KEEP}))
        return
    if args.move_history:
        hist = load_move_history()
        if args.move_history == "all":
            print(json.dumps(hist, indent=2))
        else:
            print(json.dumps({"id": args.move_history, "history": hist.get(args.move_history, [])}, indent=2))
        return
    if args.conv_info:
        items = get_conversations_info([validate_conv_id(cid) for cid in args.conv_info])
        if len(items) == 1:
            print(json.dumps(items[0], indent=2))
        else:
            print(json.dumps({"conversations": items}, indent=2))
        return
    if args.check_active:
        busy = get_active_other_conversations(args.caller_id)
        print(json.dumps({"idle": len(busy) == 0, "active_conversations": busy}, indent=2))
        return

    if not args.conv_id or not args.target:
        p.error("--conv-id and --target are required.")

    unique_cids = [validate_conv_id(cid) for cid in dict.fromkeys(args.conv_id)]
    target = resolve_project(args.target, projects)

    if args.mode == "dry-run":
        res = run_dry_run(unique_cids, target)
        print(json.dumps({"status": "dry-run-ok", "target": target, "result": res}, indent=2))
        return

    max_backups = max(1, min(100, args.max_backups))
    send_notify = not args.no_notify

    if args.detach:
        write_status("starting", conv_ids=unique_cids, target_id=target["id"], target_name=target["name"], message="Starting move…")
        cmd = [sys.executable, __file__, "--target", target["id"], "--mode", args.mode, "--max-backups", str(max_backups)]
        if args.caller_id:
            cmd.extend(["--caller-id", args.caller_id])
        if args.wait_for_idle:
            cmd.append("--wait-for-idle")
        if args.no_notify:
            cmd.append("--no-notify")
        for cid in unique_cids:
            cmd.extend(["--conv-id", cid])
        proc = popen_detached(cmd)
        print(json.dumps({"status": "detached", "pid": proc.pid, "mode": args.mode, "wait_for_idle": args.wait_for_idle, "target": target}))
        return

    if args.mode == "live":
        execute_live_bounce(
            unique_cids,
            target,
            caller_id=args.caller_id,
            wait_for_idle=args.wait_for_idle,
            max_backups=max_backups,
            send_notify=send_notify,
        )
    elif args.mode == "cold":
        execute_cold_bounce(unique_cids, target, max_backups=max_backups, send_notify=send_notify)


if __name__ == "__main__":
    main()
