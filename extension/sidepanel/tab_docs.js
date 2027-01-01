// Docs Tab (tab_docs.js)
// - Calls http://127.0.0.1:8000/api/docs/* DIRECTLY via Side Panel fetch()
//   (never routes binary files through background.js).
// - Canvas crop selector maps CSS display coordinates -> natural pixel coordinates.
// - Strict CSP & XSS-safe (uses app.el() / textContent only).

window.BA_TabDocs = (() => {
  function extractFilename(disposition, fallback) {
    if (!disposition) return fallback;
    const match = /filename="?([^"]+)"?/i.exec(disposition);
    return match ? match[1] : fallback;
  }

  function render(container, app, context) {
    const { el, sendBg, directDocsFetch, handleAuthRedirect } = app;

    let activeMode = "image"; // "image" | "img2pdf" | "pdf_compress"
    let presets = [];
    let selectedPresetId = (context && context.presetId) || "";
    let selectedImageFile = null;
    let loadedPreviewImg = null;
    let cropRectNat = null; // { x, y, w, h } in NATURAL image pixels
    let pdfImageQueue = []; // array of File objects
    let selectedPdfFile = null;
    let activeBlobUrl = null;

    function revokeActiveBlob() {
      if (activeBlobUrl) {
        URL.revokeObjectURL(activeBlobUrl);
        activeBlobUrl = null;
      }
    }

    const modeBar = el("div", { className: "segment-bar" });
    const modeBody = el("div", { className: "card" });
    const resultCard = el("div", { className: "card", style: "display:none;" });

    function showResultCard(origBytes, resp, fallbackName) {
      revokeActiveBlob();
      resultCard.style.display = "flex";
      resultCard.textContent = "";

      const origKb = (origBytes / 1000).toFixed(2);
      const finalKb = resp.finalKb || (resp.blob.size / 1000).toFixed(2);
      const filename = extractFilename(resp.disposition, fallbackName);
      activeBlobUrl = URL.createObjectURL(resp.blob);

      resultCard.appendChild(el("div", { className: "card-title" }, "Result Ready"));
      resultCard.appendChild(
        el(
          "div",
          { className: "chips" },
          el("span", { className: "badge badge-muted" }, `Original: ${origKb} KB`),
          el("span", { className: "badge badge-ok" }, `Output: ${finalKb} KB`)
        )
      );

      if (resp.warnings) {
        resultCard.appendChild(el("div", { className: "banner banner-warn" }, resp.warnings));
      }

      const downloadBtn = el(
        "button",
        {
          className: "btn",
          onClick: () => {
            const a = document.createElement("a");
            a.href = activeBlobUrl;
            a.download = filename;
            document.body.appendChild(a);
            a.click();
            a.remove();
            // Revoke temporary blob URL after Chrome initiates the download.
            setTimeout(() => revokeActiveBlob(), 5000);
          },
        },
        `Download ${filename}`
      );
      resultCard.appendChild(downloadBtn);
    }

    function showErrorCard(msg) {
      resultCard.style.display = "flex";
      resultCard.textContent = "";
      resultCard.appendChild(el("div", { className: "banner banner-err" }, msg));
    }

    function renderModeBar() {
      modeBar.textContent = "";
      const modes = [
        { id: "image", label: "Image Crop / KB" },
        { id: "img2pdf", label: "Images → PDF" },
        { id: "pdf_compress", label: "Compress PDF" },
      ];
      for (const m of modes) {
        modeBar.appendChild(
          el(
            "button",
            {
              className: `segment-btn${activeMode === m.id ? " active" : ""}`,
              onClick: () => {
                activeMode = m.id;
                renderModeBar();
                renderActiveMode();
              },
            },
            m.label
          )
        );
      }
    }

    async function loadPresets() {
      const resp = await sendBg({ type: "GET_PRESETS" });
      if (handleAuthRedirect(resp)) return;
      if (resp.ok && resp.data && Array.isArray(resp.data.presets)) {
        presets = resp.data.presets;
        if (selectedPresetId && !presets.some((p) => p.id === selectedPresetId)) {
          selectedPresetId = "";
        }
        renderActiveMode();
      }
    }

    function renderImageMode() {
      modeBody.textContent = "";

      const presetSelect = el("select");
      presetSelect.appendChild(el("option", { value: "" }, "— Custom Mode —"));
      for (const p of presets) {
        presetSelect.appendChild(
          el("option", { value: p.id, selected: p.id === selectedPresetId }, `${p.portal}: ${p.name}`)
        );
      }

      const templateNote = el("div", { className: "muted" });
      const fmtSelect = el(
        "select",
        {},
        el("option", { value: "JPEG" }, "JPEG"),
        el("option", { value: "PNG" }, "PNG"),
        el("option", { value: "WEBP" }, "WebP")
      );
      const widthInput = el("input", { type: "number", placeholder: "auto" });
      const heightInput = el("input", { type: "number", placeholder: "auto" });
      const minKbInput = el("input", { type: "number", step: "0.1", placeholder: "optional" });
      const maxKbInput = el("input", { type: "number", step: "0.1", placeholder: "e.g. 20" });
      const dpiInput = el("input", { type: "number", placeholder: "e.g. 200" });
      const subsamplingChk = el("input", { type: "checkbox" });
      const keepAspectChk = el("input", { type: "checkbox", checked: true });

      function applyPresetFields(id) {
        selectedPresetId = id;
        const p = presets.find((x) => x.id === id);
        if (!p) {
          templateNote.textContent = "Custom Mode: enter any target KB, dimensions, and format.";
          return;
        }
        fmtSelect.value = p.format === "PDF" ? "JPEG" : p.format || "JPEG";
        widthInput.value = p.width ?? "";
        heightInput.value = p.height ?? "";
        minKbInput.value = p.min_kb ?? "";
        maxKbInput.value = p.max_kb ?? "";
        dpiInput.value = p.dpi ?? "";
        subsamplingChk.checked = p.subsampling === 0;
        templateNote.textContent =
          p.template_note || "Editable template — always verify against the latest official notification.";
      }

      presetSelect.addEventListener("change", () => applyPresetFields(presetSelect.value));
      applyPresetFields(selectedPresetId);

      // Preset CRUD controls
      const presetActionMsg = el("div", { className: "muted" });
      const savePresetBtn = el(
        "button",
        {
          className: "btn btn-secondary btn-sm",
          onClick: async () => {
            const payload = {
              format: fmtSelect.value,
              width: widthInput.value ? Number(widthInput.value) : null,
              height: heightInput.value ? Number(heightInput.value) : null,
              min_kb: minKbInput.value ? Number(minKbInput.value) : null,
              max_kb: maxKbInput.value ? Number(maxKbInput.value) : null,
              dpi: dpiInput.value ? Number(dpiInput.value) : null,
              subsampling: subsamplingChk.checked ? 0 : null,
            };
            if (selectedPresetId) {
              const r = await sendBg({ type: "UPDATE_PRESET", preset_id: selectedPresetId, preset: payload });
              if (handleAuthRedirect(r)) return;
              presetActionMsg.textContent = r.ok ? "Preset updated locally." : r.detail || "Update failed.";
            } else {
              const name = window.prompt("Name for new custom preset:");
              if (!name) return;
              payload.name = name;
              payload.portal = "Custom";
              const r = await sendBg({ type: "CREATE_PRESET", preset: payload });
              if (handleAuthRedirect(r)) return;
              if (r.ok && r.data && r.data.preset) {
                selectedPresetId = r.data.preset.id;
                presetActionMsg.textContent = "Custom preset saved.";
              } else {
                presetActionMsg.textContent = r.detail || "Could not create preset.";
              }
            }
            await loadPresets();
          },
        },
        selectedPresetId ? "Update Preset" : "Save as Preset"
      );

      const deletePresetBtn = el(
        "button",
        {
          className: "btn btn-secondary btn-sm",
          disabled: !selectedPresetId,
          onClick: async () => {
            if (!selectedPresetId) return;
            const r = await sendBg({ type: "DELETE_PRESET", preset_id: selectedPresetId });
            if (handleAuthRedirect(r)) return;
            if (r.ok) {
              selectedPresetId = "";
              presetActionMsg.textContent = "Preset removed.";
              await loadPresets();
            } else {
              presetActionMsg.textContent = r.detail || "Delete failed.";
            }
          },
        },
        "Delete"
      );

      const resetPresetBtn = el(
        "button",
        {
          className: "btn btn-secondary btn-sm",
          onClick: async () => {
            const r = await sendBg({ type: "RESET_PRESETS" });
            if (handleAuthRedirect(r)) return;
            if (r.ok) {
              selectedPresetId = "";
              presetActionMsg.textContent = "Templates reset to defaults.";
              await loadPresets();
            }
          },
        },
        "Reset Defaults"
      );

      // File picker + Canvas crop selector
      const fileInput = el("input", { type: "file", accept: "image/jpeg,image/png,image/webp" });
      const cropInfo = el("div", { className: "muted" }, "Optional: drag on preview to crop.");
      const canvas = el("canvas", { id: "cropCanvas" });
      const canvasWrap = el("div", { className: "canvas-wrap", style: "display:none;" }, canvas);
      const clearCropBtn = el(
        "button",
        {
          className: "btn btn-secondary btn-sm",
          style: "display:none;",
          onClick: () => {
            cropRectNat = null;
            redrawCanvas();
            cropInfo.textContent = "Crop cleared (full image will be used).";
          },
        },
        "Clear Crop"
      );

      function redrawCanvas(dragCssRect = null) {
        if (!loadedPreviewImg) return;
        const ctx = canvas.getContext("2d");
        canvas.width = loadedPreviewImg.naturalWidth;
        canvas.height = loadedPreviewImg.naturalHeight;
        ctx.clearRect(0, 0, canvas.width, canvas.height);
        ctx.drawImage(loadedPreviewImg, 0, 0);

        let rectToDraw = cropRectNat;
        if (dragCssRect) {
          const rect = canvas.getBoundingClientRect();
          const sx = canvas.width / rect.width;
          const sy = canvas.height / rect.height;
          rectToDraw = {
            x: dragCssRect.x * sx,
            y: dragCssRect.y * sy,
            w: dragCssRect.w * sx,
            h: dragCssRect.h * sy,
          };
        }

        if (rectToDraw && rectToDraw.w > 2 && rectToDraw.h > 2) {
          ctx.fillStyle = "rgba(15, 23, 42, 0.35)";
          ctx.fillRect(0, 0, canvas.width, canvas.height);
          ctx.drawImage(
            loadedPreviewImg,
            rectToDraw.x,
            rectToDraw.y,
            rectToDraw.w,
            rectToDraw.h,
            rectToDraw.x,
            rectToDraw.y,
            rectToDraw.w,
            rectToDraw.h
          );
          ctx.strokeStyle = "#2563eb";
          ctx.lineWidth = Math.max(2, canvas.width / 160);
          ctx.strokeRect(rectToDraw.x, rectToDraw.y, rectToDraw.w, rectToDraw.h);
        }
      }

      let isDragging = false;
      let startX = 0;
      let startY = 0;

      canvas.addEventListener("pointerdown", (e) => {
        if (!loadedPreviewImg) return;
        const rect = canvas.getBoundingClientRect();
        isDragging = true;
        startX = e.clientX - rect.left;
        startY = e.clientY - rect.top;
        canvas.setPointerCapture(e.pointerId);
      });

      canvas.addEventListener("pointermove", (e) => {
        if (!isDragging || !loadedPreviewImg) return;
        const rect = canvas.getBoundingClientRect();
        const curX = Math.max(0, Math.min(rect.width, e.clientX - rect.left));
        const curY = Math.max(0, Math.min(rect.height, e.clientY - rect.top));
        redrawCanvas({
          x: Math.min(startX, curX),
          y: Math.min(startY, curY),
          w: Math.abs(curX - startX),
          h: Math.abs(curY - startY),
        });
      });

      canvas.addEventListener("pointerup", (e) => {
        if (!isDragging || !loadedPreviewImg) return;
        isDragging = false;
        const rect = canvas.getBoundingClientRect();
        const curX = Math.max(0, Math.min(rect.width, e.clientX - rect.left));
        const curY = Math.max(0, Math.min(rect.height, e.clientY - rect.top));
        const cssW = Math.abs(curX - startX);
        const cssH = Math.abs(curY - startY);

        if (cssW < 5 || cssH < 5) {
          cropRectNat = null;
          redrawCanvas();
          return;
        }
        // Map CSS display coordinates -> natural image pixel coordinates.
        const scaleX = loadedPreviewImg.naturalWidth / rect.width;
        const scaleY = loadedPreviewImg.naturalHeight / rect.height;
        cropRectNat = {
          x: Math.round(Math.min(startX, curX) * scaleX),
          y: Math.round(Math.min(startY, curY) * scaleY),
          w: Math.round(cssW * scaleX),
          h: Math.round(cssH * scaleY),
        };
        redrawCanvas();
        clearCropBtn.style.display = "inline-block";
        cropInfo.textContent = `Crop selected: ${cropRectNat.w}×${cropRectNat.h}px (at ${cropRectNat.x}, ${cropRectNat.y})`;
      });

      fileInput.addEventListener("change", () => {
        const file = fileInput.files && fileInput.files[0];
        if (!file) return;
        selectedImageFile = file;
        cropRectNat = null;
        const url = URL.createObjectURL(file);
        const img = new Image();
        img.onload = () => {
          loadedPreviewImg = img;
          canvasWrap.style.display = "block";
          clearCropBtn.style.display = "none";
          cropInfo.textContent = `Loaded ${img.naturalWidth}×${img.naturalHeight}px. Drag to crop (EXIF-aligned with Python).`;
          redrawCanvas();
          URL.revokeObjectURL(url);
        };
        img.src = url;
      });

      const processBtn = el(
        "button",
        {
          className: "btn",
          onClick: async () => {
            if (!selectedImageFile) {
              showErrorCard("Please choose a JPEG, PNG, or WebP image first.");
              return;
            }
            const fd = new FormData();
            fd.append("file", selectedImageFile);
            fd.append("output_format", fmtSelect.value);
            fd.append("keep_aspect", String(keepAspectChk.checked));
            if (cropRectNat) {
              fd.append("crop_x", String(cropRectNat.x));
              fd.append("crop_y", String(cropRectNat.y));
              fd.append("crop_w", String(cropRectNat.w));
              fd.append("crop_h", String(cropRectNat.h));
            }
            if (widthInput.value) fd.append("width", widthInput.value);
            if (heightInput.value) fd.append("height", heightInput.value);
            if (minKbInput.value) fd.append("min_kb", minKbInput.value);
            if (maxKbInput.value) fd.append("max_kb", maxKbInput.value);
            if (dpiInput.value) fd.append("dpi", dpiInput.value);
            if (subsamplingChk.checked && fmtSelect.value === "JPEG") {
              fd.append("subsampling", "0");
            }

            processBtn.disabled = true;
            processBtn.textContent = "Processing locally…";
            const resp = await directDocsFetch("/api/docs/image/process", fd);
            processBtn.disabled = false;
            processBtn.textContent = "Process Image Locally";
            if (handleAuthRedirect(resp)) return;
            if (!resp.ok) {
              showErrorCard(resp.detail || "Image processing failed.");
              return;
            }
            showResultCard(selectedImageFile.size, resp, `processed.${fmtSelect.value.toLowerCase()}`);
          },
        },
        "Process Image Locally"
      );

      modeBody.append(
        el("div", { className: "field-group" }, el("label", {}, "Editable Portal Preset"), presetSelect),
        templateNote,
        el("div", { className: "row" }, savePresetBtn, deletePresetBtn, resetPresetBtn),
        presetActionMsg,
        el("hr", { className: "hr" }),
        el("div", { className: "field-group" }, el("label", {}, "Choose Image (stays 100% local)"), fileInput),
        canvasWrap,
        el("div", { className: "row" }, cropInfo, clearCropBtn),
        el(
          "div",
          { className: "grid-2" },
          el("div", { className: "field-group" }, el("label", {}, "Output Format"), fmtSelect),
          el("div", { className: "field-group" }, el("label", {}, "DPI (optional)"), dpiInput),
          el("div", { className: "field-group" }, el("label", {}, "Width (px)"), widthInput),
          el("div", { className: "field-group" }, el("label", {}, "Height (px)"), heightInput),
          el("div", { className: "field-group" }, el("label", {}, "Min KB"), minKbInput),
          el("div", { className: "field-group" }, el("label", {}, "Max KB"), maxKbInput)
        ),
        el("label", { className: "checkbox-row" }, keepAspectChk, "Keep aspect ratio"),
        el("label", { className: "checkbox-row" }, subsamplingChk, "Sharp signature mode (JPEG subsampling=0)"),
        processBtn
      );
    }

    function renderImg2PdfMode() {
      modeBody.textContent = "";
      const fileInput = el("input", {
        type: "file",
        accept: "image/jpeg,image/png,image/webp",
        multiple: true,
      });
      const listEl = el("div", { className: "file-list" });

      function redrawQueue() {
        listEl.textContent = "";
        if (!pdfImageQueue.length) {
          listEl.appendChild(el("div", { className: "muted" }, "No images queued yet."));
          return;
        }
        pdfImageQueue.forEach((file, idx) => {
          listEl.appendChild(
            el(
              "div",
              { className: "file-item" },
              el("span", { className: "file-name" }, `${idx + 1}. ${file.name} (${(file.size / 1000).toFixed(1)} KB)`),
              el(
                "button",
                {
                  className: "btn btn-secondary btn-sm",
                  disabled: idx === 0,
                  onClick: () => {
                    const tmp = pdfImageQueue[idx - 1];
                    pdfImageQueue[idx - 1] = pdfImageQueue[idx];
                    pdfImageQueue[idx] = tmp;
                    redrawQueue();
                  },
                },
                "↑"
              ),
              el(
                "button",
                {
                  className: "btn btn-secondary btn-sm",
                  disabled: idx === pdfImageQueue.length - 1,
                  onClick: () => {
                    const tmp = pdfImageQueue[idx + 1];
                    pdfImageQueue[idx + 1] = pdfImageQueue[idx];
                    pdfImageQueue[idx] = tmp;
                    redrawQueue();
                  },
                },
                "↓"
              ),
              el(
                "button",
                {
                  className: "btn btn-danger btn-sm",
                  onClick: () => {
                    pdfImageQueue.splice(idx, 1);
                    redrawQueue();
                  },
                },
                "×"
              )
            )
          );
        });
      }

      fileInput.addEventListener("change", () => {
        for (const f of fileInput.files || []) pdfImageQueue.push(f);
        fileInput.value = "";
        redrawQueue();
      });

      const convertBtn = el(
        "button",
        {
          className: "btn",
          onClick: async () => {
            if (!pdfImageQueue.length) {
              showErrorCard("Add at least one image first.");
              return;
            }
            const fd = new FormData();
            let totalSize = 0;
            for (const f of pdfImageQueue) {
              fd.append("files", f);
              totalSize += f.size;
            }
            convertBtn.disabled = true;
            convertBtn.textContent = "Building PDF…";
            const resp = await directDocsFetch("/api/docs/images-to-pdf", fd);
            convertBtn.disabled = false;
            convertBtn.textContent = "Convert Images to PDF";
            if (handleAuthRedirect(resp)) return;
            if (!resp.ok) {
              showErrorCard(resp.detail || "Images-to-PDF failed.");
              return;
            }
            showResultCard(totalSize, resp, "combined.pdf");
          },
        },
        "Convert Images to PDF"
      );

      redrawQueue();
      modeBody.append(
        el("div", { className: "muted" }, "Lossless img2pdf embedding (EXIF rotation-safe; WebP/alpha flattened automatically)."),
        el("div", { className: "field-group" }, el("label", {}, "Add Images"), fileInput),
        listEl,
        convertBtn
      );
    }

    function renderPdfCompressMode() {
      modeBody.textContent = "";
      const fileInput = el("input", { type: "file", accept: "application/pdf" });
      const targetKbInput = el("input", { type: "number", placeholder: "e.g. 200" });
      const minKbInput = el("input", { type: "number", placeholder: "optional" });
      const dpiTargetInput = el("input", { type: "number", placeholder: "auto" });
      const qualityInput = el("input", { type: "number", placeholder: "auto (25-95)" });

      fileInput.addEventListener("change", () => {
        selectedPdfFile = (fileInput.files && fileInput.files[0]) || null;
      });

      const compressBtn = el(
        "button",
        {
          className: "btn",
          onClick: async () => {
            if (!selectedPdfFile) {
              showErrorCard("Choose a PDF file first.");
              return;
            }
            const fd = new FormData();
            fd.append("file", selectedPdfFile);
            if (targetKbInput.value) fd.append("target_kb", targetKbInput.value);
            if (minKbInput.value) fd.append("min_kb", minKbInput.value);
            if (dpiTargetInput.value) fd.append("dpi_target", dpiTargetInput.value);
            if (qualityInput.value) fd.append("quality", qualityInput.value);

            compressBtn.disabled = true;
            compressBtn.textContent = "Compressing PDF locally…";
            const resp = await directDocsFetch("/api/docs/pdf/compress", fd);
            compressBtn.disabled = false;
            compressBtn.textContent = "Compress PDF Locally";
            if (handleAuthRedirect(resp)) return;
            if (!resp.ok) {
              showErrorCard(resp.detail || "PDF compression failed.");
              return;
            }
            showResultCard(selectedPdfFile.size, resp, "compressed.pdf");
          },
        },
        "Compress PDF Locally"
      );

      modeBody.append(
        el("div", { className: "muted" }, "Uses local PyMuPDF rewrite_images + Flate compression. Original PDF is kept untouched if compression enlarges it."),
        el("div", { className: "field-group" }, el("label", {}, "Choose PDF"), fileInput),
        el(
          "div",
          { className: "grid-2" },
          el("div", { className: "field-group" }, el("label", {}, "Target Max KB"), targetKbInput),
          el("div", { className: "field-group" }, el("label", {}, "Min KB (optional)"), minKbInput),
          el("div", { className: "field-group" }, el("label", {}, "DPI Target (opt.)"), dpiTargetInput),
          el("div", { className: "field-group" }, el("label", {}, "JPEG Quality (opt.)"), qualityInput)
        ),
        compressBtn
      );
    }

    function renderActiveMode() {
      if (activeMode === "image") renderImageMode();
      else if (activeMode === "img2pdf") renderImg2PdfMode();
      else renderPdfCompressMode();
    }

    container.append(modeBar, modeBody, resultCard);
    renderModeBar();
    renderActiveMode();
    loadPresets();
  }

  return { render };
})();
