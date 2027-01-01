// Vault Tab (tab_vault.js)
// View/add/edit/delete encrypted SQLite profile fields.
// Sensitive ID values are masked by default with a per-field show/hide toggle.
// Never logs decrypted values.

window.BA_TabVault = (() => {
  const GROUPS = [
    {
      title: "Personal",
      fields: [
        { key: "full_name", label: "Full Name" },
        { key: "first_name", label: "First Name" },
        { key: "middle_name", label: "Middle Name" },
        { key: "last_name", label: "Last Name" },
        { key: "father_name", label: "Father's Name" },
        { key: "mother_name", label: "Mother's Name" },
        { key: "guardian_name", label: "Guardian's Name" },
        { key: "dob", label: "Date of Birth (YYYY-MM-DD)" },
        { key: "gender", label: "Gender (Male / Female / Other)" },
        { key: "category", label: "Category (GEN / OBC-NCL / SC / ST / EWS)" },
        { key: "nationality", label: "Nationality" },
      ],
    },
    {
      title: "Contact",
      fields: [
        { key: "email", label: "Email Address" },
        { key: "mobile", label: "Mobile Number" },
      ],
    },
    {
      title: "Address",
      fields: [
        { key: "address_line1", label: "Address Line 1" },
        { key: "address_line2", label: "Address Line 2" },
        { key: "permanent_address", label: "Permanent Address" },
        { key: "correspondence_address", label: "Correspondence Address" },
        { key: "city", label: "City / Town" },
        { key: "district", label: "District" },
        { key: "state", label: "State / UT" },
        { key: "pincode", label: "PIN Code" },
        { key: "domicile_state", label: "Domicile State" },
      ],
    },
    {
      title: "Academic & Sensitive IDs",
      fields: [
        { key: "pan_number", label: "PAN Number", sensitive: true },
        { key: "aadhaar_vid", label: "Aadhaar Virtual ID (VID)", sensitive: true },
        { key: "ifsc_code", label: "IFSC Code", sensitive: true },
        { key: "bank_account", label: "Bank Account Number", sensitive: true },
        { key: "apaar_id", label: "APAAR / ABC ID", sensitive: true },
        { key: "school_name", label: "School / College Name" },
        { key: "roll_number", label: "Roll Number" },
        { key: "annual_income", label: "Annual Family Income" },
      ],
    },
  ];

  const KNOWN_KEYS = new Set(GROUPS.flatMap((g) => g.fields.map((f) => f.key)));

  function render(container, app) {
    const { el, sendBg, handleAuthRedirect } = app;

    const statusMsg = el("div", { className: "muted" }, "Loading encrypted vault…");
    const fieldsWrap = el("div", { className: "card" });
    const inputsByKey = new Map();

    const saveAllBtn = el(
      "button",
      {
        className: "btn",
        onClick: async () => {
          const toSave = {};
          for (const [k, inp] of inputsByKey.entries()) {
            const val = inp.value.trim();
            if (val) toSave[k] = val;
          }
          if (!Object.keys(toSave).length) {
            statusMsg.textContent = "No non-empty fields to save.";
            return;
          }
          saveAllBtn.disabled = true;
          const resp = await sendBg({ type: "SAVE_PROFILE", fields: toSave });
          saveAllBtn.disabled = false;
          if (handleAuthRedirect(resp)) return;
          statusMsg.textContent = resp.ok
            ? `Saved ${resp.data.saved_count} encrypted field(s) to local vault.`
            : resp.detail || "Save failed.";
        },
      },
      "Save All Changes"
    );

    container.appendChild(
      el(
        "div",
        { className: "card" },
        el("div", { className: "card-title" }, "Encrypted Local Profile Vault"),
        el(
          "div",
          { className: "muted" },
          "Stored locally with Fernet encryption in SQLite (%LOCALAPPDATA%\\BrowsingAssistant\\vault.db). Encryption key lives in Windows Credential Manager."
        ),
        el("div", { className: "row" }, saveAllBtn),
        statusMsg
      )
    );
    container.appendChild(fieldsWrap);

    function createFieldRow(key, label, value, sensitive) {
      const inp = el("input", {
        type: sensitive ? "password" : "text",
        value: value || "",
        placeholder: `Not saved`,
        autocomplete: "off",
      });
      inputsByKey.set(key, inp);

      const inputRow = el("div", { className: "vault-input-row" }, inp);

      if (sensitive) {
        const eyeBtn = el(
          "button",
          {
            className: "btn btn-secondary btn-sm",
            title: "Show / Hide value",
            onClick: () => {
              const hidden = inp.type === "password";
              inp.type = hidden ? "text" : "password";
              eyeBtn.textContent = hidden ? "Hide" : "Show";
            },
          },
          "Show"
        );
        inputRow.appendChild(eyeBtn);
      }

      if (value) {
        inputRow.appendChild(
          el(
            "button",
            {
              className: "btn btn-danger btn-sm",
              title: "Delete field from vault",
              onClick: async () => {
                const resp = await sendBg({ type: "DELETE_PROFILE_FIELD", field_key: key });
                if (handleAuthRedirect(resp)) return;
                if (resp.ok) {
                  inp.value = "";
                  statusMsg.textContent = `Deleted '${key}' from vault.`;
                  loadVault();
                } else {
                  statusMsg.textContent = resp.detail || "Delete failed.";
                }
              },
            },
            "×"
          )
        );
      }

      return el(
        "div",
        { className: "vault-row" },
        el("label", {}, `${label} (${key})`),
        inputRow
      );
    }

    async function loadVault() {
      const resp = await sendBg({ type: "GET_PROFILE" });
      if (handleAuthRedirect(resp)) return;
      fieldsWrap.textContent = "";
      inputsByKey.clear();

      if (!resp.ok) {
        statusMsg.textContent = resp.detail || "Could not load vault.";
        return;
      }

      const saved = (resp.data && resp.data.fields) || {};
      const count = Object.keys(saved).length;
      statusMsg.textContent = `${count} field(s) saved in local encrypted vault.`;

      for (const group of GROUPS) {
        fieldsWrap.appendChild(el("div", { className: "section-heading" }, group.title));
        for (const f of group.fields) {
          fieldsWrap.appendChild(createFieldRow(f.key, f.label, saved[f.key] || "", Boolean(f.sensitive)));
        }
      }

      // Display any custom keys already saved in the vault.
      const extraKeys = Object.keys(saved).filter((k) => !KNOWN_KEYS.has(k));
      if (extraKeys.length) {
        fieldsWrap.appendChild(el("div", { className: "section-heading" }, "Custom Saved Fields"));
        for (const k of extraKeys) {
          fieldsWrap.appendChild(createFieldRow(k, k, saved[k], true));
        }
      }

      // Quick add custom field row.
      const newKeyInput = el("input", { type: "text", placeholder: "custom_key (lowercase_underscore)" });
      const newValInput = el("input", { type: "text", placeholder: "value" });
      fieldsWrap.appendChild(el("hr", { className: "hr" }));
      fieldsWrap.appendChild(el("div", { className: "section-heading" }, "Add Custom Field"));
      fieldsWrap.appendChild(
        el(
          "div",
          { className: "grid-2" },
          newKeyInput,
          newValInput
        )
      );
      fieldsWrap.appendChild(
        el(
          "button",
          {
            className: "btn btn-secondary btn-sm",
            onClick: async () => {
              const k = newKeyInput.value.trim().toLowerCase();
              const v = newValInput.value.trim();
              if (!k || !v) {
                statusMsg.textContent = "Enter both a custom key and a value.";
                return;
              }
              const r = await sendBg({ type: "SAVE_PROFILE", fields: { [k]: v } });
              if (handleAuthRedirect(r)) return;
              if (r.ok) {
                statusMsg.textContent = `Added custom field '${k}'.`;
                loadVault();
              } else {
                statusMsg.textContent = r.detail || "Invalid key name.";
              }
            },
          },
          "Add Custom Field"
        )
      );
    }

    loadVault();
  }

  return { render };
})();
