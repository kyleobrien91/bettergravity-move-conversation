// Move Conversation (Drag & Drop) — BetterGravity Plugin v2.1.4
// Loopback bridge UI: multi-select drag/drop, confirmation guard, and move-history pills.

const DEFAULT_BRIDGE = "http://127.0.0.1:17821";
const DRAG_MIME = "application/x-antigravity-conversations";

const DEFAULT_SETTINGS = {
  showTimelineMarkers: true,
  activeTurnBehavior: "block",
  confirmSingleMove: true,
  hiddenProjectIds: "",
  maxBackups: 10,
  desktopNotifications: true,
  bridgeUrl: DEFAULT_BRIDGE
};

const settings = typeof plugin?.settings?.define === "function"
  ? plugin.settings.define({
      showTimelineMarkers: {
        type: "boolean",
        label: "Show in-chat move timeline markers",
        description: "Display a subtle chronological pill inside moved conversations showing source and destination projects.",
        default: DEFAULT_SETTINGS.showTimelineMarkers
      },
      activeTurnBehavior: {
        type: "select",
        label: "When conversations are active",
        description: "Choose whether to block moves while a turn or background task is running, or queue and wait until idle.",
        default: DEFAULT_SETTINGS.activeTurnBehavior,
        options: [
          { value: "block", label: "Block move while turns are active" },
          { value: "wait", label: "Queue and wait until active turns finish" }
        ]
      },
      confirmSingleMove: {
        type: "boolean",
        label: "Confirm single-conversation moves",
        description: "Show the confirmation dialog before moving a single idle conversation (batches and active-turn warnings always prompt).",
        default: DEFAULT_SETTINGS.confirmSingleMove
      },
      hiddenProjectIds: {
        type: "string",
        label: "Hidden project IDs",
        description: "Comma-separated project IDs to exclude from drop targets and the Move picker.",
        default: DEFAULT_SETTINGS.hiddenProjectIds
      },
      maxBackups: {
        type: "number",
        label: "Max backups to keep",
        description: "Number of timestamped pre-move backups to retain (1–100).",
        default: DEFAULT_SETTINGS.maxBackups,
        min: 1,
        max: 100
      },
      desktopNotifications: {
        type: "boolean",
        label: "OS desktop notifications",
        description: "Show an OS notification (macOS/Linux) in addition to the in-app toast when a move finishes.",
        default: DEFAULT_SETTINGS.desktopNotifications
      },
      bridgeUrl: {
        type: "string",
        label: "Local bridge URL",
        description: "Loopback HTTP address for scripts/move_bridge.py.",
        default: DEFAULT_SETTINGS.bridgeUrl
      }
    })
  : { ...DEFAULT_SETTINGS };

function getBridgeUrl() {
  const raw = String(settings.bridgeUrl || DEFAULT_BRIDGE).trim().replace(/\/+$/, "");
  return raw || DEFAULT_BRIDGE;
}

function getHiddenProjectIdSet() {
  return new Set(
    String(settings.hiddenProjectIds || "")
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean)
  );
}

function getMaxBackupsSetting() {
  const n = Number.parseInt(String(settings.maxBackups ?? DEFAULT_SETTINGS.maxBackups), 10);
  if (!Number.isFinite(n)) return DEFAULT_SETTINGS.maxBackups;
  return Math.max(1, Math.min(100, n));
}

plugin.styles.add(`
  .bg-move-drop-active {
    outline: 2px dashed rgba(99, 102, 241, 0.9) !important;
    outline-offset: -2px !important;
    background: rgba(99, 102, 241, 0.16) !important;
    border-radius: 8px !important;
    transition: background 120ms ease, outline-color 120ms ease;
  }
  .bg-move-dragging {
    opacity: 0.48 !important;
  }
  [data-bg-move-selected="true"] {
    background: rgba(99, 102, 241, 0.24) !important;
    box-shadow: inset 3px 0 0 #6366f1 !important;
    border-radius: 6px !important;
  }
  [data-bg-move-selected="true"] > * {
    background: transparent !important;
  }
  .bg-move-drag-ghost {
    position: fixed;
    top: -1000px;
    left: -1000px;
    padding: 7px 13px;
    border-radius: 999px;
    background: #4f46e5;
    color: #ffffff;
    font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", "Segoe UI", sans-serif;
    font-size: 12.5px;
    font-weight: 600;
    box-shadow: 0 8px 24px rgba(0, 0, 0, 0.4);
    pointer-events: none;
    white-space: nowrap;
  }
  .bg-move-selection-bar {
    position: fixed;
    bottom: 18px;
    left: 16px;
    z-index: 2147483630;
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 8px 12px;
    border-radius: 11px;
    background: #1b1d24;
    color: #eef1f7;
    border: 1px solid rgba(99, 102, 241, 0.55);
    box-shadow: 0 12px 32px rgba(0, 0, 0, 0.5);
    font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", "Segoe UI", sans-serif;
    font-size: 12.5px;
    animation: bgMoveSlideUp 150ms ease-out;
  }
  .bg-move-selection-count {
    font-weight: 600;
    color: #c7d2fe;
    margin-right: 4px;
  }
  .bg-move-pill-btn {
    border: none;
    border-radius: 7px;
    padding: 5px 10px;
    font-size: 12px;
    font-weight: 500;
    cursor: pointer;
  }
  .bg-move-pill-primary {
    background: #6366f1;
    color: #ffffff;
  }
  .bg-move-pill-primary:hover {
    background: #4f46e5;
  }
  .bg-move-pill-ghost {
    background: rgba(255, 255, 255, 0.08);
    color: rgba(255, 255, 255, 0.85);
  }
  .bg-move-pill-ghost:hover {
    background: rgba(255, 255, 255, 0.14);
  }
  .bg-move-backdrop {
    position: fixed;
    inset: 0;
    z-index: 2147483640;
    background: rgba(8, 10, 16, 0.62);
    backdrop-filter: blur(4px);
    -webkit-backdrop-filter: blur(4px);
    display: flex;
    align-items: center;
    justify-content: center;
    pointer-events: all;
    animation: bgMoveFadeIn 140ms ease-out;
  }
  .bg-move-backdrop.bg-move-locked {
    cursor: wait;
  }
  .bg-move-dialog {
    position: relative;
    width: 510px;
    max-width: calc(100vw - 32px);
    max-height: calc(100vh - 48px);
    display: flex;
    flex-direction: column;
    background: #1b1d24;
    color: #eef1f7;
    border: 1px solid rgba(255, 255, 255, 0.12);
    border-radius: 14px;
    box-shadow: 0 24px 64px rgba(0, 0, 0, 0.55);
    padding: 20px 22px 18px;
    font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", "Segoe UI", sans-serif;
    line-height: 1.45;
  }
  .bg-move-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    margin-bottom: 14px;
  }
  .bg-move-title {
    margin: 0;
    font-size: 16px;
    font-weight: 600;
    color: #ffffff;
  }
  .bg-move-close {
    background: transparent;
    border: none;
    color: rgba(255, 255, 255, 0.6);
    width: 28px;
    height: 28px;
    border-radius: 7px;
    font-size: 18px;
    line-height: 1;
    cursor: pointer;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    transition: background 120ms ease, color 120ms ease;
  }
  .bg-move-close:hover {
    background: rgba(255, 255, 255, 0.1);
    color: #ffffff;
  }
  .bg-move-close:disabled,
  .bg-move-close.bg-move-hidden {
    opacity: 0;
    pointer-events: none;
  }
  .bg-move-details {
    background: rgba(255, 255, 255, 0.04);
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 10px;
    padding: 12px 14px;
    display: grid;
    grid-template-columns: 118px 1fr;
    gap: 8px 12px;
    font-size: 13px;
    margin-bottom: 14px;
  }
  .bg-move-batch-list {
    background: rgba(255, 255, 255, 0.04);
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 10px;
    padding: 8px 10px;
    max-height: 230px;
    overflow-y: auto;
    display: flex;
    flex-direction: column;
    gap: 8px;
    margin-bottom: 14px;
  }
  .bg-move-batch-row {
    padding: 8px 10px;
    border-radius: 8px;
    background: rgba(255, 255, 255, 0.03);
    border: 1px solid rgba(255, 255, 255, 0.06);
    font-size: 12.5px;
  }
  .bg-move-batch-row.bg-move-batch-skip {
    opacity: 0.55;
  }
  .bg-move-batch-title {
    font-weight: 600;
    color: #f3f5fa;
    margin-bottom: 2px;
  }
  .bg-move-batch-meta {
    display: flex;
    flex-wrap: wrap;
    gap: 6px 10px;
    align-items: center;
    font-size: 11.5px;
    color: rgba(255, 255, 255, 0.65);
  }
  .bg-move-label {
    color: rgba(255, 255, 255, 0.56);
    font-weight: 500;
  }
  .bg-move-value {
    color: #f3f5fa;
    word-break: break-word;
  }
  .bg-move-mono {
    font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    font-size: 11px;
    color: rgba(255, 255, 255, 0.72);
  }
  .bg-move-warning {
    background: rgba(234, 88, 12, 0.14);
    border: 1px solid rgba(249, 115, 22, 0.55);
    border-radius: 10px;
    padding: 11px 13px;
    margin-bottom: 14px;
    font-size: 12.5px;
    color: #fed7aa;
  }
  .bg-move-warning-title {
    font-weight: 600;
    color: #fb923c;
    margin-bottom: 5px;
  }
  .bg-move-warning ul {
    margin: 6px 0 0 16px;
    padding: 0;
  }
  .bg-move-warning li {
    margin: 3px 0;
    color: #ffedd5;
  }
  .bg-move-note {
    font-size: 12px;
    color: rgba(255, 255, 255, 0.62);
    margin: 0 0 14px;
  }
  .bg-move-footer {
    display: flex;
    align-items: center;
    justify-content: flex-end;
    gap: 10px;
  }
  .bg-move-btn {
    border-radius: 8px;
    font-size: 13px;
    font-weight: 500;
    padding: 8px 15px;
    cursor: pointer;
    display: inline-flex;
    align-items: center;
    gap: 8px;
    transition: background 120ms ease, opacity 120ms ease;
  }
  .bg-move-btn-cancel {
    background: transparent;
    color: rgba(255, 255, 255, 0.85);
    border: 1px solid rgba(255, 255, 255, 0.18);
  }
  .bg-move-btn-cancel:hover:not(:disabled) {
    background: rgba(255, 255, 255, 0.08);
  }
  .bg-move-btn-confirm {
    background: #6366f1;
    color: #ffffff;
    border: 1px solid transparent;
  }
  .bg-move-btn-confirm:hover:not(:disabled) {
    background: #4f46e5;
  }
  .bg-move-btn:disabled {
    opacity: 0.45;
    cursor: not-allowed;
  }
  .bg-move-spinner {
    width: 14px;
    height: 14px;
    border: 2px solid rgba(255, 255, 255, 0.35);
    border-top-color: #ffffff;
    border-radius: 50%;
    animation: bgMoveSpin 0.75s linear infinite;
    display: inline-block;
    flex-shrink: 0;
  }
  .bg-move-toast-container {
    position: fixed;
    bottom: 24px;
    right: 24px;
    z-index: 2147483645;
    display: flex;
    flex-direction: column;
    gap: 10px;
    pointer-events: none;
  }
  .bg-move-toast {
    pointer-events: auto;
    min-width: 280px;
    max-width: 420px;
    background: #1b1d24;
    color: #f3f5fa;
    border: 1px solid rgba(34, 197, 94, 0.45);
    border-left: 4px solid #22c55e;
    border-radius: 10px;
    padding: 12px 15px;
    box-shadow: 0 14px 36px rgba(0, 0, 0, 0.45);
    font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", "Segoe UI", sans-serif;
    font-size: 13px;
    animation: bgMoveSlideUp 180ms ease-out;
  }
  .bg-move-toast.bg-move-toast-error {
    border-color: rgba(239, 68, 68, 0.5);
    border-left-color: #ef4444;
  }
  .bg-move-toast-title {
    font-weight: 600;
    margin-bottom: 2px;
  }
  .bg-move-toast-body {
    color: rgba(255, 255, 255, 0.75);
    font-size: 12.5px;
  }
  .bg-move-modal-list {
    display: flex;
    flex-direction: column;
    gap: 8px;
    margin-top: 8px;
  }
  .bg-move-modal-btn {
    display: flex;
    align-items: center;
    justify-content: space-between;
    width: 100%;
    padding: 10px 12px;
    border-radius: 8px;
    border: 1px solid rgba(255, 255, 255, 0.12);
    background: rgba(255, 255, 255, 0.04);
    color: inherit;
    font-size: 13px;
    cursor: pointer;
    text-align: left;
  }
  .bg-move-modal-btn:hover {
    background: rgba(99, 102, 241, 0.18);
    border-color: rgba(99, 102, 241, 0.55);
  }
  .bg-move-history-banner {
    margin: 10px auto 8px;
    width: fit-content;
    max-width: min(760px, calc(100% - 32px));
    padding: 6px 14px;
    border-radius: 999px;
    background: rgba(99, 102, 241, 0.1);
    border: 1px solid rgba(99, 102, 241, 0.28);
    color: rgba(226, 232, 240, 0.9);
    font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", "Segoe UI", sans-serif;
    font-size: 12px;
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 5px;
    align-self: center;
    position: relative;
    z-index: 2;
  }
  .bg-move-history-banner:last-child {
    margin-bottom: 56px;
  }
  .bg-move-history-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    flex-wrap: wrap;
  }
  .bg-move-history-toggle {
    background: transparent;
    border: none;
    color: #a5b4fc;
    font-size: 11.5px;
    cursor: pointer;
    padding: 0;
  }
  .bg-move-history-toggle:hover {
    text-decoration: underline;
  }
  .bg-move-history-older {
    border-top: 1px solid rgba(255, 255, 255, 0.08);
    padding-top: 5px;
    display: flex;
    flex-direction: column;
    gap: 3px;
    color: rgba(226, 232, 240, 0.65);
    font-size: 11.5px;
  }
  .bg-move-settings-status {
    display: inline-block;
    width: fit-content;
    margin-top: 6px;
    padding: 3px 8px;
    border-radius: 6px;
    font-size: 11.5px;
    line-height: 1.3;
  }
  .bg-move-settings-status.is-ok {
    background: rgba(34, 197, 94, 0.12);
    border: 1px solid rgba(34, 197, 94, 0.4);
    color: #bbf7d0;
  }
  .bg-move-settings-status.is-down {
    background: rgba(239, 68, 68, 0.14);
    border: 1px solid rgba(239, 68, 68, 0.5);
    color: #fecaca;
  }
  @keyframes bgMoveSpin {
    to { transform: rotate(360deg); }
  }
  @keyframes bgMoveFadeIn {
    from { opacity: 0; }
    to { opacity: 1; }
  }
  @keyframes bgMoveSlideUp {
    from { opacity: 0; transform: translateY(10px); }
    to { opacity: 1; transform: translateY(0); }
  }
`);

/** @type {Array<{id: string, name: string, folderUri: string}>} */
let cachedProjects = [];
/** @type {Array<{id: string, title: string}> | null} */
let draggedConvs = null;
/** @type {HTMLElement | null} */
let activeDialogOverlay = null;
let activeMoveInProgress = false;

/** @type {Map<string, {id: string, title: string}>} */
const selectedConvs = new Map();
/** @type {string | null} */
let lastSelectedRowId = null;
/** @type {HTMLElement | null} */
let selectionBarEl = null;
let lastBridgeWarnAt = 0;

function warnBridgeUnreachable() {
  const now = Date.now();
  if (now - lastBridgeWarnAt < 15000) return;
  lastBridgeWarnAt = now;
  showTemporaryToast(
    "Move bridge not running",
    `Could not reach ${getBridgeUrl()}. Start scripts/move_bridge.py (or its scheduled task) and try again.`,
    "error",
    6000
  );
}

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function formatMoveTime(isoStr) {
  try {
    const d = new Date(isoStr);
    return d.toLocaleString(undefined, {
      day: "numeric",
      month: "short",
      hour: "2-digit",
      minute: "2-digit"
    });
  } catch {
    return isoStr || "";
  }
}

function getRowTitle(row) {
  return (
    row.querySelector("a[aria-label]")?.getAttribute("aria-label") ||
    row.textContent?.trim() ||
    "Conversation"
  );
}

function syncSelectionVisuals() {
  document.querySelectorAll('[data-testid="conversation-row-sidebar"]').forEach((row) => {
    const cid = row.getAttribute("data-cascade-id");
    if (cid && selectedConvs.has(cid)) {
      row.setAttribute("data-bg-move-selected", "true");
    } else {
      row.removeAttribute("data-bg-move-selected");
    }
  });

  if (selectedConvs.size === 0) {
    if (selectionBarEl) {
      selectionBarEl.remove();
      selectionBarEl = null;
    }
    return;
  }

  if (!selectionBarEl) {
    selectionBarEl = document.createElement("div");
    selectionBarEl.className = "bg-move-selection-bar";
    document.body.appendChild(selectionBarEl);
  }
  const n = selectedConvs.size;
  selectionBarEl.innerHTML = `
    <span class="bg-move-selection-count">${n} selected</span>
    <span style="opacity:0.65;">Drag to a project or</span>
    <button type="button" class="bg-move-pill-btn bg-move-pill-primary" data-sel="move">Move…</button>
    <button type="button" class="bg-move-pill-btn bg-move-pill-ghost" data-sel="clear">Clear</button>
  `;
  selectionBarEl.querySelector('[data-sel="move"]').addEventListener("click", () => {
    openMovePickerModal(Array.from(selectedConvs.values()));
  });
  selectionBarEl.querySelector('[data-sel="clear"]').addEventListener("click", () => {
    clearSelection();
  });
}

function clearSelection() {
  selectedConvs.clear();
  lastSelectedRowId = null;
  syncSelectionVisuals();
}

function showTemporaryToast(title, body, kind = "success", durationMs = 4500) {
  let container = document.querySelector(".bg-move-toast-container");
  if (!container) {
    container = document.createElement("div");
    container.className = "bg-move-toast-container";
    document.body.appendChild(container);
  }
  const toast = document.createElement("div");
  toast.className = `bg-move-toast${kind === "error" ? " bg-move-toast-error" : ""}`;
  toast.innerHTML = `
    <div class="bg-move-toast-title">${escapeHtml(title)}</div>
    <div class="bg-move-toast-body">${escapeHtml(body)}</div>
  `;
  container.appendChild(toast);
  setTimeout(() => {
    toast.style.transition = "opacity 220ms ease, transform 220ms ease";
    toast.style.opacity = "0";
    toast.style.transform = "translateY(8px)";
    setTimeout(() => {
      toast.remove();
      if (container && container.children.length === 0) {
        container.remove();
      }
    }, 240);
  }, durationMs);
}

async function fetchProjects(warnOnFailure = false) {
  try {
    const resp = await fetch(`${getBridgeUrl()}/projects`);
    const data = await resp.json();
    if (data.ok && Array.isArray(data.projects)) {
      const hiddenIds = getHiddenProjectIdSet();
      cachedProjects = hiddenIds.size > 0
        ? data.projects.filter((p) => !hiddenIds.has(p.id))
        : data.projects;
    }
  } catch (err) {
    plugin.log.warn("Could not reach move bridge for projects:", err);
    if (warnOnFailure) warnBridgeUnreachable();
  }
  return cachedProjects;
}

async function fetchConvsInfo(convIds) {
  const resp = await fetch(`${getBridgeUrl()}/conv-info?ids=${encodeURIComponent(convIds.join(","))}`);
  return await resp.json();
}

async function fetchActiveTurns() {
  const resp = await fetch(`${getBridgeUrl()}/check-active`);
  return await resp.json();
}

async function fetchMoveStatus() {
  const resp = await fetch(`${getBridgeUrl()}/move-status`);
  return await resp.json();
}

async function fetchMoveHistory(convId) {
  const resp = await fetch(`${getBridgeUrl()}/move-history?id=${encodeURIComponent(convId)}`);
  return await resp.json();
}

/**
 * @param {Array<{id: string, title: string}>} convList
 * @param {{id: string, name: string}} targetProject
 * @param {{autoConfirmIfIdle?: boolean}} [options]
 */
async function openConfirmationDialog(convList, targetProject, options = {}) {
  if (!Array.isArray(convList) || convList.length === 0) return;
  if (activeDialogOverlay || activeMoveInProgress) return;

  const autoConfirmIfIdle = Boolean(options.autoConfirmIfIdle);
  const waitForIdle = settings.activeTurnBehavior === "wait";
  const isBatch = convList.length > 1;
  const convIds = convList.map((c) => c.id);

  let isLocked = false;
  let pollActiveTimer = null;
  let pollMoveTimer = null;

  const backdrop = document.createElement("div");
  backdrop.className = "bg-move-backdrop";
  activeDialogOverlay = backdrop;

  const dialog = document.createElement("div");
  dialog.className = "bg-move-dialog";
  dialog.setAttribute("role", "dialog");
  dialog.setAttribute("aria-modal", "true");
  backdrop.appendChild(dialog);
  dialog.addEventListener("click", (e) => e.stopPropagation());

  function cleanupAndClose() {
    if (isLocked) return;
    if (pollActiveTimer) clearInterval(pollActiveTimer);
    if (pollMoveTimer) clearInterval(pollMoveTimer);
    document.removeEventListener("keydown", onKeyDown, true);
    window.removeEventListener("pointerdown", blockAllWhileLocked, true);
    window.removeEventListener("mousedown", blockAllWhileLocked, true);
    window.removeEventListener("click", blockAllWhileLocked, true);
    window.removeEventListener("contextmenu", blockAllWhileLocked, true);
    backdrop.remove();
    activeDialogOverlay = null;
  }

  function forceCloseAfterMove() {
    isLocked = false;
    activeMoveInProgress = false;
    if (pollActiveTimer) clearInterval(pollActiveTimer);
    if (pollMoveTimer) clearInterval(pollMoveTimer);
    document.removeEventListener("keydown", onKeyDown, true);
    window.removeEventListener("pointerdown", blockAllWhileLocked, true);
    window.removeEventListener("mousedown", blockAllWhileLocked, true);
    window.removeEventListener("click", blockAllWhileLocked, true);
    window.removeEventListener("contextmenu", blockAllWhileLocked, true);
    backdrop.remove();
    activeDialogOverlay = null;
  }

  function blockAllWhileLocked(e) {
    if (!isLocked) return;
    e.preventDefault();
    e.stopPropagation();
    e.stopImmediatePropagation();
  }

  function onKeyDown(e) {
    if (e.key === "Escape" && !isLocked) {
      e.preventDefault();
      e.stopPropagation();
      cleanupAndClose();
    } else if (isLocked) {
      e.preventDefault();
      e.stopPropagation();
      e.stopImmediatePropagation();
    }
  }

  backdrop.addEventListener("click", (e) => {
    if (isLocked) {
      e.preventDefault();
      e.stopPropagation();
      return;
    }
    cleanupAndClose();
  });
  document.addEventListener("keydown", onKeyDown, true);
  window.addEventListener("pointerdown", blockAllWhileLocked, true);
  window.addEventListener("mousedown", blockAllWhileLocked, true);
  window.addEventListener("click", blockAllWhileLocked, true);
  window.addEventListener("contextmenu", blockAllWhileLocked, true);

  dialog.innerHTML = `
    <div class="bg-move-header">
      <h3 class="bg-move-title">${isBatch ? `Confirm Moving ${convList.length} Conversations` : "Confirm Conversation Move"}</h3>
      <button type="button" class="bg-move-close" aria-label="Close" title="Close">&times;</button>
    </div>
    <div data-slot="summary"></div>
    <div data-slot="warning"></div>
    <p class="bg-move-note" data-slot="note">
      Moving ${isBatch ? "these conversations" : "this conversation"} will briefly refresh the background server (~3 seconds) while keeping Antigravity open.
    </p>
    <div class="bg-move-footer">
      <button type="button" class="bg-move-btn bg-move-btn-cancel" data-action="cancel">Cancel</button>
      <button type="button" class="bg-move-btn bg-move-btn-confirm" data-action="confirm" disabled>Checking…</button>
    </div>
  `;

  document.body.appendChild(backdrop);

  const closeBtn = dialog.querySelector(".bg-move-close");
  const cancelBtn = dialog.querySelector('[data-action="cancel"]');
  const confirmBtn = dialog.querySelector('[data-action="confirm"]');
  const summarySlot = dialog.querySelector('[data-slot="summary"]');
  const warningSlot = dialog.querySelector('[data-slot="warning"]');
  const noteSlot = dialog.querySelector('[data-slot="note"]');

  closeBtn.addEventListener("click", cleanupAndClose);
  cancelBtn.addEventListener("click", cleanupAndClose);

  let movableIds = [...convIds];
  let resolvedItems = convList.map((c) => ({
    id: c.id,
    title: c.title,
    project_id: "",
    project_name: "Checking…"
  }));

  function renderSummary() {
    if (!isBatch) {
      const item = resolvedItems[0];
      summarySlot.innerHTML = `
        <div class="bg-move-details">
          <div class="bg-move-label">Conversation</div>
          <div class="bg-move-value">${escapeHtml(item.title)}</div>
          <div class="bg-move-label">ID</div>
          <div class="bg-move-value bg-move-mono">${escapeHtml(item.id)}</div>
          <div class="bg-move-label">Source project</div>
          <div class="bg-move-value">${escapeHtml(item.project_name)}</div>
          <div class="bg-move-label">Destination</div>
          <div class="bg-move-value">${escapeHtml(targetProject.name)}</div>
        </div>
      `;
    } else {
      const rowsHtml = resolvedItems
        .map((item) => {
          const alreadyThere = (item.project_id || "outside-of-project") === targetProject.id;
          return `
            <div class="bg-move-batch-row${alreadyThere ? " bg-move-batch-skip" : ""}">
              <div class="bg-move-batch-title">${escapeHtml(item.title)}</div>
              <div class="bg-move-batch-meta">
                <span>${escapeHtml(item.project_name)} → <strong>${escapeHtml(targetProject.name)}</strong>${alreadyThere ? " (already there — will skip)" : ""}</span>
                <span class="bg-move-mono">${escapeHtml(item.id)}</span>
              </div>
            </div>
          `;
        })
        .join("");
      summarySlot.innerHTML = `<div class="bg-move-batch-list">${rowsHtml}</div>`;
    }
  }

  renderSummary();

  async function refreshState() {
    if (isLocked || !activeDialogOverlay) return;
    try {
      const [infoRes, active] = await Promise.all([
        fetchConvsInfo(convIds),
        fetchActiveTurns()
      ]);

      // Abort if Confirm was clicked while this fetch was in flight to avoid overwriting the spinner.
      if (isLocked || !activeDialogOverlay) return;

      if (infoRes && infoRes.ok && Array.isArray(infoRes.conversations)) {
        const byId = new Map(infoRes.conversations.map((x) => [x.id, x]));
        resolvedItems = convList.map((c) => {
          const hit = byId.get(c.id);
          return {
            id: c.id,
            title: hit?.title || c.title,
            project_id: hit?.project_id || "outside-of-project",
            project_name: hit?.project_name || "No Project"
          };
        });
        movableIds = resolvedItems
          .filter((item) => (item.project_id || "outside-of-project") !== targetProject.id)
          .map((item) => item.id);
        renderSummary();
      }

      if (movableIds.length === 0) {
        warningSlot.innerHTML = `
          <div class="bg-move-warning">
            <div class="bg-move-warning-title">Already in ${escapeHtml(targetProject.name)}</div>
            <div>${isBatch ? "All selected conversations are" : "This conversation is"} already in ${escapeHtml(targetProject.name)}.</div>
          </div>
        `;
        confirmBtn.disabled = true;
        confirmBtn.textContent = "Confirm Move";
        return;
      }

      const blocking = (active && active.ok && Array.isArray(active.active_conversations))
        ? active.active_conversations
        : [];

      if (blocking.length > 0 && !waitForIdle) {
        const itemsHtml = blocking
          .map((c) => `<li><strong>${escapeHtml(c.title)}</strong> — ${escapeHtml(c.reason || "Active turn in progress")}</li>`)
          .join("");
        warningSlot.innerHTML = `
          <div class="bg-move-warning">
            <div class="bg-move-warning-title">Cannot confirm move right now</div>
            <div>One or more conversations currently have active turns or background tasks running. Wait for them to finish or stop them first:</div>
            <ul>${itemsHtml}</ul>
          </div>
        `;
        confirmBtn.disabled = true;
        confirmBtn.textContent = isBatch ? `Confirm Move (${movableIds.length})` : "Confirm Move";
      } else if (blocking.length > 0 && waitForIdle) {
        const itemsHtml = blocking
          .map((c) => `<li><strong>${escapeHtml(c.title)}</strong> — ${escapeHtml(c.reason || "Active turn in progress")}</li>`)
          .join("");
        warningSlot.innerHTML = `
          <div class="bg-move-warning">
            <div class="bg-move-warning-title">Active turns running — will queue until idle</div>
            <div>This move will wait for the following active turns or background tasks to finish before applying:</div>
            <ul>${itemsHtml}</ul>
          </div>
        `;
        confirmBtn.disabled = false;
        confirmBtn.textContent = isBatch ? `Queue Move (${movableIds.length})` : "Queue Move";
      } else {
        warningSlot.innerHTML = "";
        confirmBtn.disabled = false;
        confirmBtn.textContent = isBatch ? `Confirm Move (${movableIds.length})` : "Confirm Move";
        if (autoConfirmIfIdle && !isBatch) {
          confirmBtn.click();
        }
      }
    } catch {
      if (isLocked || !activeDialogOverlay) return;
      warningSlot.innerHTML = `
        <div class="bg-move-warning">
          <div class="bg-move-warning-title">Move helper not reachable</div>
          <div>Could not contact the local Move Conversation bridge on ${escapeHtml(getBridgeUrl())}. Make sure the bridge is running and try again.</div>
        </div>
      `;
      confirmBtn.disabled = true;
      confirmBtn.textContent = "Confirm Move";
    }
  }

  await refreshState();
  pollActiveTimer = setInterval(refreshState, 2000);

  confirmBtn.addEventListener("click", async () => {
    if (isLocked || confirmBtn.disabled || movableIds.length === 0) return;

    isLocked = true;
    activeMoveInProgress = true;
    if (pollActiveTimer) clearInterval(pollActiveTimer);

    backdrop.classList.add("bg-move-locked");
    closeBtn.disabled = true;
    closeBtn.classList.add("bg-move-hidden");
    cancelBtn.disabled = true;
    cancelBtn.style.display = "none";
    confirmBtn.disabled = true;
    confirmBtn.innerHTML = `<span class="bg-move-spinner"></span><span>Moving & restarting server…</span>`;
    noteSlot.textContent = "Please wait—updating conversation records and restarting the background server. Do not close Antigravity.";

    try {
      const resp = await fetch(`${getBridgeUrl()}/move`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          convIds: movableIds,
          target: targetProject.id,
          waitForIdle,
          maxBackups: getMaxBackupsSetting(),
          desktopNotifications: Boolean(settings.desktopNotifications)
        })
      });
      const data = await resp.json();

      if (!data.ok) {
        forceCloseAfterMove();
        showTemporaryToast(
          "Move could not start",
          data.error || "An active conversation blocked the move.",
          "error",
          5500
        );
        return;
      }

      let startedAt = Date.now();
      const maxWaitMs = 35000;

      pollMoveTimer = setInterval(async () => {
        try {
          const st = await fetchMoveStatus();
          if (st.message) noteSlot.textContent = st.message;
          if (st.state === "waiting") {
            startedAt = Date.now();
            return;
          }
          if (st.state === "done") {
            forceCloseAfterMove();
            clearSelection();
            const movedCount = st.moved_count || movableIds.length;
            const toastBody = movedCount === 1
              ? `"${resolvedItems.find((x) => x.id === movableIds[0])?.title || "Conversation"}" is now in ${targetProject.name}.`
              : `${movedCount} conversations moved to ${targetProject.name}.`;
            showTemporaryToast("Conversation move complete", toastBody, "success", 4500);
            setTimeout(() => refreshCurrentChatBanner(true), 700);
            return;
          }
          if (st.state === "error" || st.state === "blocked") {
            forceCloseAfterMove();
            showTemporaryToast(
              "Move did not complete",
              st.error || st.message || "Please try again.",
              "error",
              6000
            );
            return;
          }
        } catch {}

        if (Date.now() - startedAt > maxWaitMs) {
          forceCloseAfterMove();
          showTemporaryToast(
            "Background server refresh timed out",
            "Check your sidebar—if needed, reopen Antigravity to refresh.",
            "error",
            6000
          );
        }
      }, 450);
    } catch {
      forceCloseAfterMove();
      showTemporaryToast(
        "Move failed",
        "Could not communicate with the local move bridge.",
        "error",
        5500
      );
    }
  });
}

function openMovePickerModal(convList) {
  if (!Array.isArray(convList) || convList.length === 0) return;
  if (activeDialogOverlay || activeMoveInProgress) return;
  const heading = convList.length === 1
    ? `Move "${convList[0].title}"`
    : `Move ${convList.length} Selected Conversations`;

  fetchProjects().then((projects) => {
    plugin.ui.modal({
      title: heading,
      description: "Choose a destination project (or No Project):",
      width: 380,
      render(body, close) {
        if (!projects || projects.length === 0) {
          const empty = plugin.ui.element("p", { class: "bg-move-note" }, [
            "Could not load projects. Make sure the local move bridge is running on 127.0.0.1:47821."
          ]);
          body.appendChild(empty);
          return;
        }
        const list = plugin.ui.element("div", { class: "bg-move-modal-list" });
        for (const proj of projects) {
          const btn = plugin.ui.element("button", {
            class: "bg-move-modal-btn",
            onClick() {
              close();
              openConfirmationDialog(convList, proj, {
                autoConfirmIfIdle: !settings.confirmSingleMove && convList.length === 1
              });
            }
          }, [proj.name]);
          list.appendChild(btn);
        }
        body.appendChild(list);
      }
    });
  });
}

// Sidebar rows: drag-and-drop & selection state
plugin.dom.observe('[data-testid="conversation-row-sidebar"]', (row) => {
  const cascadeId = row.getAttribute("data-cascade-id");
  if (!cascadeId) return;

  if (selectedConvs.has(cascadeId)) {
    row.setAttribute("data-bg-move-selected", "true");
  }

  if (row.dataset.bgMoveBound) return;
  row.dataset.bgMoveBound = "1";
  row.setAttribute("draggable", "true");

  row.addEventListener("dragstart", (e) => {
    if (activeDialogOverlay || activeMoveInProgress) {
      e.preventDefault();
      return;
    }
    // Refresh projects so newly created ones work as drop targets immediately
    fetchProjects(cachedProjects.length === 0);
    const thisConv = { id: cascadeId, title: getRowTitle(row) };
    if (selectedConvs.has(cascadeId) && selectedConvs.size > 1) {
      draggedConvs = Array.from(selectedConvs.values());
    } else {
      draggedConvs = [thisConv];
    }

    row.classList.add("bg-move-dragging");
    try {
      e.dataTransfer?.setData(DRAG_MIME, JSON.stringify(draggedConvs));
      if (e.dataTransfer) {
        e.dataTransfer.effectAllowed = "move";
        if (draggedConvs.length > 1) {
          const ghost = document.createElement("div");
          ghost.className = "bg-move-drag-ghost";
          ghost.textContent = `Moving ${draggedConvs.length} conversations`;
          document.body.appendChild(ghost);
          e.dataTransfer.setDragImage(ghost, 14, 14);
          setTimeout(() => ghost.remove(), 0);
        }
      }
    } catch {}
  });

  row.addEventListener("dragend", () => {
    row.classList.remove("bg-move-dragging");
    document.querySelectorAll(".bg-move-drop-active").forEach((el) => {
      el.classList.remove("bg-move-drop-active");
    });
    setTimeout(() => {
      draggedConvs = null;
    }, 50);
  });
});

// Capture-phase interception prevents React/<a> navigation during Cmd/Ctrl/Shift multi-select.
function findSidebarRowFromEvent(e) {
  const target = e.target;
  if (!target || typeof target.closest !== "function") return null;
  return target.closest('[data-testid="conversation-row-sidebar"]');
}

function handleModifierPointerEvent(e) {
  if (activeDialogOverlay || activeMoveInProgress) return;
  if (!(e.metaKey || e.ctrlKey || e.shiftKey)) return;
  if (e.button !== 0) return;
  const row = findSidebarRowFromEvent(e);
  if (!row) return;
  e.preventDefault();
  e.stopPropagation();
  e.stopImmediatePropagation();
}

function handleWindowClickCapture(e) {
  if (activeDialogOverlay || activeMoveInProgress) return;
  const row = findSidebarRowFromEvent(e);
  if (!row) return;
  const cascadeId = row.getAttribute("data-cascade-id");
  if (!cascadeId) return;

  if (e.metaKey || e.ctrlKey) {
    e.preventDefault();
    e.stopPropagation();
    e.stopImmediatePropagation();
    if (selectedConvs.has(cascadeId)) {
      selectedConvs.delete(cascadeId);
    } else {
      selectedConvs.set(cascadeId, { id: cascadeId, title: getRowTitle(row) });
    }
    lastSelectedRowId = cascadeId;
    syncSelectionVisuals();
    return;
  }

  if (e.shiftKey) {
    e.preventDefault();
    e.stopPropagation();
    e.stopImmediatePropagation();
    const anchorId = lastSelectedRowId || getCurrentOpenConvId();
    const allRows = Array.from(document.querySelectorAll('[data-testid="conversation-row-sidebar"]'));
    const idxB = allRows.findIndex((r) => r.getAttribute("data-cascade-id") === cascadeId);
    const idxA = anchorId
      ? allRows.findIndex((r) => r.getAttribute("data-cascade-id") === anchorId)
      : idxB;
    if (idxB !== -1) {
      const startIdx = idxA !== -1 ? Math.min(idxA, idxB) : idxB;
      const endIdx = idxA !== -1 ? Math.max(idxA, idxB) : idxB;
      for (let i = startIdx; i <= endIdx; i += 1) {
        const r = allRows[i];
        const id = r.getAttribute("data-cascade-id");
        if (id) selectedConvs.set(id, { id, title: getRowTitle(r) });
      }
      lastSelectedRowId = cascadeId;
      syncSelectionVisuals();
    }
    return;
  }

  // Plain click clears multi-selection and falls through to normal navigation
  if (selectedConvs.size > 0) {
    clearSelection();
  }
  lastSelectedRowId = cascadeId;
}

window.addEventListener("pointerdown", handleModifierPointerEvent, true);
window.addEventListener("mousedown", handleModifierPointerEvent, true);
window.addEventListener("pointerup", handleModifierPointerEvent, true);
window.addEventListener("mouseup", handleModifierPointerEvent, true);
window.addEventListener("auxclick", handleModifierPointerEvent, true);
window.addEventListener("click", handleWindowClickCapture, true);

// Drop targets: hover highlights; drop opens confirmation
function matchDropTarget(el) {
  if (!el || !cachedProjects.length) return null;
  const text = (el.textContent || "").trim();
  if (!text || text.length > 60) return null;
  const lower = text.toLowerCase();
  if (lower === "conversations" || lower === "no project" || lower === "outside of project" || lower === "all conversations") {
    return cachedProjects.find((p) => p.id === "outside-of-project") || null;
  }
  return cachedProjects.find((p) => p.name.toLowerCase() === lower) || null;
}

const onDragOverDoc = (e) => {
  if (!draggedConvs || activeDialogOverlay || activeMoveInProgress) return;
  const candidate = e.target?.closest?.("button, a, [role='button'], [data-testid*='project'], [data-testid*='section'], summary, h2, h3, div");
  const proj = matchDropTarget(candidate);
  if (proj) {
    e.preventDefault();
    e.stopPropagation();
    if (e.dataTransfer) e.dataTransfer.dropEffect = "move";
    document.querySelectorAll(".bg-move-drop-active").forEach((el) => {
      if (el !== candidate) el.classList.remove("bg-move-drop-active");
    });
    candidate.classList.add("bg-move-drop-active");
  }
};

const onDropDoc = (e) => {
  if (!draggedConvs || activeDialogOverlay || activeMoveInProgress) return;
  const candidate = e.target?.closest?.("button, a, [role='button'], [data-testid*='project'], [data-testid*='section'], summary, h2, h3, div");
  const proj = matchDropTarget(candidate);
  document.querySelectorAll(".bg-move-drop-active").forEach((el) => {
    el.classList.remove("bg-move-drop-active");
  });
  if (proj) {
    e.preventDefault();
    e.stopPropagation();
    const batch = draggedConvs.map((c) => ({ ...c }));
    draggedConvs = null;
    openConfirmationDialog(batch, proj, {
      autoConfirmIfIdle: !settings.confirmSingleMove && batch.length === 1
    });
  }
};

const onGlobalKeyDown = (e) => {
  if (e.key === "Escape" && !activeDialogOverlay && !activeMoveInProgress && selectedConvs.size > 0) {
    clearSelection();
  }
};

document.addEventListener("dragover", onDragOverDoc, true);
document.addEventListener("drop", onDropDoc, true);
document.addEventListener("keydown", onGlobalKeyDown, false);

plugin.ui.contextMenu((menu) => {
  if (activeMoveInProgress) return;
  const row = menu.trigger?.closest?.('[data-testid="conversation-row-sidebar"]');
  const cascadeId = row?.getAttribute("data-cascade-id");
  if (!cascadeId) return;
  const useBatch = selectedConvs.has(cascadeId) && selectedConvs.size > 1;
  const targets = useBatch
    ? Array.from(selectedConvs.values())
    : [{ id: cascadeId, title: getRowTitle(row) }];

  return [
    {
      label: useBatch ? `Move ${targets.length} Selected to Project…` : "Move to Project…",
      onSelect() {
        menu.close();
        openMovePickerModal(targets);
      }
    }
  ];
});

let lastBannerConvId = null;

function getCurrentOpenConvId() {
  const view = document.querySelector('[data-testid="conversation-view"]');
  const attrId = view?.getAttribute("data-cascade-id");
  if (attrId && attrId !== "conversation") return attrId;
  const m = window.location?.pathname?.match(/\/c\/([a-f0-9-]+)/i);
  return m ? m[1] : null;
}

function getReactFiberForNode(node) {
  if (!node) return null;
  const keys = Object.keys(node);
  const key = keys.find((k) => k.startsWith("__reactFiber"));
  return key ? node[key] : null;
}

function extractMaxStepIndex(el) {
  let fiber = getReactFiberForNode(el);
  for (let depth = 0; fiber && depth < 30; depth += 1, fiber = fiber.return) {
    const props = fiber.memoizedProps || {};
    if (Number.isSafeInteger(props.stepIndex)) return props.stepIndex;
    const steps = Array.isArray(props.steps)
      ? props.steps
      : Array.isArray(props.container?.steps)
        ? props.container.steps
        : null;
    if (steps && steps.length > 0) {
      const last = steps[steps.length - 1];
      const idx = last?.metadata?.sourceTrajectoryStepInfo?.stepIndex;
      if (Number.isSafeInteger(idx)) return idx;
    }
  }
  return null;
}

/** @returns {{container: Element, insertBeforeNode?: Element, lastAnchor: Element | null}} */
function findMessageFeedContainer(view) {
  const inputBox = view.querySelector('[data-testid="agent-input-box"]');
  const actionBtns = Array.from(
    view.querySelectorAll('button:is([aria-label="Copy"], [aria-label="Copied"], [aria-label="Good response"], [aria-label="Bad response"])')
  ).filter((b) => !inputBox || !inputBox.contains(b));

  const lastAnchor = actionBtns.length > 0
    ? actionBtns[actionBtns.length - 1]
    : view.querySelector('[data-testid="user-input-step"], [role="article"]');

  if (lastAnchor) {
    let cur = lastAnchor.parentElement;
    let bestScroll = null;
    while (cur && cur !== view) {
      const style = window.getComputedStyle(cur);
      const isScrollable = style.overflowY === "auto" || style.overflowY === "scroll" || style.overflowY === "overlay";
      if (isScrollable && (!inputBox || !cur.contains(inputBox))) {
        bestScroll = cur;
        break;
      }
      cur = cur.parentElement;
    }
    if (bestScroll) {
      // Prefer the inner message list wrapper inside the scrollable container
      const innerChildren = Array.from(bestScroll.children).filter(
        (c) => !c.classList.contains("bg-move-history-banner")
      );
      if (innerChildren.length === 1 && innerChildren[0].children.length >= 1) {
        return { container: innerChildren[0], lastAnchor };
      }
      return { container: bestScroll, lastAnchor };
    }
  }

  // Fallback: insert directly above the input box wrapper
  if (inputBox) {
    let inputTop = inputBox;
    while (inputTop.parentElement && inputTop.parentElement !== view) {
      inputTop = inputTop.parentElement;
    }
    if (inputTop.parentElement === view) {
      return { container: view, insertBeforeNode: inputTop, lastAnchor: null };
    }
  }
  return { container: view, lastAnchor: null };
}

function buildMovePill(entry, cid, idx) {
  const pill = document.createElement("div");
  pill.className = "bg-move-history-banner";
  pill.dataset.convId = cid;
  pill.dataset.moveIdx = String(idx);
  pill.innerHTML = `
    <div class="bg-move-history-row">
      <span>⇄ Conversation moved from ${escapeHtml(entry.from_project_name)} to ${escapeHtml(entry.to_project_name)} · ${escapeHtml(formatMoveTime(entry.timestamp))}</span>
    </div>
  `;
  return pill;
}

async function refreshCurrentChatBanner(force = false) {
  const cid = getCurrentOpenConvId();
  const view = document.querySelector('[data-testid="conversation-view"]');
  if (!settings.showTimelineMarkers) {
    if (view) {
      view.querySelectorAll(".bg-move-history-banner").forEach((el) => el.remove());
    }
    return;
  }
  if (!cid || !view) return;
  const existing = view.querySelectorAll(".bg-move-history-banner");
  if (!force && cid === lastBannerConvId && existing.length > 0 && existing[0].dataset.convId === cid) return;

  lastBannerConvId = cid;
  try {
    const data = await fetchMoveHistory(cid);
    view.querySelectorAll(".bg-move-history-banner").forEach((el) => el.remove());
    if (!data.ok || !Array.isArray(data.history) || data.history.length === 0) {
      return;
    }

    const { container, insertBeforeNode } = findMessageFeedContainer(view);
    const turnNodes = Array.from(container.children).filter(
      (c) =>
        !c.classList.contains("bg-move-history-banner") &&
        c !== insertBeforeNode &&
        !c.querySelector?.('[data-testid="agent-input-box"]')
    );

    const turnMeta = turnNodes.map((node) => ({
      node,
      maxStep: extractMaxStepIndex(node)
    }));

    data.history.forEach((entry, idx) => {
      const pill = buildMovePill(entry, cid, idx);
      const targetStep = Number(entry.step_count || 0);

      // Place chronologically after the last turn <= move step_count
      let anchorNode = null;
      if (targetStep > 0 && turnMeta.some((t) => t.maxStep !== null)) {
        for (const t of turnMeta) {
          if (t.maxStep !== null && t.maxStep <= targetStep) {
            anchorNode = t.node;
          }
        }
      }

      if (anchorNode && anchorNode.parentElement === container) {
        anchorNode.insertAdjacentElement("afterend", pill);
      } else if (insertBeforeNode && insertBeforeNode.parentElement === container) {
        container.insertBefore(pill, insertBeforeNode);
      } else {
        container.appendChild(pill);
      }
    });
  } catch {}
}

const bannerPollTimer = setInterval(() => {
  const view = document.querySelector('[data-testid="conversation-view"]');
  if (!settings.showTimelineMarkers) {
    if (view) {
      view.querySelectorAll(".bg-move-history-banner").forEach((el) => el.remove());
    }
    return;
  }
  const cid = getCurrentOpenConvId();
  if (!cid || !view) return;
  const existing = view.querySelector(".bg-move-history-banner");
  if (cid !== lastBannerConvId || (existing && existing.dataset.convId !== cid)) {
    refreshCurrentChatBanner(true);
  }
}, 1200);

plugin.dom.observe('[data-testid="conversation-view"]', () => {
  setTimeout(() => refreshCurrentChatBanner(true), 250);
});

async function updateSettingsBridgeBanner(banner) {
  const url = getBridgeUrl();
  try {
    const resp = await fetch(`${url}/health`);
    const data = await resp.json();
    if (data && data.ok) {
      banner.className = "bg-move-settings-status is-ok";
      banner.textContent = `Move bridge connected (${url}).`;
      return;
    }
  } catch {}
  banner.className = "bg-move-settings-status is-down";
  banner.textContent = `Move bridge not running (${url}). Run scripts/install_bridge_task.ps1 (Windows) or python3 scripts/move_bridge.py.`;
}

plugin.dom.observe("label, span, div", (el) => {
  if (el.children.length > 0 || el.textContent?.trim() !== "Local bridge URL") return;
  let textCol = el.parentElement;
  while (textCol && !textCol.textContent?.includes("Loopback HTTP address")) {
    textCol = textCol.parentElement;
  }
  if (!textCol || textCol.querySelector("input") || textCol.querySelector(".bg-move-settings-status")) return;
  const badge = document.createElement("div");
  badge.className = "bg-move-settings-status";
  badge.textContent = "Checking move bridge…";
  textCol.appendChild(badge);
  updateSettingsBridgeBanner(badge);
});

plugin.onDispose(() => {
  window.removeEventListener("pointerdown", handleModifierPointerEvent, true);
  window.removeEventListener("mousedown", handleModifierPointerEvent, true);
  window.removeEventListener("pointerup", handleModifierPointerEvent, true);
  window.removeEventListener("mouseup", handleModifierPointerEvent, true);
  window.removeEventListener("auxclick", handleModifierPointerEvent, true);
  window.removeEventListener("click", handleWindowClickCapture, true);
  document.removeEventListener("dragover", onDragOverDoc, true);
  document.removeEventListener("drop", onDropDoc, true);
  document.removeEventListener("keydown", onGlobalKeyDown, false);
  clearInterval(bannerPollTimer);
  if (selectionBarEl) {
    selectionBarEl.remove();
    selectionBarEl = null;
  }
  if (activeDialogOverlay) {
    activeDialogOverlay.remove();
    activeDialogOverlay = null;
  }
  document.querySelectorAll("[data-bg-move-selected]").forEach((el) => el.removeAttribute("data-bg-move-selected"));
  document.querySelectorAll(".bg-move-history-banner").forEach((el) => el.remove());
});

fetchProjects(true);
setTimeout(() => refreshCurrentChatBanner(true), 300);
plugin.log.info("Move Conversation (Drag & Drop) v2.1.4 loaded.");
