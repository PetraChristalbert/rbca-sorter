(() => {
  const state = {
    standardFolders: [],
    firstPassRows: [],
    secondPassRows: [],
    manualRows: [],
    hasCfile: false,
    simulated: false,
    search: "",
  };

  const $ = (id) => document.getElementById(id);

  function setStatus(msg, isError = false) {
    const el = $("status-text");
    el.textContent = msg;
    el.style.color = isError ? "#fecaca" : "#ffffff";
  }

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function api() {
    return window.pywebview && window.pywebview.api;
  }

  // Progress callback pushed from Python via evaluate_js
  window.__rbProgress = (payload) => {
    const wrap = $("progress-wrap");
    if (!payload || payload.done_all) {
      wrap.classList.add("hidden");
      return;
    }
    wrap.classList.remove("hidden");
    const total = Math.max(1, payload.total || 1);
    const pct = Math.min(100, Math.round(((payload.done || 0) / total) * 100));
    $("progress-fill").style.width = `${pct}%`;
    $("progress-text").textContent = payload.message || `Processing ${payload.done}/${total}...`;
  };

  // Native drop callback pushed from Python dom.document.events.drop
  window.__rbFolderDropped = (payload) => {
    $("drop-zone").classList.remove("drag-over");
    if (!payload) return;
    if (typeof payload === "string") {
      runFirstPass(payload);
      return;
    }
    if (payload.error) {
      setStatus(payload.error, true);
      alert(payload.error);
      return;
    }
    if (payload.path) {
      runFirstPass(payload.path);
    }
  };

  function switchTab(tabName) {
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      const active = btn.dataset.tab === tabName;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-selected", String(active));
    });
    document.querySelectorAll(".tab-panel").forEach((panel) => {
      panel.classList.toggle("active", panel.id === `tab-${tabName}`);
    });
  }

  function actionLabel(action) {
    if (action === "RENAME_AND_SORT") return "RENAME & SORT";
    return action || "SKIP";
  }

  function renderFirstPass() {
    const tbody = $("tbody-first-pass");
    const q = state.search.trim().toLowerCase();
    const rows = state.firstPassRows.filter((r) => {
      if (!q) return true;
      return `${r.action} ${r.name} ${r.new_name} ${r.src_folder} ${r.target_folder}`.toLowerCase().includes(q);
    });

    if (!rows.length) {
      tbody.innerHTML = `<tr class="empty-row"><td colspan="5">${
        state.hasCfile ? "No First Pass changes match your filter." : "Drop a C-File folder above to begin."
      }</td></tr>`;
      return;
    }

    tbody.innerHTML = rows
      .map((r) => {
        const displayFile = r.is_rename
          ? `${escapeHtml(r.name)} &rarr; <strong>${escapeHtml(r.new_name)}</strong>`
          : escapeHtml(r.name);
        return `<tr data-path="${escapeHtml(r.current_path || r.file_path)}" title="Double-click to open file">
          <td><span class="badge badge-${escapeHtml(r.action)}">${escapeHtml(actionLabel(r.action))}</span></td>
          <td>${displayFile}</td>
          <td>${escapeHtml(r.src_folder || "(root)")}</td>
          <td>${escapeHtml(r.target_folder || "NA")}</td>
          <td><button class="btn btn-xs btn-outline btn-inspect" data-path="${escapeHtml(r.current_path || r.file_path)}">Text</button></td>
        </tr>`;
      })
      .join("");
  }

  function folderOptionsHtml(selected) {
    const opts = ['<option value="NA">NA (keep here)</option>'];
    const selNorm = (selected || "").trim();
    let matched = !selNorm || selNorm.toUpperCase() === "NA";
    for (const f of state.standardFolders) {
      const isSel = f.toLowerCase() === selNorm.toLowerCase();
      if (isSel) matched = true;
      opts.push(`<option value="${escapeHtml(f)}" ${isSel ? "selected" : ""}>${escapeHtml(f)}</option>`);
    }
    if (!matched) {
      opts.push(`<option value="${escapeHtml(selNorm)}" selected>${escapeHtml(selNorm)}</option>`);
    }
    return opts.join("");
  }

  function actionOptionsHtml(selected) {
    const choices = [
      ["SORT", "SORT"],
      ["RENAME", "RENAME"],
      ["RENAME_AND_SORT", "RENAME & SORT"],
      ["SKIP", "SKIP"],
    ];
    return choices
      .map(([val, lbl]) => `<option value="${val}" ${val === selected ? "selected" : ""}>${lbl}</option>`)
      .join("");
  }

  function renderSecondPass() {
    const tbody = $("tbody-second-pass");
    const q = state.search.trim().toLowerCase();
    const rows = state.secondPassRows.filter((r) => {
      if (!q) return true;
      return `${r.name} ${r.new_name} ${r.src_folder} ${r.target_folder} ${r.check_status} ${r.why}`.toLowerCase().includes(q);
    });

    if (!rows.length) {
      tbody.innerHTML = `<tr class="empty-row"><td colspan="7">No Second Pass items loaded yet.</td></tr>`;
    } else {
      tbody.innerHTML = rows
        .map((r) => {
          const warnCls = r.needs_attention ? "row-attention" : "";
          const statusCls = r.needs_attention ? "badge-WARN" : "badge-RENAME_AND_SORT";
          return `<tr class="${warnCls}" data-rowid="${escapeHtml(r.row_id)}" data-path="${escapeHtml(r.file_path)}">
            <td><select class="cell-select sp-action">${actionOptionsHtml(r.action)}</select></td>
            <td title="Double-click to open">${escapeHtml(r.name)}</td>
            <td>${escapeHtml(r.src_folder || "(root)")}</td>
            <td><input class="cell-input sp-new-name" type="text" value="${escapeHtml(r.new_name)}" /></td>
            <td><select class="cell-select sp-target">${folderOptionsHtml(r.target_folder)}</select></td>
            <td><span class="badge ${statusCls}" title="${escapeHtml(r.why)}">${escapeHtml(r.check_status || "Pending")}</span></td>
            <td><button class="btn btn-xs btn-outline btn-inspect" data-path="${escapeHtml(r.file_path)}">Text</button></td>
          </tr>`;
        })
        .join("");
    }

    const mbody = $("tbody-manual");
    const mrows = state.manualRows.filter((r) => {
      if (!q) return true;
      return `${r.name} ${r.src_folder} ${r.why}`.toLowerCase().includes(q);
    });
    $("badge-manual").textContent = String(state.manualRows.length);

    if (!mrows.length) {
      mbody.innerHTML = `<tr class="empty-row"><td colspan="6">No unsorted or attention items.</td></tr>`;
    } else {
      mbody.innerHTML = mrows
        .map((r) => `<tr class="row-attention" data-rowid="${escapeHtml(r.row_id)}" data-path="${escapeHtml(r.file_path)}">
          <td title="Double-click to open">${escapeHtml(r.name)}</td>
          <td>${escapeHtml(r.src_folder || "(root)")}</td>
          <td><input class="cell-input manual-new-name" type="text" value="${escapeHtml(r.new_name || "NA")}" /></td>
          <td><select class="cell-select manual-target">${folderOptionsHtml(r.target_folder || "NA")}</select></td>
          <td>${escapeHtml(r.why)}</td>
          <td><button class="btn btn-xs btn-outline btn-inspect" data-path="${escapeHtml(r.file_path)}">Text</button></td>
        </tr>`)
        .join("");
    }

    const hasSecondOrManual = state.secondPassRows.length > 0 || state.manualRows.length > 0;
    $("btn-apply-second-pass").disabled = !hasSecondOrManual;
  }

  function applyFirstPassPayload(res) {
    if (res && res.cancelled) {
      setStatus("Scan cancelled.");
      return;
    }
    if (!res || !res.ok) {
      setStatus((res && res.error) || "First Pass failed.", true);
      if (res && res.error) alert(res.error);
      return;
    }
    const fp = res.first_pass || {};
    const sp = res.second_pass || {};
    state.hasCfile = true;
    state.simulated = Boolean(res.simulated);
    state.firstPassRows = fp.moves || [];
    state.secondPassRows = sp.rows || [];
    state.manualRows = sp.attention || [];

    const targetCount = sp.target_count || 0;
    $("stat-changed").textContent = String(state.firstPassRows.length);
    $("stat-unchanged").textContent = String(fp.unchanged_count || 0);
    $("stat-remaining").textContent = String(targetCount);
    $("stat-attention").textContent = String(state.manualRows.length);
    $("badge-fp").textContent = String(state.firstPassRows.length);
    $("badge-sp").textContent = String(targetCount);
    $("sp-target-count").textContent = `${targetCount} file(s) remaining`;

    const hasTargets = targetCount > 0;
    $("btn-copy-prompt").disabled = !hasTargets;
    $("btn-submit-copilot").disabled = !hasTargets;
    $("btn-native-ocr").disabled = !hasTargets;
    $("btn-control-file").disabled = state.simulated;
    $("btn-undo").disabled = !res.last_batch;
    $("btn-apply-second-pass").textContent = state.simulated ? "Simulate Rename and Sort" : "Rename and Sort";

    const banner = $("cfile-banner");
    banner.classList.remove("banner-info", "banner-sim");
    banner.classList.add(state.simulated ? "banner-sim" : "banner-info");
    const noteParts = [
      state.simulated
        ? `[SIMULATION — NO FILES CHANGED] C-File: ${res.cfile}`
        : `Active C-File: ${res.cfile}`,
    ];
    if (res.cfile_note) noteParts.push(res.cfile_note);
    if (res.control_file && res.control_file.summary) noteParts.push(res.control_file.summary);
    banner.textContent = noteParts.join("  •  ");
    banner.classList.remove("hidden");

    renderFirstPass();
    renderSecondPass();
    setStatus(
      state.simulated
        ? `Simulation complete (read-only): ${fp.executed_count || 0} planned change(s), ${targetCount} for Second Pass.`
        : `First Pass complete: ${fp.executed_count || 0} changed, ${targetCount} remaining.`
    );
  }

  async function runFirstPass(folderPath) {
    if (!api()) return;
    const simulate = $("chk-simulate").checked;
    setStatus(simulate ? "Running Simulation (Read-Only)..." : "Running First Pass...");
    const testRun = $("chk-test-run").checked;
    const createFolders = $("chk-create-folders").checked;
    const allFolders = $("chk-all-folders").checked;
    const res = await api().run_first_pass(folderPath, testRun, createFolders, allFolders, simulate);
    $("progress-wrap").classList.add("hidden");
    applyFirstPassPayload(res);
  }

  function collectSecondPassEdits() {
    const edits = [];
    for (const r of state.secondPassRows) {
      edits.push({
        row_id: r.row_id,
        action: r.action || "SKIP",
        new_name: (r.new_name || "").trim() || "NA",
        target_folder: r.target_folder || "NA",
      });
    }
    for (const r of state.manualRows) {
      const newName = (r.new_name || "").trim() || "NA";
      const target = r.target_folder || "NA";
      const isRename = newName !== "NA";
      const isMove = target !== "NA";
      if (!isRename && !isMove) continue;
      const action = isRename && isMove ? "RENAME_AND_SORT" : isMove ? "SORT" : "RENAME";
      edits.push({
        row_id: r.row_id,
        action,
        new_name: newName,
        target_folder: target,
      });
    }
    return edits;
  }

  function syncRowEditToState(tr, isManual) {
    const rowId = tr.dataset.rowid;
    const list = isManual ? state.manualRows : state.secondPassRows;
    const item = list.find((r) => r.row_id === rowId);
    if (!item) return;
    if (isManual) {
      item.new_name = tr.querySelector(".manual-new-name").value.trim() || "NA";
      item.target_folder = tr.querySelector(".manual-target").value || "NA";
    } else {
      item.new_name = tr.querySelector(".sp-new-name").value.trim() || "NA";
      item.target_folder = tr.querySelector(".sp-target").value || "NA";
      item.action = tr.querySelector(".sp-action").value;
    }
  }

  function autoUpdateRowAction(tr) {
    const newName = tr.querySelector(".sp-new-name").value.trim();
    const target = tr.querySelector(".sp-target").value;
    const actSel = tr.querySelector(".sp-action");
    const isRename = newName && newName !== "NA";
    const isMove = target && target !== "NA";
    if (isRename && isMove) actSel.value = "RENAME_AND_SORT";
    else if (isMove) actSel.value = "SORT";
    else if (isRename) actSel.value = "RENAME";
    else actSel.value = "SKIP";
    syncRowEditToState(tr, false);
  }

  async function inspectText(path) {
    if (!api() || !path) return;
    const res = await api().get_read_text(path);
    $("modal-text-title").textContent = res.title || "Text Read From File";
    $("modal-text-body").textContent = res.text || "(No cached text available for this file yet.)";
    $("modal-text").classList.remove("hidden");
  }

  function bindEvents() {
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    });

    $("table-search").addEventListener("input", (e) => {
      state.search = e.target.value;
      renderFirstPass();
      renderSecondPass();
    });

    const dz = $("drop-zone");
    dz.addEventListener("dragover", (e) => {
      e.preventDefault();
      dz.classList.add("drag-over");
    });
    dz.addEventListener("dragleave", () => dz.classList.remove("drag-over"));
    dz.addEventListener("drop", (e) => {
      e.preventDefault();
      dz.classList.remove("drag-over");
    });

    $("btn-browse").addEventListener("click", async () => {
      if (!api()) return;
      const folder = await api().browse_folder();
      if (folder) runFirstPass(folder);
    });

    $("btn-go-path").addEventListener("click", () => {
      const p = $("txt-paste-path").value;
      if (p) runFirstPass(p);
    });
    $("txt-paste-path").addEventListener("keydown", (e) => {
      if (e.key === "Enter" && e.target.value) runFirstPass(e.target.value);
    });

    $("btn-finder-folder").addEventListener("click", async () => {
      if (!api()) return;
      const res = await api().pick_finder_folder();
      if (res && res.ok && res.path) {
        $("txt-paste-path").value = res.path;
        runFirstPass(res.path);
      } else {
        setStatus((res && res.error) || "Could not read Finder folder.", true);
        if (res && res.error) alert(res.error);
      }
    });

    $("btn-cancel-scan").addEventListener("click", async () => {
      if (api()) await api().cancel_scan();
    });

    $("btn-copy-prompt").addEventListener("click", async () => {
      if (!api()) return;
      const res = await api().copy_copilot_prompt();
      if (res.ok) setStatus(`Copied Copilot prompt (${res.chars} chars, ${res.target_count} files) to clipboard.`);
      else {
        setStatus(res.error || "Could not copy prompt.", true);
        alert(res.error);
      }
    });

    $("btn-submit-copilot").addEventListener("click", async () => {
      if (!api()) return;
      const answer = $("txt-copilot-answer").value;
      if (!answer.trim()) {
        alert("Paste Copilot's output into the box first.");
        return;
      }
      setStatus("Verifying Copilot output...");
      const res = await api().submit_copilot_answer(answer);
      if (!res.ok) {
        setStatus(res.error || "Verification failed.", true);
        alert(res.error);
        return;
      }
      state.secondPassRows = res.rows || [];
      state.manualRows = res.attention || [];
      renderSecondPass();
      setStatus(`Verified ${res.matched_count || 0} row(s); ${res.attention_count || 0} need attention.`);
    });

    $("btn-native-ocr").addEventListener("click", async () => {
      if (!api()) return;
      setStatus("Running native OS OCR on remaining scanned files...");
      const res = await api().run_native_ocr();
      $("progress-wrap").classList.add("hidden");
      if (res && res.cancelled) {
        setStatus("OCR cancelled.");
        return;
      }
      if (!res || !res.ok) {
        setStatus((res && res.error) || "Native OCR failed.", true);
        if (res && res.error) alert(res.error);
        return;
      }
      state.secondPassRows = res.rows || [];
      state.manualRows = res.attention || [];
      renderSecondPass();
      setStatus(`Native OS OCR complete: ${res.matched_count || 0} matched, ${res.attention_count || 0} need attention.`);
    });

    $("btn-apply-second-pass").addEventListener("click", async () => {
      if (!api()) return;
      const edits = collectSecondPassEdits();
      setStatus("Applying Second Pass changes...");
      const res = await api().execute_second_pass(edits);
      $("progress-wrap").classList.add("hidden");
      if (!res || !res.ok) {
        setStatus((res && res.error) || "Execution failed.", true);
        if (res && res.error) alert(res.error);
        return;
      }
      const results = res.results || {};
      state.secondPassRows.forEach((r) => {
        const st = results[r.row_id];
        if (st) {
          r.check_status = st.ok ? "Done" : `Failed: ${st.error}`;
          r.needs_attention = !st.ok;
          if (st.current_path) r.file_path = st.current_path;
        }
      });
      $("btn-undo").disabled = !res.last_batch;
      renderSecondPass();
      const ctrl = res.control_file && res.control_file.summary ? `\n\n${res.control_file.summary}` : "";
      const msg = `Second Pass complete: ${res.executed_count || 0} done, ${res.skipped_count || 0} skipped, ${res.error_count || 0} error(s).`;
      setStatus(msg);
      alert(msg + ctrl);
    });

    $("btn-undo").addEventListener("click", async () => {
      if (!api()) return;
      const res = await api().undo_last_batch();
      if (res.ok) {
        $("btn-undo").disabled = !res.last_batch;
        const u = res.result || {};
        const fails = u.fails || [];
        let msg = `Undone ${u.undone || 0} file operation(s).`;
        if (fails.length) msg += `\n\n${fails.length} failed:\n` + fails.slice(0, 6).join("\n");
        setStatus(`Undone ${u.undone || 0} file(s)${fails.length ? ` (${fails.length} failed)` : ""}.`, fails.length > 0);
        alert(msg);
      } else {
        setStatus(res.error || "Undo failed.", true);
        alert(res.error);
      }
    });

    $("btn-control-file").addEventListener("click", async () => {
      if (!api()) return;
      setStatus("Copying to Control File...");
      const res = await api().sync_control_file();
      $("progress-wrap").classList.add("hidden");
      if (res.ok) {
        const msg = res.summary || "Control File updated.";
        setStatus(msg);
        alert(msg);
      } else {
        setStatus(res.error || "Control File sync failed.", true);
        alert(res.error);
      }
    });

    $("btn-reset").addEventListener("click", async () => {
      if (api()) await api().reset_session();
      state.hasCfile = false;
      state.firstPassRows = [];
      state.secondPassRows = [];
      state.manualRows = [];
      $("txt-copilot-answer").value = "";
      $("cfile-banner").classList.add("hidden");
      $("copilot-notes-box").classList.add("hidden");
      $("btn-copy-prompt").disabled = true;
      $("btn-submit-copilot").disabled = true;
      $("btn-native-ocr").disabled = true;
      $("btn-control-file").disabled = true;
      $("stat-changed").textContent = "0";
      $("stat-unchanged").textContent = "0";
      $("stat-remaining").textContent = "0";
      $("stat-attention").textContent = "0";
      $("badge-fp").textContent = "0";
      $("badge-sp").textContent = "0";
      $("sp-target-count").textContent = "0 files remaining";
      renderFirstPass();
      renderSecondPass();
      setStatus("Ready");
    });

    document.querySelectorAll(".link-btn[data-rule]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        if (!api()) return;
        const res = await api().open_rule_file(btn.dataset.rule);
        if (res && !res.ok && res.error) {
          setStatus(res.error, true);
          alert(res.error);
        }
      });
    });

    document.addEventListener("click", (e) => {
      const btn = e.target.closest(".btn-inspect");
      if (btn) {
        e.stopPropagation();
        inspectText(btn.dataset.path);
      }
    });

    document.addEventListener("dblclick", async (e) => {
      const tr = e.target.closest("tr[data-path]");
      if (tr && !e.target.closest("input, select, button")) {
        if (api() && tr.dataset.path) {
          const res = await api().open_file(tr.dataset.path);
          if (res && !res.ok && res.error) setStatus(res.error, true);
        }
      }
    });

    $("tbody-second-pass").addEventListener("input", (e) => {
      if (e.target.classList.contains("sp-new-name")) {
        const tr = e.target.closest("tr");
        if (tr) autoUpdateRowAction(tr);
      }
    });

    $("tbody-second-pass").addEventListener("change", (e) => {
      const tr = e.target.closest("tr");
      if (!tr) return;
      if (e.target.classList.contains("sp-new-name") || e.target.classList.contains("sp-target")) {
        autoUpdateRowAction(tr);
      } else if (e.target.classList.contains("sp-action")) {
        syncRowEditToState(tr, false);
      }
    });

    $("tbody-manual").addEventListener("input", (e) => {
      const tr = e.target.closest("tr");
      if (tr) syncRowEditToState(tr, true);
    });
    $("tbody-manual").addEventListener("change", (e) => {
      const tr = e.target.closest("tr");
      if (tr) syncRowEditToState(tr, true);
    });

    $("btn-close-modal").addEventListener("click", () => $("modal-text").classList.add("hidden"));
    document.querySelector(".modal-backdrop").addEventListener("click", () => $("modal-text").classList.add("hidden"));
  }

  async function init() {
    bindEvents();
    if (!api()) return;
    const info = await api().get_initial_state();
    state.standardFolders = info.standard_folders || [];
    $("app-version").textContent = `v${info.version || "1.0.0"}`;
    $("btn-undo").disabled = !info.last_batch;
    if (info.platform === "darwin") {
      $("btn-finder-folder").classList.remove("hidden");
    }
    $("rules-path-text").textContent = info.rules_dir ? `Rules: ${info.rules_dir}` : "";
    $("ocr-engine-label").textContent = info.ocr_available
      ? (info.platform === "darwin" ? "Apple Vision OCR (ready)" : "Windows OCR (ready)")
      : "OS OCR unavailable";
    if (info.is_admin_windows) {
      const w = $("admin-warning");
      w.textContent = "Running as Administrator on Windows: Explorer drag-and-drop is blocked by Windows; use Browse Folder instead.";
      w.classList.remove("hidden");
    }
  }

  window.addEventListener("pywebviewready", init);
})();
