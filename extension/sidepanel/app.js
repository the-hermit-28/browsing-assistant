// Main Side Panel controller & shared safe DOM helpers (app.js)
// Strict MV3 CSP: zero inline scripts, zero innerHTML with untrusted data.

(() => {
  const API_BASE = "http://127.0.0.1:8000";

  // Open Window #3: Adding a future Feature C ("Guide") tab is a single entry here.
  const TAB_CONFIG = [
    { id: "autofill", label: "Autofill", render: window.BA_TabAutofill.render },
    { id: "docs", label: "Docs", render: window.BA_TabDocs.render },
    { id: "vault", label: "Vault", render: window.BA_TabVault.render },
    { id: "settings", label: "Settings", render: window.BA_TabSettings.render },
  ];

  const statusBadge = document.getElementById("statusBadge");
  const statusBanner = document.getElementById("statusBanner");
  const tabBar = document.getElementById("tabBar");
  const tabContent = document.getElementById("tabContent");

  let activeTabId = "autofill";
  let pendingContext = null;

  // Safe DOM element builder (uses textContent only — prevents XSS from webpage labels).
  function el(tag, attrs = {}, ...children) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === null || v === undefined || v === false) continue;
      if (k === "className") {
        node.className = String(v);
      } else if (k.startsWith("on") && typeof v === "function") {
        node.addEventListener(k.slice(2).toLowerCase(), v);
      } else if (k === "checked" || k === "disabled" || k === "selected") {
        node[k] = Boolean(v);
      } else {
        node.setAttribute(k, String(v));
      }
    }
    for (const child of children) {
      if (child === null || child === undefined || child === false) continue;
      if (child instanceof Node) {
        node.appendChild(child);
      } else {
        node.appendChild(document.createTextNode(String(child)));
      }
    }
    return node;
  }

  function sendBg(message) {
    return new Promise((resolve) => {
      chrome.runtime.sendMessage(message, (resp) => {
        if (chrome.runtime.lastError) {
          resolve({ ok: false, status: 0, error: "runtime", detail: chrome.runtime.lastError.message });
          return;
        }
        resolve(resp || { ok: false, status: 0, detail: "No response from background worker." });
      });
    });
  }

  async function getAuthToken() {
    const data = await chrome.storage.local.get(["authToken"]);
    return (data.authToken || "").trim();
  }

  // Direct multipart fetch() from Side Panel -> local Python FastAPI backend.
  // Never routes binary files through chrome.runtime.sendMessage.
  async function directDocsFetch(path, formData) {
    const token = await getAuthToken();
    if (!token) {
      return {
        ok: false,
        status: 401,
        error: "missing_token",
        detail: "No X-Assistant-Token saved. Paste it in Settings first.",
      };
    }

    try {
      const resp = await fetch(`${API_BASE}${path}`, {
        method: "POST",
        headers: { "X-Assistant-Token": token },
        body: formData,
      });

      if (!resp.ok) {
        let detail = `Server returned HTTP ${resp.status}.`;
        try {
          const errJson = await resp.json();
          if (errJson && errJson.detail) detail = errJson.detail;
        } catch (_e) {}
        return {
          ok: false,
          status: resp.status,
          error: resp.status === 401 ? "unauthorized" : "http_error",
          detail,
        };
      }

      const blob = await resp.blob();
      return {
        ok: true,
        status: resp.status,
        blob,
        finalKb: resp.headers.get("X-Final-KB") || "",
        warnings: resp.headers.get("X-Warnings") || "",
        disposition: resp.headers.get("Content-Disposition") || "",
        contentType: resp.headers.get("Content-Type") || "",
      };
    } catch (_err) {
      return {
        ok: false,
        status: 0,
        error: "offline",
        detail: "Local Python backend is not running on http://127.0.0.1:8000.",
      };
    }
  }

  function showBanner(text, kind = "info") {
    if (!text) {
      statusBanner.textContent = "";
      statusBanner.className = "banner banner-hidden";
      return;
    }
    statusBanner.textContent = text;
    statusBanner.className = `banner banner-${kind}`;
  }

  function handleAuthRedirect(resp) {
    if (resp && resp.status === 401) {
      showBanner("Authentication required — please paste your X-Assistant-Token in Settings.", "warn");
      switchTab("settings");
      return true;
    }
    return false;
  }

  async function refreshStatusBadge() {
    const health = await sendBg({ type: "GET_HEALTH" });
    if (!health.ok) {
      statusBadge.textContent = "Offline";
      statusBadge.className = "badge badge-err";
      showBanner(
        "Backend offline (127.0.0.1:8000). Mode 1: run uvicorn main:app --reload. Mode 2: launch Browsing Assistant from Start Menu.",
        "err"
      );
      return false;
    }

    const tok = await sendBg({ type: "GET_TOKEN_STATUS" });
    if (!tok.hasToken) {
      statusBadge.textContent = "Token Needed";
      statusBadge.className = "badge badge-warn";
      showBanner("Backend online. Paste X-Assistant-Token in Settings to unlock Autofill, Vault & Docs.", "warn");
      return true;
    }

    statusBadge.textContent = "Online";
    statusBadge.className = "badge badge-ok";
    showBanner("");
    return true;
  }

  function renderTabBar() {
    tabBar.textContent = "";
    for (const tab of TAB_CONFIG) {
      const btn = el(
        "button",
        {
          className: `tab-btn${tab.id === activeTabId ? " active" : ""}`,
          onClick: () => switchTab(tab.id),
        },
        tab.label
      );
      tabBar.appendChild(btn);
    }
  }

  function switchTab(tabId, context = null) {
    const target = TAB_CONFIG.find((t) => t.id === tabId) || TAB_CONFIG[0];
    activeTabId = target.id;
    pendingContext = context;
    renderTabBar();
    tabContent.textContent = "";
    target.render(tabContent, window.BA_App, pendingContext);
    pendingContext = null;
  }

  window.BA_App = {
    API_BASE,
    el,
    sendBg,
    directDocsFetch,
    showBanner,
    refreshStatusBadge,
    handleAuthRedirect,
    switchTab,
  };

  renderTabBar();
  refreshStatusBadge();
  switchTab("autofill");
})();
