// Browsing Assistant Content Script (content.js)
// - Runs in all frames (all_frames: true).
// - Injects the floating bottom-right Scan button in Shadow DOM ONLY in the top frame.
// - NEVER calls http://127.0.0.1:8000 directly (all calls relay via background.js).
// - Extracts metadata only (never reads entered user values or passwords).

(() => {
  if (window.__BA_INITIALIZED__) {
    return;
  }
  window.__BA_INITIALIZED__ = true;

  // In-memory per-frame maps (cleared on reload/navigation; never written to disk).
  const fieldRegistry = new Map(); // field_id -> Element
  const undoSnapshots = new Map(); // Element -> { type, value, checked, outline, title }
  let fieldCounter = 0;

  // Client-side security skip guard (mirrors backend defense-in-depth).
  // Explicitly ALLOWS address "PIN Code" / "Pincode" / "Postal Code".
  const BLOCKED_TYPES = new Set(["password", "hidden", "submit", "button", "reset", "image"]);
  const BLOCKED_KEYWORDS_RE =
    /\b(otp|one[\s-]*time[\s-]*password|captcha|recaptcha|hcaptcha|security[\s-]*code|verification[\s-]*code|cvv|cvc|atm[\s-]*pin|mpin|tpin|upi[\s-]*pin|security[\s-]*pin|login[\s-]*pin|transaction[\s-]*pin|card[\s-]*pin|password|passcode)\b/i;

  function isVisible(el) {
    if (!el || el.disabled) return false;
    const style = window.getComputedStyle(el);
    if (style.display === "none" || style.visibility === "hidden" || parseFloat(style.opacity) === 0) {
      return false;
    }
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  }

  function cleanText(raw, maxLen = 180) {
    if (!raw) return "";
    return String(raw).replace(/\s+/g, " ").trim().slice(0, maxLen);
  }

  function getAssociatedLabel(el) {
    // 1. Explicit aria-label
    const ariaLabel = el.getAttribute("aria-label");
    if (ariaLabel && ariaLabel.trim()) return cleanText(ariaLabel);

    // 2. aria-labelledby
    const labelledBy = el.getAttribute("aria-labelledby");
    if (labelledBy) {
      const parts = labelledBy
        .split(/\s+/)
        .map((id) => document.getElementById(id))
        .filter(Boolean)
        .map((node) => node.textContent);
      const joined = cleanText(parts.join(" "));
      if (joined) return joined;
    }

    // 3. <label for="id">
    if (el.id) {
      try {
        const lbl = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
        if (lbl && lbl.textContent) return cleanText(lbl.textContent);
      } catch (_err) {
        // Invalid selector fallback
      }
    }

    // 4. Enclosing <label>
    const parentLabel = el.closest("label");
    if (parentLabel && parentLabel.textContent) {
      return cleanText(parentLabel.textContent);
    }

    // 5. Nearby sibling / div-based SPA label fallback
    const prev = el.previousElementSibling;
    if (prev && ["LABEL", "SPAN", "DIV", "P"].includes(prev.tagName)) {
      const txt = cleanText(prev.textContent, 100);
      if (txt) return txt;
    }
    const container = el.closest(".field, .form-group, .form-row, .input-group, div");
    if (container) {
      const lbl = container.querySelector("label, .label, .field-label");
      if (lbl && !lbl.contains(el)) {
        const txt = cleanText(lbl.textContent, 100);
        if (txt) return txt;
      }
    }
    return "";
  }

  function getHelperText(el) {
    const describedBy = el.getAttribute("aria-describedby");
    if (describedBy) {
      const parts = describedBy
        .split(/\s+/)
        .map((id) => document.getElementById(id))
        .filter(Boolean)
        .map((node) => node.textContent);
      const joined = cleanText(parts.join(" "), 200);
      if (joined) return joined;
    }
    const next = el.nextElementSibling;
    if (next && ["SMALL", "SPAN", "DIV", "P"].includes(next.tagName)) {
      return cleanText(next.textContent, 200);
    }
    return "";
  }

  function shouldSkipSecurity(el, label, helper) {
    const type = (el.type || "").toLowerCase();
    if (BLOCKED_TYPES.has(type)) return true;
    const ac = (el.getAttribute("autocomplete") || "").toLowerCase();
    if (ac === "one-time-code" || ac === "current-password" || ac === "new-password") return true;
    const combined = `${label} ${el.name || ""} ${el.id || ""} ${el.placeholder || ""} ${helper}`;
    return BLOCKED_KEYWORDS_RE.test(combined);
  }

  function getSelectOptions(selectEl) {
    return Array.from(selectEl.options || [])
      .filter((opt) => !opt.disabled)
      .slice(0, 100)
      .map((opt) => ({
        value: opt.value,
        label: cleanText(opt.textContent || opt.label || opt.value, 80),
      }));
  }

  function getRadioGroupLabel(radios) {
    const first = radios[0];
    const fieldset = first.closest("fieldset");
    if (fieldset) {
      const legend = fieldset.querySelector("legend");
      if (legend && legend.textContent) return cleanText(legend.textContent, 120);
    }
    const container = first.closest(".field, .form-group, .radio-group, div");
    if (container) {
      const lbl = container.querySelector("label, .label, .group-label");
      if (lbl && !lbl.querySelector('input[type="radio"]')) {
        return cleanText(lbl.textContent, 120);
      }
    }
    return cleanText(first.name || "");
  }

  function collectFields() {
    fieldRegistry.clear();
    const collected = [];
    const seenRadioGroups = new Set();

    // Detect inputs anywhere on the page (works in <div>-based SPA forms without <form>).
    const elements = document.querySelectorAll("input, textarea, select");

    for (const el of elements) {
      // Skip our own Shadow DOM host if ever reached
      if (el.id === "ba-floating-host") continue;
      if (!isVisible(el)) continue;

      const tag = el.tagName.toLowerCase();
      const type = tag === "input" ? (el.type || "text").toLowerCase() : tag;
      if (BLOCKED_TYPES.has(type)) continue;

      // Group radio buttons by name
      if (type === "radio") {
        const groupName = el.name || `unnamed_${fieldCounter}`;
        if (seenRadioGroups.has(groupName)) continue;
        seenRadioGroups.add(groupName);

        const groupRadios = Array.from(
          el.name
            ? document.querySelectorAll(`input[type="radio"][name="${CSS.escape(el.name)}"]`)
            : [el]
        ).filter((r) => isVisible(r));

        const groupLabel = getRadioGroupLabel(groupRadios);
        if (shouldSkipSecurity(el, groupLabel, "")) continue;

        const fieldId = `f_${++fieldCounter}`;
        fieldRegistry.set(fieldId, { kind: "radio_group", elements: groupRadios });

        const options = groupRadios.map((r) => ({
          value: r.value,
          label: cleanText(getAssociatedLabel(r) || r.value, 80),
        }));

        collected.push({
          field_id: fieldId,
          tag: "input",
          type: "radio",
          name: el.name || "",
          id: el.id || "",
          placeholder: "",
          label: groupLabel,
          aria_label: el.getAttribute("aria-label") || "",
          helper_text: "",
          autocomplete: "",
          options,
        });
        continue;
      }

      const label = getAssociatedLabel(el);
      const helper = getHelperText(el);
      if (type !== "file" && shouldSkipSecurity(el, label, helper)) continue;

      const fieldId = `f_${++fieldCounter}`;
      fieldRegistry.set(fieldId, { kind: "element", element: el });

      // METADATA ONLY: never read el.value!
      collected.push({
        field_id: fieldId,
        tag,
        type,
        name: el.name || "",
        id: el.id || "",
        placeholder: el.getAttribute("placeholder") || "",
        label,
        aria_label: el.getAttribute("aria-label") || "",
        helper_text: helper,
        autocomplete: el.getAttribute("autocomplete") || "",
        options: tag === "select" ? getSelectOptions(el) : [],
      });
    }

    return collected;
  }

  function snapshotElement(el) {
    if (!undoSnapshots.has(el)) {
      undoSnapshots.set(el, {
        value: el.value,
        checked: Boolean(el.checked),
        outline: el.style.outline,
        outlineOffset: el.style.outlineOffset,
        title: el.getAttribute("title"),
      });
    }
  }

  function dispatchFieldEvents(el) {
    el.dispatchEvent(new FocusEvent("focus", { bubbles: true }));
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
    el.dispatchEvent(new FocusEvent("blur", { bubbles: true }));
  }

  function setNativeValue(el, value) {
    const tag = el.tagName.toLowerCase();
    let proto = HTMLInputElement.prototype;
    if (tag === "textarea") proto = HTMLTextAreaElement.prototype;
    else if (tag === "select") proto = HTMLSelectElement.prototype;

    const descriptor = Object.getOwnPropertyDescriptor(proto, "value");
    if (descriptor && descriptor.set) {
      descriptor.set.call(el, value);
    } else {
      el.value = value;
    }
    dispatchFieldEvents(el);
  }

  function applyHighlight(el, status, reason) {
    if (status === "filled") {
      el.style.outline = "2px solid #16a34a";
      el.style.outlineOffset = "2px";
      el.setAttribute("title", "Filled by Browsing Assistant — review before submitting");
    } else if (status === "skipped") {
      el.style.outline = "1px dashed #d97706";
      el.style.outlineOffset = "2px";
      el.setAttribute("title", reason || "Skipped — not saved in vault");
    }
  }

  function applyFrameResults(results) {
    let filled = 0;
    let skipped = 0;

    for (const r of results || []) {
      const entry = fieldRegistry.get(r.field_id);
      if (!entry) continue;

      if (r.status === "matched" && r.value !== null && r.value !== undefined) {
        if (entry.kind === "radio_group") {
          for (const radio of entry.elements) {
            snapshotElement(radio);
            if (String(radio.value).toLowerCase() === String(r.value).toLowerCase()) {
              radio.click();
              radio.checked = true;
              dispatchFieldEvents(radio);
              applyHighlight(radio, "filled");
              filled++;
              break;
            }
          }
        } else {
          const el = entry.element;
          const type = (el.type || "").toLowerCase();
          snapshotElement(el);
          if (type === "checkbox") {
            const wantChecked = ["true", "1", "yes", "on"].includes(String(r.value).toLowerCase());
            if (el.checked !== wantChecked) {
              el.click();
              el.checked = wantChecked;
            }
            dispatchFieldEvents(el);
          } else if (type !== "file") {
            setNativeValue(el, String(r.value));
          }
          applyHighlight(el, "filled");
          filled++;
        }
      } else if (r.status === "skipped") {
        const el = entry.kind === "radio_group" ? entry.elements[0] : entry.element;
        if (el) {
          snapshotElement(el);
          applyHighlight(el, "skipped", r.skip_reason);
        }
        skipped++;
      }
    }

    return { ok: true, filled, skipped };
  }

  function undoFill() {
    let restored = 0;
    for (const [el, snap] of undoSnapshots.entries()) {
      try {
        const type = (el.type || "").toLowerCase();
        if (type === "radio" || type === "checkbox") {
          el.checked = snap.checked;
          dispatchFieldEvents(el);
        } else if (type !== "file") {
          setNativeValue(el, snap.value);
        }
        el.style.outline = snap.outline;
        el.style.outlineOffset = snap.outlineOffset;
        if (snap.title === null) el.removeAttribute("title");
        else el.setAttribute("title", snap.title);
        restored++;
      } catch (_err) {
        // Ignore detached DOM nodes
      }
    }
    undoSnapshots.clear();
    return { restored };
  }

  // Expose hooks for chrome.scripting.executeScript from background.js
  window.__BA_COLLECT_FIELDS__ = collectFields;
  window.__BA_UNDO_FILL__ = undoFill;

  chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
    if (!message || !message.type) return false;
    if (message.type === "COLLECT_FRAME_FIELDS") {
      sendResponse({ ok: true, fields: collectFields() });
      return false;
    }
    if (message.type === "APPLY_FRAME_RESULTS") {
      sendResponse(applyFrameResults(message.results));
      return false;
    }
    if (message.type === "UNDO_FRAME_FILL") {
      sendResponse(undoFill());
      return false;
    }
    return false;
  });

  // --- Floating Bottom-Right Scan Button (Top Frame ONLY, Shadow DOM isolated) ---
  if (window.top !== window.self) {
    return;
  }

  function injectFloatingScanUI() {
    if (document.getElementById("ba-floating-host")) return;

    const host = document.createElement("div");
    host.id = "ba-floating-host";
    host.style.position = "fixed";
    host.style.right = "16px";
    host.style.bottom = "16px";
    host.style.zIndex = "2147483647";
    host.style.fontFamily = "system-ui, -apple-system, Segoe UI, sans-serif";

    const shadow = host.attachShadow({ mode: "closed" });
    shadow.innerHTML = `
      <style>
        .wrap { display: flex; flex-direction: column; align-items: flex-end; gap: 6px; }
        .menu {
          display: none;
          min-width: 190px;
          background: #ffffff;
          color: #0f172a;
          border: 1px solid #cbd5e1;
          border-radius: 10px;
          padding: 8px;
          box-shadow: 0 10px 25px rgba(15, 23, 42, 0.18);
          font-size: 13px;
        }
        .menu.open { display: flex; flex-direction: column; gap: 6px; }
        .menu-btn {
          width: 100%;
          border: none;
          border-radius: 7px;
          padding: 8px 10px;
          font-size: 13px;
          font-weight: 600;
          cursor: pointer;
          text-align: left;
          background: #2563eb;
          color: #ffffff;
        }
        .menu-btn:hover { background: #1d4ed8; }
        .menu-btn.secondary {
          background: #f1f5f9;
          color: #334155;
        }
        .menu-btn.secondary:hover { background: #e2e8f0; }
        .status {
          font-size: 11px;
          line-height: 1.35;
          color: #475569;
          padding: 2px 4px;
          max-width: 220px;
        }
        .status.err { color: #b91c1c; }
        .status.ok { color: #15803d; }
        .fab-row { display: flex; align-items: center; gap: 4px; }
        .fab {
          border: none;
          border-radius: 999px;
          background: #2563eb;
          color: #ffffff;
          padding: 9px 14px;
          font-size: 13px;
          font-weight: 600;
          cursor: pointer;
          box-shadow: 0 6px 16px rgba(37, 99, 235, 0.35);
          user-select: none;
        }
        .fab:hover { background: #1d4ed8; }
        .toggle {
          border: 1px solid #cbd5e1;
          border-radius: 999px;
          background: #ffffff;
          color: #475569;
          width: 26px;
          height: 26px;
          font-size: 12px;
          cursor: pointer;
          display: flex;
          align-items: center;
          justify-content: center;
          box-shadow: 0 2px 8px rgba(15, 23, 42, 0.12);
        }
        .collapsed .fab { display: none; }
      </style>
      <div class="wrap" id="wrap">
        <div class="menu" id="menu">
          <div id="actions"></div>
          <button class="menu-btn secondary" id="undoBtn" style="display:none;">Undo Fill</button>
          <div class="status" id="status"></div>
        </div>
        <div class="fab-row">
          <button class="toggle" id="collapseBtn" title="Hide/show Scan button">−</button>
          <button class="fab" id="scanBtn" title="Drag to move, click to Scan">Scan</button>
        </div>
      </div>
    `;

    document.documentElement.appendChild(host);

    const wrap = shadow.getElementById("wrap");
    const menu = shadow.getElementById("menu");
    const actionsEl = shadow.getElementById("actions");
    const undoBtn = shadow.getElementById("undoBtn");
    const statusEl = shadow.getElementById("status");
    const scanBtn = shadow.getElementById("scanBtn");
    const collapseBtn = shadow.getElementById("collapseBtn");

    function setStatus(text, kind = "") {
      statusEl.textContent = text;
      statusEl.className = kind ? `status ${kind}` : "status";
    }

    // Collapsible so it never blocks portal Submit buttons.
    collapseBtn.addEventListener("click", () => {
      const collapsed = wrap.classList.toggle("collapsed");
      collapseBtn.textContent = collapsed ? "+" : "−";
      if (collapsed) menu.classList.remove("open");
    });

    // Simple drag support (distinguish click vs drag).
    let dragging = false;
    let moved = false;
    let startX = 0;
    let startY = 0;
    let startRight = 16;
    let startBottom = 16;

    scanBtn.addEventListener("pointerdown", (e) => {
      dragging = true;
      moved = false;
      startX = e.clientX;
      startY = e.clientY;
      startRight = parseInt(host.style.right, 10) || 16;
      startBottom = parseInt(host.style.bottom, 10) || 16;
      scanBtn.setPointerCapture(e.pointerId);
    });

    scanBtn.addEventListener("pointermove", (e) => {
      if (!dragging) return;
      const dx = e.clientX - startX;
      const dy = e.clientY - startY;
      if (Math.abs(dx) > 4 || Math.abs(dy) > 4) moved = true;
      if (!moved) return;
      const nextRight = Math.max(8, Math.min(window.innerWidth - 90, startRight - dx));
      const nextBottom = Math.max(8, Math.min(window.innerHeight - 50, startBottom - dy));
      host.style.right = `${nextRight}px`;
      host.style.bottom = `${nextBottom}px`;
    });

    scanBtn.addEventListener("pointerup", () => {
      dragging = false;
    });

    // Click Scan -> query /api/actions via background.js (v1 returns only "Autofill").
    scanBtn.addEventListener("click", () => {
      if (moved) return;
      const opening = !menu.classList.contains("open");
      menu.classList.toggle("open", opening);
      if (!opening) return;

      actionsEl.innerHTML = "";
      setStatus("Checking local backend…");

      chrome.runtime.sendMessage({ type: "GET_ACTIONS" }, (resp) => {
        if (chrome.runtime.lastError) {
          setStatus("Extension messaging error.", "err");
          return;
        }
        if (!resp || !resp.ok) {
          const msg =
            resp && resp.error === "missing_token"
              ? "Add your X-Assistant-Token in the Side Panel."
              : resp && resp.error === "unauthorized"
                ? "Invalid token. Re-paste X-Assistant-Token in Side Panel."
                : "Local backend not running on 127.0.0.1:8000.";
          setStatus(msg, "err");
          const openBtn = document.createElement("button");
          openBtn.className = "menu-btn secondary";
          openBtn.textContent = "Open Side Panel";
          openBtn.addEventListener("click", () => {
            chrome.runtime.sendMessage({ type: "OPEN_SIDE_PANEL" });
          });
          actionsEl.appendChild(openBtn);
          return;
        }

        const actions = (resp.data && resp.data.actions) || [];
        setStatus(actions.length ? "Choose an action:" : "No actions registered.");
        for (const action of actions) {
          const btn = document.createElement("button");
          btn.className = "menu-btn";
          btn.textContent = action.label;
          btn.addEventListener("click", () => {
            if (action.id === "autofill") {
              // Preserve user gesture by opening Side Panel immediately.
              chrome.runtime.sendMessage({ type: "OPEN_SIDE_PANEL" });
              setStatus("Scanning page & iframes…");
              chrome.runtime.sendMessage({ type: "RUN_AUTOFILL_SCAN" }, (scanResp) => {
                if (!scanResp || !scanResp.ok) {
                  setStatus((scanResp && scanResp.detail) || "Scan failed.", "err");
                  return;
                }
                const filled = scanResp.applied ? scanResp.applied.filled : 0;
                const skipped = scanResp.applied ? scanResp.applied.skipped : 0;
                const docsCount = scanResp.summary ? scanResp.summary.docs_bridge : 0;
                setStatus(
                  `Filled ${filled}, skipped ${skipped}${docsCount ? `, ${docsCount} upload hint(s)` : ""}.`,
                  "ok"
                );
                undoBtn.style.display = filled > 0 || skipped > 0 ? "block" : "none";
              });
            }
          });
          actionsEl.appendChild(btn);
        }
      });
    });

    undoBtn.addEventListener("click", () => {
      chrome.runtime.sendMessage({ type: "UNDO_AUTOFILL" }, (resp) => {
        if (resp && resp.ok) {
          setStatus(`Restored ${resp.restored} field(s).`);
          undoBtn.style.display = "none";
        }
      });
    });
  }

  injectFloatingScanUI();
})();
