# Move Conversation (Drag & Drop)

A cross-platform **BetterGravity plugin** (`v2.1.4`) that lets you relocate one or more Antigravity conversations across projects—or to/from **No Project**—via drag-and-drop or the sidebar context menu.

> [!IMPORTANT]
> **Requires BetterGravity — does not work on vanilla Antigravity.**  
> This plugin depends on BetterGravity's plugin host runtime (`plugin.styles`, `plugin.dom.observe`, `plugin.ui.contextMenu`, `plugin.ui.modal`, `plugin.onDispose`) and plugin directory layout. Stock/vanilla Antigravity has no compatible plugin API and cannot load [`index.js`](index.js).

## Features

- **Drag & Drop**: Drag any conversation row in the sidebar and drop it onto a project header (or **No Project** / **Conversations**).
- **Cross-Project Multi-Select**: `Cmd/Ctrl`-click to toggle individual conversations or `Shift`-click for range selection, then drag or use the floating selection bar / right-click menu to move them in a single batch.
- **Confirmation Dialog & Active-Turn Guard**: Displays source/destination details and blocks moves while any conversation has an active turn or background task running.
- **Safe In-Place Updates**: Performs a dry-run validation on a temporary copy, creates a timestamped backup (automatically pruning to the newest 10 backups), updates SQLite + protobuf metadata losslessly, and briefly refreshes the background language server (~3 seconds) without closing Antigravity.
- **In-Chat Timeline Markers**: Renders a subtle `"Conversation moved from X to Y"` pill chronologically inside the chat view using a separate `move_history.json` log.
- **Native BetterGravity Settings**: Configurable via `plugin.settings.define` directly inside BetterGravity's Settings menu (timeline markers, active-turn block/queue behavior, single-move confirmation, hidden project IDs, backup retention, OS notifications, and bridge URL).

## Requirements

- **BetterGravity** (Antigravity plugin host)
- **Python 3.8+** (standard library only—no `pip` packages required)
- **OS**: macOS, Windows, or Linux

## Installation

### Option 1: Install with an Antigravity Prompt (Recommended)

Paste this prompt into Antigravity:

> Install the BetterGravity plugin from https://github.com/kyleobrien91/bettergravity-move-conversation into my BetterGravity `plugins/move-conversation` directory (`~/Library/Application Support/BetterGravity/plugins/move-conversation` on macOS, `%APPDATA%\BetterGravity\plugins\move-conversation` on Windows, or `~/.config/BetterGravity/plugins/move-conversation` on Linux), start `scripts/move_bridge.py` in the background, verify `http://127.0.0.1:17821/health` returns `ok: true`, and optionally set up auto-start on login for my OS.

### Option 2: Manual Installation

1. **Install the plugin files** into your BetterGravity `plugins/move-conversation` directory:
   - **macOS**: `~/Library/Application Support/BetterGravity/plugins/move-conversation`
   - **Windows**: `%APPDATA%\BetterGravity\plugins\move-conversation`
   - **Linux**: `~/.config/BetterGravity/plugins/move-conversation`

   ```bash
   git clone https://github.com/kyleobrien91/bettergravity-move-conversation.git move-conversation
   ```

2. **Start the local bridge** (`127.0.0.1:47821`) in the background:

   ```bash
   python3 scripts/move_bridge.py
   ```

   On Windows (one-time auto-start setup via PowerShell 7):

   ```powershell
   pwsh -NoProfile -ExecutionPolicy Bypass -File "$env:APPDATA\BetterGravity\plugins\move-conversation\scripts\install_bridge_task.ps1"
   ```

   Or run manually in the background:

   ```powershell
   pythonw scripts\move_bridge.py
   ```

> [!TIP]
> You can configure your OS startup manager (LaunchAgent on macOS, Task Scheduler on Windows, or a `systemd --user` service on Linux) to start `scripts/move_bridge.py` automatically at login.

## Settings

In BetterGravity's **Settings** menu under **Move Conversation (Drag & Drop)**, you can configure:

| Setting | Default | Description |
| :--- | :--- | :--- |
| **Show in-chat move timeline markers** | `true` | Toggle the `"⇄ Conversation moved from X to Y"` timeline pills inside chats. |
| **When conversations are active** | `block` | Choose whether to block moves while turns/tasks are active or queue and wait until idle. |
| **Confirm single-conversation moves** | `true` | Prompt before moving a single idle conversation (batches and active-turn warnings always prompt). |
| **Hidden project IDs** | `""` | Comma-separated project IDs to exclude from drop targets and the Move picker. |
| **Max backups to keep** | `10` | Number of timestamped pre-move backups to retain (`1`–`100`). |
| **OS desktop notifications** | `true` | Send an OS notification (macOS/Linux) in addition to the in-app toast. |
| **Local bridge URL** | `http://127.0.0.1:17821` | Loopback HTTP address for `scripts/move_bridge.py`. |

## Architecture & How It Works

### Component Overview

- [`plugin.json`](plugin.json) — BetterGravity plugin manifest.
- [`index.js`](index.js) — Frontend UI plugin (sidebar drag-and-drop, `Cmd/Ctrl` & `Shift` multi-select, confirmation modal, toast notifications, and in-chat move timeline markers).
- [`scripts/move_bridge.py`](scripts/move-bridge.py) — Loopback-only (`127.0.0.1:47821`) Python HTTP server bridging the renderer UI to the Python CLI engine.
- [`scripts/move_conversation.py`](scripts/move_conversation.py) — Core engine handling project/conversation discovery, active-turn checks, dry-run validation, backups, and lossless SQLite/protobuf updates.

### End-to-End Flow

```text
BetterGravity UI (index.js)
  │  1. Drag/drop or context-menu → fetch /conv-info & /check-active
  ▼
Local HTTP Bridge (127.0.0.1:47821 — move_bridge.py)
  │  2. Validate IDs, skip no-ops, run --mode dry-run on temp copies
  │  3. Spawn detached live move (--mode live --detach)
  ▼
Core Engine (move_conversation.py)
  ├─ 4. Verify no active turns / background tasks (LS API + SQLite)
  ├─ 5. Save timestamped backup (prune to newest 10)
  ├─ 6. Stop background `language_server --standalone`
  ├─ 7. Atomically update per-conv DB, summaries DB, FTS index, & hub .pb
  ├─ 8. Wait for Antigravity to respawn `language_server` (~3s)
  └─ 9. Verify persistence in SQLite & append to move_history.json
```

### Why BetterGravity Is Required (and Vanilla Antigravity Won't Work)

- **UI Runtime API**: [`index.js`](index.js) relies on BetterGravity's injected `plugin.*` runtime (`plugin.styles.add`, `plugin.dom.observe`, `plugin.ui.contextMenu`, `plugin.ui.modal`, `plugin.onDispose`) to hook into the Electron renderer DOM, register sidebar context menu items, and clean up on unload. Vanilla Antigravity does not ship a user-plugin loader or expose any `plugin.*` API, so it cannot load or run `index.js`.
- **Standalone CLI fallback**: The backend engine [`scripts/move_conversation.py`](scripts/move_conversation.py) has no BetterGravity UI dependency and can be run directly from a terminal if needed, though all drag-and-drop, multi-select, and timeline-banner features require BetterGravity.

### Architectural Decisions & Justifications

- **Why a separate local Python HTTP bridge (`127.0.0.1:47821`) instead of doing everything in `index.js`?**  
  BetterGravity UI plugins run inside the renderer context without direct access to SQLite, local filesystem atomic writes, or OS process management (`taskkill`/`SIGTERM`/`pgrep`). A loopback-only Python stdlib HTTP server keeps the UI sandboxed while giving the engine clean cross-platform OS and SQLite access with zero `npm` or `pip` dependencies.
- **Why does moving briefly restart the background `language_server` (~3 seconds) and lock the UI?**  
  Antigravity's `language_server` holds in-memory conversation/project state and open SQLite WAL handles. Modifying the databases while it is running risks either the server overwriting your changes on its next flush or the sidebar displaying stale state. Stopping `language_server --standalone` (only after verifying no turns or background tasks are active), applying the edits, and letting Antigravity automatically respawn it keeps the main Antigravity window open while ensuring a clean reload. The temporary UI lock prevents starting a new turn mid-restart.
- **Why a custom stdlib protobuf wire codec instead of `google.protobuf` + `.proto` files?**  
  Using `parse_proto` / `encode_proto` in pure Python eliminates external dependencies (`pip install` is never required) and preserves all unknown protobuf fields losslessly. Only the workspace URI and project ID fields (`1`, `7`, `18`, and `9`/`17`) are rewritten; everything else round-trips byte-for-byte.
- **Why update 4 storage targets (`<id>.db`, `conversation_summaries`, `conversations_fts`, `agyhub_summaries_proto.pb`)?**  
  Antigravity reads project associations from per-conversation metadata (`trajectory_metadata_blob`), the global SQLite summary cache + full-text search index, and the hub protobuf cache. Updating all four together ensures sidebar grouping, search, and reopening the conversation stay consistent—and moving to `outside-of-project` ("No Project") strips workspace URI fields rather than writing empty strings.
- **Why are in-chat `"Conversation moved from X to Y"` pills stored in `move_history.json` instead of Antigravity's trajectory DB?**  
  Injecting synthetic events into Antigravity's trajectory database would alter conversation step counts and risk corrupting LLM context or breaking schema expectations. Storing move events in a separate `move_history.json` and positioning them in the DOM via React fiber `stepIndex` inspection is completely non-destructive and reversible.

## Data & Backups

Runtime state is stored outside Antigravity's databases under:

- **macOS**: `~/Library/Application Support/BetterGravity/plugin-data/move-conversation/`
- **Windows**: `%APPDATA%\BetterGravity\plugin-data\move-conversation\`
- **Linux**: `~/.config/BetterGravity/plugin-data/move-conversation/`

Override this location with the `MOVE_CONVERSATION_DATA_DIR` environment variable if needed.

## Development & Testing

Run syntax checks and the standard-library test suite:

```bash
python -m py_compile scripts/move_bridge.py scripts/move_conversation.py
python -m unittest discover -s tests -v
node --check index.js
```

## License

[MIT](LICENSE)
