// Browsing Assistant MV3 Service Worker (background.js)
// Rule: No long-lived global state.
// - authToken lives in chrome.storage.local
// - temporary lastScan lives in chrome.storage.session (RAM-only, cleared on browser close)
// - binary multipart /api/docs/* uploads go directly from Side Panel fetch()

const API_BASE = "http://127.0.0.1:8000";

// Always open Side Panel when clicking the extension toolbar icon.
if (chrome.sidePanel && chrome.sidePanel.setPanelBehavior) {
  chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true }).catch(() => {});
}

async function getStoredToken() {
  const data = await chrome.storage.local.get(["authToken"]);
  return (data.authToken || "").trim();
}

async function apiJson(path, { method = "GET", body = null, auth = true } = {}) {
  const headers = {};
  if (body !== null) {
    headers["Content-Type"] = "application/json";
  }
  if (auth) {
    const token = await getStoredToken();
    if (!token) {
      return {
        ok: false,
        status: 401,
        error: "missing_token",
        detail: "No X-Assistant-Token saved yet. Paste it from the Python terminal into Settings.",
      };
    }
    headers["X-Assistant-Token"] = token;
  }

  try {
    const resp = await fetch(`${API_BASE}${path}`, {
      method,
      headers,
      body: body !== null ? JSON.stringify(body) : undefined,
    });
    let payload = null;
    const contentType = resp.headers.get("content-type") || "";
    if (contentType.includes("application/json")) {
      payload = await resp.json();
    }
    if (!resp.ok) {
      return {
        ok: false,
        status: resp.status,
        error: resp.status === 401 ? "unauthorized" : "http_error",
        detail: (payload && payload.detail) || `Backend returned HTTP ${resp.status}.`,
        data: payload,
      };
    }
    return { ok: true, status: resp.status, data: payload };
  } catch (_err) {
    return {
      ok: false,
      status: 0,
      error: "offline",
      detail: "Local Python backend is not running on http://127.0.0.1:8000.",
    };
  }
}

async function resolveActiveTabId(providedTabId, sender) {
  if (providedTabId !== undefined && providedTabId !== null) return providedTabId;
  if (sender && sender.tab && sender.tab.id !== undefined) return sender.tab.id;
  const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
  return tabs && tabs[0] ? tabs[0].id : undefined;
}

function isRestrictedUrl(url) {
  if (!url) return false; // Never reject undefined tab.url (normal without activeTab/tabs permission).
  return (
    url.startsWith("chrome://") ||
    url.startsWith("chrome-extension://") ||
    url.startsWith("edge://") ||
    url.startsWith("about:") ||
    url.startsWith("devtools://") ||
    url.startsWith("https://chromewebstore.google.com") ||
    url.startsWith("https://chrome.google.com/webstore")
  );
}

async function getTabFrameIds(tabId) {
  if (chrome.webNavigation && chrome.webNavigation.getAllFrames) {
    try {
      const frames = await chrome.webNavigation.getAllFrames({ tabId });
      if (Array.isArray(frames) && frames.length) {
        return frames
          .filter((f) => !isRestrictedUrl(f.url))
          .map((f) => f.frameId);
      }
    } catch (_err) {
      // Fallback to top frame below if getAllFrames fails.
    }
  }
  return [0];
}

async function collectAllFramesMetadata(tabId) {
  const frameIds = await getTabFrameIds(tabId);
  const combined = [];
  let respondedFrames = 0;
  let lastErrorMessage = "";

  for (const frameId of frameIds) {
    try {
      const reply = await chrome.tabs.sendMessage(
        tabId,
        { type: "COLLECT_FRAME_FIELDS" },
        { frameId }
      );
      if (reply && reply.ok && Array.isArray(reply.fields)) {
        respondedFrames += 1;
        for (const f of reply.fields) {
          combined.push({ ...f, frame_id: frameId });
        }
      }
    } catch (err) {
      lastErrorMessage = (err && err.message) || String(err || "");
    }
  }

  if (respondedFrames === 0 && lastErrorMessage) {
    throw new Error(lastErrorMessage);
  }
  return combined;
}

async function applyResultsByFrame(tabId, results) {
  const byFrame = new Map();
  for (const r of results || []) {
    const fid = Number.isInteger(r.frame_id) ? r.frame_id : 0;
    if (!byFrame.has(fid)) byFrame.set(fid, []);
    byFrame.get(fid).push(r);
  }

  let totalFilled = 0;
  let totalSkipped = 0;

  for (const [frameId, frameResults] of byFrame.entries()) {
    try {
      const reply = await chrome.tabs.sendMessage(
        tabId,
        { type: "APPLY_FRAME_RESULTS", results: frameResults },
        { frameId }
      );
      if (reply && reply.ok) {
        totalFilled += reply.filled || 0;
        totalSkipped += reply.skipped || 0;
      }
    } catch (_err) {
      // Frame may have navigated away or restricted messaging.
    }
  }
  return { filled: totalFilled, skipped: totalSkipped };
}

async function undoAllFrames(tabId) {
  const frameIds = await getTabFrameIds(tabId);
  let restored = 0;

  for (const frameId of frameIds) {
    try {
      const reply = await chrome.tabs.sendMessage(
        tabId,
        { type: "UNDO_FRAME_FILL" },
        { frameId }
      );
      if (reply && typeof reply.restored === "number") {
        restored += reply.restored;
      }
    } catch (_err) {
      // Frame may not have content.js or may have navigated away.
    }
  }
  return { restored };
}

// Keep toolbar fallback listener in case setPanelBehavior isn't supported.
chrome.action.onClicked.addListener((tab) => {
  if (tab && tab.id !== undefined) {
    chrome.sidePanel.open({ tabId: tab.id }).catch(() => {});
  }
});

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (!message || !message.type) {
    return false;
  }

  // CRITICAL: Preserve user gesture! Call chrome.sidePanel.open() synchronously
  // BEFORE any await or chrome.storage read.
  if (message.type === "OPEN_SIDE_PANEL") {
    const tabId = message.tabId ?? (sender.tab && sender.tab.id);
    if (tabId === undefined) {
      sendResponse({ ok: false, detail: "No active tab ID available." });
      return false;
    }
    try {
      const openPromise = chrome.sidePanel.open({ tabId });
      if (openPromise && typeof openPromise.then === "function") {
        openPromise
          .then(() => sendResponse({ ok: true }))
          .catch((err) =>
            sendResponse({
              ok: false,
              detail: err && err.message ? err.message : "Side panel could not be opened.",
            })
          );
        return true;
      }
      sendResponse({ ok: true });
    } catch (err) {
      sendResponse({
        ok: false,
        detail: err && err.message ? err.message : "Side panel open failed.",
      });
    }
    return false;
  }

  (async () => {
    switch (message.type) {
      case "GET_HEALTH":
        sendResponse(await apiJson("/api/health", { auth: false }));
        return;

      case "GET_ACTIONS":
        sendResponse(await apiJson("/api/actions", { auth: true }));
        return;

      case "SAVE_TOKEN": {
        const token = (message.token || "").trim();
        await chrome.storage.local.set({ authToken: token });
        sendResponse({ ok: true, hasToken: Boolean(token) });
        return;
      }

      case "GET_TOKEN_STATUS": {
        const token = await getStoredToken();
        sendResponse({ ok: true, hasToken: Boolean(token) });
        return;
      }

      case "GET_SETTINGS":
        sendResponse(await apiJson("/api/settings", { auth: true }));
        return;

      case "SAVE_GEMINI_KEY":
        sendResponse(
          await apiJson("/api/settings/gemini-key", {
            method: "PUT",
            body: { api_key: message.api_key ?? "" },
          })
        );
        return;

      case "GET_PROFILE":
        sendResponse(await apiJson("/api/vault/profile", { auth: true }));
        return;

      case "SAVE_PROFILE":
        sendResponse(
          await apiJson("/api/vault/profile", {
            method: "PUT",
            body: { fields: message.fields || {} },
          })
        );
        return;

      case "DELETE_PROFILE_FIELD":
        sendResponse(
          await apiJson(`/api/vault/profile/${encodeURIComponent(message.field_key || "")}`, {
            method: "DELETE",
          })
        );
        return;

      case "GET_PRESETS":
        sendResponse(await apiJson("/api/presets", { auth: true }));
        return;

      case "CREATE_PRESET":
        sendResponse(
          await apiJson("/api/presets", {
            method: "POST",
            body: message.preset || {},
          })
        );
        return;

      case "UPDATE_PRESET":
        sendResponse(
          await apiJson(`/api/presets/${encodeURIComponent(message.preset_id || "")}`, {
            method: "PUT",
            body: message.preset || {},
          })
        );
        return;

      case "DELETE_PRESET":
        sendResponse(
          await apiJson(`/api/presets/${encodeURIComponent(message.preset_id || "")}`, {
            method: "DELETE",
          })
        );
        return;

      case "RESET_PRESETS":
        sendResponse(await apiJson("/api/presets/reset", { method: "POST", body: {} }));
        return;

      case "EXPLAIN_FIELD":
        sendResponse(
          await apiJson("/api/explainer/explain", {
            method: "POST",
            body: {
              label: message.label || "",
              helper_text: message.helper_text || "",
              use_ai_fallback: Boolean(message.use_ai_fallback),
            },
          })
        );
        return;

      case "RUN_AUTOFILL_SCAN": {
        const tabId = await resolveActiveTabId(message.tabId, sender);
        if (tabId === undefined) {
          sendResponse({ ok: false, detail: "No active tab found." });
          return;
        }
        let fields = [];
        try {
          const tabInfo = await chrome.tabs.get(tabId).catch(() => null);
          if (tabInfo && isRestrictedUrl(tabInfo.url)) {
            sendResponse({
              ok: false,
              detail: "Cannot scan this page (Chrome blocks extensions on chrome://, edge://, about:, or Web Store pages).",
            });
            return;
          }
          fields = await collectAllFramesMetadata(tabId);
        } catch (err) {
          const rawMsg = (err && err.message) ? err.message : String(err || "Unknown scan error.");
          const hint = rawMsg.includes("Receiving end does not exist")
            ? "Content script is not loaded on this tab yet — reload the page (F5) and try again."
            : `Scan failed: ${rawMsg}`;
          sendResponse({ ok: false, detail: hint });
          return;
        }

        if (!fields.length) {
          const empty = {
            timestamp: Date.now(),
            summary: { total: 0, matched: 0, docs_bridge: 0, skipped: 0 },
            applied: { filled: 0, skipped: 0 },
            results: [],
          };
          await chrome.storage.session.set({ lastScan: empty });
          sendResponse({ ok: true, ...empty });
          return;
        }

        const matchResp = await apiJson("/api/autofill/match", {
          method: "POST",
          body: { fields },
        });
        if (!matchResp.ok) {
          sendResponse(matchResp);
          return;
        }

        const results = matchResp.data.results || [];
        const applied = await applyResultsByFrame(tabId, results);

        // Keep metadata snapshot ONLY (no raw page input values) in RAM-only session storage.
        const metaMap = new Map(
          fields.map((f) => [`${f.frame_id}:${f.field_id}`, f])
        );
        const enriched = results.map((r) => {
          const m = metaMap.get(`${r.frame_id}:${r.field_id}`) || {};
          return {
            frame_id: r.frame_id,
            field_id: r.field_id,
            status: r.status,
            matched_key: r.matched_key,
            confidence: r.confidence,
            tier: r.tier,
            skip_reason: r.skip_reason,
            suggested_preset_id: r.suggested_preset_id,
            label: m.label || m.placeholder || m.name || m.id || "Field",
            helper_text: m.helper_text || "",
            type: m.type || "text",
          };
        });

        const payload = {
          timestamp: Date.now(),
          summary: matchResp.data.summary,
          applied,
          results: enriched,
        };
        await chrome.storage.session.set({ lastScan: payload });
        sendResponse({ ok: true, ...payload });
        return;
      }

      case "UNDO_AUTOFILL": {
        const tabId = await resolveActiveTabId(message.tabId, sender);
        if (tabId === undefined) {
          sendResponse({ ok: false, detail: "No active tab found." });
          return;
        }
        try {
          const res = await undoAllFrames(tabId);
          sendResponse({ ok: true, ...res });
        } catch (err) {
          sendResponse({
            ok: false,
            detail: `Undo failed: ${(err && err.message) || "Unknown error."}`,
          });
        }
        return;
      }

      default:
        sendResponse({ ok: false, detail: `Unknown message type: ${message.type}` });
    }
  })();

  return true;
});
