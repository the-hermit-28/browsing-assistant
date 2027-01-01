// Settings Tab (tab_settings.js)
// Manages connection status, X-Assistant-Token (chrome.storage.local),
// and optional Gemini API key (stored in Windows Credential Manager via backend).

window.BA_TabSettings = (() => {
  function render(container, app) {
    const { el, sendBg, refreshStatusBadge } = app;

    const connStatus = el("div", { className: "muted" }, "Checking backend…");
    const tokenStatus = el("div", { className: "muted" });
    const geminiStatus = el("div", { className: "muted" });

    const tokenInput = el("input", {
      type: "password",
      placeholder: "Paste X-Assistant-Token from backend terminal",
      autocomplete: "off",
    });

    const geminiInput = el("input", {
      type: "password",
      placeholder: "Optional Gemini API key",
      autocomplete: "off",
    });

    async function refreshAll() {
      const health = await sendBg({ type: "GET_HEALTH" });
      if (health.ok) {
        connStatus.textContent = `Online — v${health.data.version} (${health.data.mode} mode)`;
      } else {
        connStatus.textContent =
          "Offline. Mode 1 (Dev): run `uvicorn main:app --reload` in backend/. Mode 2: launch Browsing Assistant from Start Menu.";
      }

      const tok = await sendBg({ type: "GET_TOKEN_STATUS" });
      tokenStatus.textContent = tok.hasToken
        ? "Token is saved in chrome.storage.local."
        : "No token saved yet.";

      if (health.ok && tok.hasToken) {
        const settingsResp = await sendBg({ type: "GET_SETTINGS" });
        if (settingsResp.ok && settingsResp.data) {
          geminiStatus.textContent = settingsResp.data.gemini_configured
            ? "Optional Gemini API key is configured in Windows Credential Manager."
            : "Not configured (core autofill & docs work 100% offline).";
        } else if (settingsResp.status === 401) {
          geminiStatus.textContent = "Saved token was rejected (401). Re-paste the token from your terminal.";
        } else {
          geminiStatus.textContent = settingsResp.detail || "Could not read backend settings.";
        }
      } else {
        geminiStatus.textContent = "Connect backend + save token to check Gemini status.";
      }

      await refreshStatusBadge();
    }

    container.appendChild(
      el(
        "div",
        { className: "card" },
        el("div", { className: "card-title" }, "Backend Connection"),
        connStatus,
        el(
          "div",
          { className: "row" },
          el(
            "button",
            { className: "btn btn-secondary btn-sm", onClick: refreshAll },
            "Test Connection"
          )
        )
      )
    );

    container.appendChild(
      el(
        "div",
        { className: "card" },
        el("div", { className: "card-title" }, "Local Auth Token (X-Assistant-Token)"),
        el(
          "div",
          { className: "muted" },
          "Protects localhost endpoints from unauthorized scripts. Copy once from the backend terminal on startup."
        ),
        tokenInput,
        el(
          "div",
          { className: "row" },
          el(
            "button",
            {
              className: "btn btn-sm",
              onClick: async () => {
                await sendBg({ type: "SAVE_TOKEN", token: tokenInput.value.trim() });
                tokenInput.value = "";
                await refreshAll();
              },
            },
            "Save Token"
          ),
          el(
            "button",
            {
              className: "btn btn-secondary btn-sm",
              onClick: async () => {
                await sendBg({ type: "SAVE_TOKEN", token: "" });
                tokenInput.value = "";
                await refreshAll();
              },
            },
            "Clear Token"
          )
        ),
        tokenStatus
      )
    );

    container.appendChild(
      el(
        "div",
        { className: "card" },
        el("div", { className: "card-title" }, "Optional Gemini API Key (Field Explainer Fallback)"),
        el(
          "div",
          { className: "muted" },
          "Core autofill and all document tools run 100% offline with zero API keys. This key is used only when you explicitly click 'Explain with AI (label only)' for a term missing from the offline glossary. Emails, PAN, IFSC, phone numbers, and long digit strings are scrubbed before sending."
        ),
        geminiInput,
        el(
          "div",
          { className: "row" },
          el(
            "button",
            {
              className: "btn btn-sm",
              onClick: async () => {
                const resp = await sendBg({ type: "SAVE_GEMINI_KEY", api_key: geminiInput.value.trim() });
                geminiInput.value = "";
                if (resp.ok) {
                  geminiStatus.textContent = resp.data.gemini_configured
                    ? "Gemini API key saved in Windows Credential Manager."
                    : "Gemini API key cleared.";
                } else {
                  geminiStatus.textContent = resp.detail || "Could not save API key.";
                }
              },
            },
            "Save Key"
          ),
          el(
            "button",
            {
              className: "btn btn-secondary btn-sm",
              onClick: async () => {
                const resp = await sendBg({ type: "SAVE_GEMINI_KEY", api_key: "" });
                geminiInput.value = "";
                geminiStatus.textContent = resp.ok ? "Gemini API key cleared." : resp.detail || "Clear failed.";
              },
            },
            "Clear Key"
          )
        ),
        geminiStatus
      )
    );

    container.appendChild(
      el(
        "div",
        { className: "card" },
        el("div", { className: "card-title" }, "Privacy & Backup Note"),
        el(
          "div",
          { className: "muted" },
          "Vault encryption keys live in Windows Credential Manager (keyring). Copying vault.db alone to another laptop cannot decrypt your profile. Temporary scan results stay in RAM-only session storage and clear when Chrome closes."
        )
      )
    );

    refreshAll();
  }

  return { render };
})();
