// Autofill Tab (tab_autofill.js)
// Strict CSP & XSS-safe: uses app.el() / textContent only (zero innerHTML).

window.BA_TabAutofill = (() => {
  let activeStorageListener = null;

  function render(container, app) {
    const { el, sendBg, handleAuthRedirect, switchTab } = app;

    if (activeStorageListener) {
      chrome.storage.onChanged.removeListener(activeStorageListener);
      activeStorageListener = null;
    }

    const scanBtn = el("button", { className: "btn btn-grow" }, "Scan Active Page");
    const undoBtn = el("button", { className: "btn btn-secondary" }, "Undo Fill");
    const statusText = el("div", { className: "muted" }, "Click Scan Active Page to detect and match form fields (never auto-submits).");
    const summaryWrap = el("div", { className: "chips" });
    const listWrap = el("div", { className: "card" });

    container.appendChild(
      el(
        "div",
        { className: "card" },
        el("div", { className: "card-title" }, "Smart Form Autofill"),
        el("div", { className: "row" }, scanBtn, undoBtn),
        statusText,
        summaryWrap
      )
    );
    container.appendChild(listWrap);

    function renderScanData(lastScan) {
      summaryWrap.textContent = "";
      listWrap.textContent = "";

      if (!lastScan || !lastScan.summary) {
        listWrap.appendChild(
          el("div", { className: "muted" }, "No scan results yet in this browser session.")
        );
        return;
      }

      const s = lastScan.summary;
      const a = lastScan.applied || { filled: 0, skipped: 0 };
      summaryWrap.appendChild(el("span", { className: "badge badge-ok" }, `Filled: ${a.filled}`));
      summaryWrap.appendChild(el("span", { className: "badge badge-warn" }, `Skipped: ${a.skipped}`));
      summaryWrap.appendChild(el("span", { className: "badge badge-info" }, `Uploads: ${s.docs_bridge || 0}`));

      const results = lastScan.results || [];
      if (!results.length) {
        listWrap.appendChild(el("div", { className: "muted" }, "No fillable fields detected on this page."));
        return;
      }

      // Group results by frame_id
      const byFrame = new Map();
      for (const r of results) {
        const fid = Number.isInteger(r.frame_id) ? r.frame_id : 0;
        if (!byFrame.has(fid)) byFrame.set(fid, []);
        byFrame.get(fid).push(r);
      }

      for (const [frameId, items] of byFrame.entries()) {
        listWrap.appendChild(
          el("div", { className: "section-heading" }, frameId === 0 ? "Main Page" : `Iframe (Frame ${frameId})`)
        );

        for (const r of items) {
          const isMatched = r.status === "matched";
          const isDocs = r.status === "docs_bridge";
          const cardClass = isMatched
            ? "item-card item-matched"
            : isDocs
              ? "item-card item-docs"
              : "item-card item-skipped";

          const badgeText = isMatched
            ? `Filled (${r.confidence}%)`
            : isDocs
              ? "Upload"
              : "Skipped";
          const badgeClass = isMatched
            ? "badge badge-ok"
            : isDocs
              ? "badge badge-info"
              : "badge badge-warn";

          const explainBox = el("div", { className: "explain-box", style: "display:none;" });
          const aiBtn = el(
            "button",
            {
              className: "btn btn-secondary btn-sm",
              style: "display:none;",
            },
            "Explain with AI (label only)"
          );

          async function runExplain(useAi) {
            explainBox.style.display = "block";
            explainBox.textContent = useAi ? "Asking Gemini (scrubbed label only)…" : "Checking offline glossary…";
            const resp = await sendBg({
              type: "EXPLAIN_FIELD",
              label: r.label || "",
              helper_text: r.helper_text || "",
              use_ai_fallback: Boolean(useAi),
            });
            if (handleAuthRedirect(resp)) return;
            if (!resp.ok) {
              explainBox.textContent = resp.detail || "Could not explain field.";
              return;
            }
            const data = resp.data || {};
            const sourceLabel =
              data.source === "local_glossary"
                ? "Offline Glossary"
                : data.source === "gemini_fallback"
                  ? `AI Fallback (${data.model || "Gemini"})`
                  : "Info";
            explainBox.textContent = `[${sourceLabel}] ${data.explanation || ""}`;

            if (data.source === "not_found" && !useAi) {
              aiBtn.style.display = "inline-block";
            } else {
              aiBtn.style.display = "none";
            }
          }

          aiBtn.addEventListener("click", () => runExplain(true));

          const detailText = isMatched
            ? `Matched vault key: ${r.matched_key} (${r.tier})`
            : isDocs
              ? `Suggested preset: ${r.suggested_preset_id || "Custom"}`
              : r.skip_reason || "Left blank for safety";

          const actionsRow = el("div", { className: "row" });
          actionsRow.appendChild(
            el(
              "button",
              { className: "btn btn-secondary btn-sm", onClick: () => runExplain(false) },
              "What is this?"
            )
          );
          actionsRow.appendChild(aiBtn);

          if (isDocs) {
            actionsRow.appendChild(
              el(
                "button",
                {
                  className: "btn btn-sm",
                  onClick: () => switchTab("docs", { presetId: r.suggested_preset_id || "" }),
                },
                "Prepare in Docs →"
              )
            );
          }

          listWrap.appendChild(
            el(
              "div",
              { className: cardClass },
              el(
                "div",
                { className: "item-header" },
                el("div", { className: "item-label" }, r.label || "Field"),
                el("span", { className: badgeClass }, badgeText)
              ),
              el("div", { className: "muted" }, detailText),
              actionsRow,
              explainBox
            )
          );
        }
      }
    }

    scanBtn.addEventListener("click", async () => {
      scanBtn.disabled = true;
      statusText.textContent = "Scanning active page & iframes…";
      const resp = await sendBg({ type: "RUN_AUTOFILL_SCAN" });
      scanBtn.disabled = false;
      if (handleAuthRedirect(resp)) return;
      if (!resp.ok) {
        statusText.textContent = resp.detail || "Scan failed.";
        return;
      }
      statusText.textContent = "Scan complete. Review highlighted fields before submitting.";
      renderScanData(resp);
    });

    undoBtn.addEventListener("click", async () => {
      const resp = await sendBg({ type: "UNDO_AUTOFILL" });
      if (resp.ok) {
        statusText.textContent = `Undo complete — restored ${resp.restored || 0} field(s).`;
      } else {
        statusText.textContent = resp.detail || "Undo failed.";
      }
    });

    // Read RAM-only session storage (cleared on browser close).
    chrome.storage.session.get(["lastScan"], (res) => {
      renderScanData(res.lastScan);
    });

    activeStorageListener = (changes, area) => {
      if (area === "session" && changes.lastScan) {
        renderScanData(changes.lastScan.newValue);
      }
    };
    chrome.storage.onChanged.addListener(activeStorageListener);
  }

  return { render };
})();
