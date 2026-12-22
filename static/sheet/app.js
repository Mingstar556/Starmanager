(function () {
  const STORAGE_KEY = "local_check_sheet_v1";

  const defaultState = () => ({
    title: "My Name Sheet",
    theme: "dark",
    columns: [
      { id: uid(), label: "Check 1" },
      { id: uid(), label: "Check 2" },
      { id: uid(), label: "Check 3" },
    ],
    rows: createInitialRows(10, 3),
  });

  function uid() {
    return "id_" + Math.random().toString(36).slice(2, 10) + Date.now().toString(36).slice(-4);
  }

  function createInitialRows(count) {
    const list = [];
    for (let i = 0; i < count; i++) {
      list.push({ id: uid(), name: "", checks: {} });
    }
    return list;
  }

  function loadState() {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      if (!raw) return defaultState();
      const parsed = JSON.parse(raw);
      if (!Array.isArray(parsed.columns) || parsed.columns.length === 0) {
        return defaultState();
      }
      if (!Array.isArray(parsed.rows)) {
        parsed.rows = [];
      }
      if (!parsed.theme) parsed.theme = "dark";
      return parsed;
    } catch {
      return defaultState();
    }
  }

  let state = loadState();
  let activeFileId = null;
  let filterText = "";
  let saveTimer = null;

  const sheetTitleEl = document.getElementById("sheetTitle");
  const saveStatusEl = document.getElementById("saveStatus");
  const sheetHeadEl = document.getElementById("sheetHead");
  const sheetBodyEl = document.getElementById("sheetBody");
  const statsTextEl = document.getElementById("statsText");
  const searchInputEl = document.getElementById("searchInput");
  const savedFilesSelectEl = document.getElementById("savedFilesSelect");
  const saveFileBtn = document.getElementById("saveFileBtn");
  const deleteFileBtn = document.getElementById("deleteFileBtn");
  const addRowBtn = document.getElementById("addRowBtn");
  const addRowBottomBtn = document.getElementById("addRowBottomBtn");
  const addColBtn = document.getElementById("addColBtn");
  const clearChecksBtn = document.getElementById("clearChecksBtn");
  const exportCsvBtn = document.getElementById("exportCsvBtn");
  const themeBtn = document.getElementById("themeBtn");

  function saveState() {
    saveStatusEl.textContent = "Saving...";
    clearTimeout(saveTimer);
    saveTimer = setTimeout(async () => {
      try {
        localStorage.setItem(STORAGE_KEY, JSON.stringify(state));
      } catch {}
      try {
        const res = await fetch("/api/sheet", {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(state),
        });
        if (activeFileId !== null) {
          await fetch("/api/sheet/files", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              id: activeFileId,
              name: state.title || "Untitled Sheet",
              payload: state,
            }),
          });
        }
        saveStatusEl.textContent = res.ok ? "Saved to SQL" : "Saved locally";
      } catch {
        saveStatusEl.textContent = "Saved locally";
      }
    }, 150);
  }

  async function refreshFileList() {
    try {
      const res = await fetch("/api/sheet/files");
      if (!res.ok) return;
      const data = await res.json();
      const files = (data && data.files) || [];
      savedFilesSelectEl.innerHTML = '<option value="">New / Active Sheet</option>';
      files.forEach((f) => {
        const opt = document.createElement("option");
        opt.value = String(f.id);
        opt.textContent = f.name;
        if (activeFileId !== null && f.id === activeFileId) opt.selected = true;
        savedFilesSelectEl.appendChild(opt);
      });
    } catch {}
  }

  async function saveCurrentAsFile() {
    const name = (state.title || "Untitled Sheet").trim() || "Untitled Sheet";
    try {
      const res = await fetch("/api/sheet/files", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: activeFileId, name, payload: state }),
      });
      if (!res.ok) {
        saveStatusEl.textContent = "Save failed";
        return;
      }
      const data = await res.json();
      activeFileId = data.file.id;
      await refreshFileList();
      saveStatusEl.textContent = `Saved file: ${data.file.name}`;
    } catch {
      saveStatusEl.textContent = "Save failed";
    }
  }

  async function openSelectedFile(val) {
    if (!val) {
      activeFileId = null;
      return;
    }
    try {
      const res = await fetch(`/api/sheet/files/${encodeURIComponent(val)}`);
      if (!res.ok) return;
      const data = await res.json();
      const remote = data.file && data.file.payload;
      if (remote && Array.isArray(remote.columns) && remote.columns.length > 0) {
        if (!Array.isArray(remote.rows)) remote.rows = [];
        if (!remote.theme) remote.theme = "dark";
        state = remote;
        activeFileId = data.file.id;
        document.title = state.title || "Local Sheet";
        render();
        saveState();
        saveStatusEl.textContent = `Loaded: ${data.file.name}`;
      }
    } catch {}
  }

  async function deleteSelectedFile() {
    if (activeFileId === null) return;
    if (!confirm("Delete this saved sheet file from SQL?")) return;
    try {
      const res = await fetch(`/api/sheet/files/${encodeURIComponent(activeFileId)}`, {
        method: "DELETE",
      });
      if (res.ok) {
        activeFileId = null;
        await refreshFileList();
        saveStatusEl.textContent = "File deleted";
      }
    } catch {}
  }

  async function syncFromServer() {
    try {
      const res = await fetch("/api/sheet");
      if (!res.ok) return;
      const data = await res.json();
      const remote = data && data.sheet;
      if (remote && Array.isArray(remote.columns) && remote.columns.length > 0) {
        if (!Array.isArray(remote.rows)) remote.rows = [];
        if (!remote.theme) remote.theme = "dark";
        state = remote;
        document.title = state.title || "Local Sheet";
        render();
        saveStatusEl.textContent = "Saved to SQL";
      }
    } catch {}
  }

  function applyTheme() {
    document.documentElement.setAttribute("data-theme", state.theme);
    themeBtn.textContent = state.theme === "dark" ? "☀" : "☾";
    themeBtn.title = state.theme === "dark" ? "Switch to Light Mode" : "Switch to Dark Mode";
  }

  function updateStats() {
    const namedRows = state.rows.filter((r) => r.name.trim() !== "");
    const totalNames = namedRows.length;
    let totalChecks = 0;
    let totalBoxes = 0;

    state.rows.forEach((row) => {
      state.columns.forEach((col) => {
        totalBoxes++;
        if (row.checks[col.id]) totalChecks++;
      });
    });

    const label = totalNames === 1 ? "name" : "names";
    statsTextEl.textContent = `${totalNames} ${label} · ${totalChecks} / ${totalBoxes} checked`;
  }

  function getFilteredRows() {
    const q = filterText.trim().toLowerCase();
    if (!q) return state.rows;
    return state.rows.filter((row) => row.name.toLowerCase().includes(q));
  }

  function renderHead() {
    const tr = document.createElement("tr");

    const thNum = document.createElement("th");
    thNum.className = "col-num";
    thNum.textContent = "#";
    tr.appendChild(thNum);

    const thName = document.createElement("th");
    thName.className = "col-name col-name-header";
    thName.textContent = "Name";
    tr.appendChild(thName);

    state.columns.forEach((col) => {
      const th = document.createElement("th");
      th.className = "col-check";

      const wrap = document.createElement("div");
      wrap.className = "col-header-wrap";

      const input = document.createElement("input");
      input.type = "text";
      input.className = "col-title-input";
      input.value = col.label;
      input.setAttribute("aria-label", "Column name");
      input.addEventListener("input", (e) => {
        col.label = e.target.value;
        saveState();
      });

      wrap.appendChild(input);

      if (state.columns.length > 1) {
        const rmBtn = document.createElement("button");
        rmBtn.type = "button";
        rmBtn.className = "col-remove-btn";
        rmBtn.textContent = "×";
        rmBtn.title = `Remove "${col.label}" column`;
        rmBtn.setAttribute("aria-label", `Remove ${col.label} column`);
        rmBtn.addEventListener("click", () => {
          removeColumn(col.id, col.label);
        });
        wrap.appendChild(rmBtn);
      }

      th.appendChild(wrap);
      tr.appendChild(th);
    });

    const thCount = document.createElement("th");
    thCount.className = "col-count";
    thCount.textContent = "Done";
    tr.appendChild(thCount);

    const thDel = document.createElement("th");
    thDel.className = "col-del";
    tr.appendChild(thDel);

    sheetHeadEl.innerHTML = "";
    sheetHeadEl.appendChild(tr);
  }

  function renderBody() {
    sheetBodyEl.innerHTML = "";
    const rows = getFilteredRows();

    if (rows.length === 0) {
      const tr = document.createElement("tr");
      tr.className = "empty-state";
      const td = document.createElement("td");
      td.colSpan = state.columns.length + 4;
      td.textContent = filterText ? "No matching names found." : "No rows yet. Click '+ Row' to start.";
      tr.appendChild(td);
      sheetBodyEl.appendChild(tr);
      updateStats();
      return;
    }

    rows.forEach((row) => {
      const realIndex = state.rows.indexOf(row);
      const tr = document.createElement("tr");

      // Row number
      const tdNum = document.createElement("td");
      tdNum.className = "col-num";
      tdNum.textContent = String(realIndex + 1);
      tr.appendChild(tdNum);

      // Name cell
      const tdName = document.createElement("td");
      tdName.className = "col-name";
      const nameInput = document.createElement("input");
      nameInput.type = "text";
      nameInput.className = "name-input";
      nameInput.value = row.name;
      nameInput.placeholder = "Type a name...";
      nameInput.dataset.rowId = row.id;
      nameInput.addEventListener("input", (e) => {
        row.name = e.target.value;
        updateStats();
        saveState();
      });
      nameInput.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          const allInputs = Array.from(sheetBodyEl.querySelectorAll(".name-input"));
          const idx = allInputs.indexOf(nameInput);
          if (idx >= 0 && idx < allInputs.length - 1) {
            allInputs[idx + 1].focus();
          } else if (!filterText) {
            addRow(true);
          }
        }
      });
      tdName.appendChild(nameInput);
      tr.appendChild(tdName);

      // Checkbox cells
      let rowDone = 0;
      state.columns.forEach((col) => {
        const isChecked = Boolean(row.checks[col.id]);
        if (isChecked) rowDone++;

        const tdCheck = document.createElement("td");
        tdCheck.className = "check-cell" + (isChecked ? " checked" : "");

        const checkbox = document.createElement("input");
        checkbox.type = "checkbox";
        checkbox.className = "check-box";
        checkbox.checked = isChecked;
        checkbox.setAttribute("aria-label", `${row.name || "Row " + (realIndex + 1)} - ${col.label}`);

        const toggle = (newVal) => {
          row.checks[col.id] = newVal;
          checkbox.checked = newVal;
          tdCheck.classList.toggle("checked", newVal);
          updateRowCount(tr, row);
          updateStats();
          saveState();
        };

        checkbox.addEventListener("click", (e) => {
          e.stopPropagation();
          toggle(checkbox.checked);
        });

        tdCheck.addEventListener("click", () => {
          toggle(!row.checks[col.id]);
        });

        tdCheck.appendChild(checkbox);
        tr.appendChild(tdCheck);
      });

      // Row Done count
      const tdCount = document.createElement("td");
      tdCount.className = "col-count";
      tdCount.textContent = `${rowDone} / ${state.columns.length}`;
      if (state.columns.length > 0 && rowDone === state.columns.length) {
        tr.classList.add("row-all-done");
      }
      tr.appendChild(tdCount);

      // Delete row button
      const tdDel = document.createElement("td");
      tdDel.className = "col-del";
      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "row-del-btn";
      delBtn.textContent = "×";
      delBtn.title = "Delete row";
      delBtn.setAttribute("aria-label", "Delete row");
      delBtn.addEventListener("click", () => {
        removeRow(row.id);
      });
      tdDel.appendChild(delBtn);
      tr.appendChild(tdDel);

      sheetBodyEl.appendChild(tr);
    });

    updateStats();
  }

  function updateRowCount(tr, row) {
    let done = 0;
    state.columns.forEach((col) => {
      if (row.checks[col.id]) done++;
    });
    const countCell = tr.querySelector(".col-count");
    if (countCell) {
      countCell.textContent = `${done} / ${state.columns.length}`;
    }
    tr.classList.toggle("row-all-done", state.columns.length > 0 && done === state.columns.length);
  }

  function render() {
    sheetTitleEl.value = state.title;
    applyTheme();
    renderHead();
    renderBody();
  }

  function addRow(focusNew = false) {
    const newRow = { id: uid(), name: "", checks: {} };
    state.rows.push(newRow);
    saveState();
    renderBody();
    if (focusNew) {
      const input = sheetBodyEl.querySelector(`.name-input[data-row-id="${newRow.id}"]`);
      if (input) input.focus();
    }
  }

  function removeRow(rowId) {
    state.rows = state.rows.filter((r) => r.id !== rowId);
    saveState();
    renderBody();
  }

  function addColumn() {
    const nextNum = state.columns.length + 1;
    state.columns.push({ id: uid(), label: `Check ${nextNum}` });
    saveState();
    render();
  }

  function removeColumn(colId, label) {
    if (state.columns.length <= 1) return;
    if (!confirm(`Remove the "${label}" column and its checks?`)) return;
    state.columns = state.columns.filter((c) => c.id !== colId);
    state.rows.forEach((row) => {
      delete row.checks[colId];
    });
    saveState();
    render();
  }

  function clearAllChecks() {
    if (!confirm("Uncheck all boxes in this sheet?")) return;
    state.rows.forEach((row) => {
      row.checks = {};
    });
    saveState();
    renderBody();
  }

  function escapeCsv(value) {
    const str = String(value ?? "");
    if (/[",\n\r]/.test(str)) {
      return `"${str.replace(/"/g, '""')}"`;
    }
    return str;
  }

  function exportCsv() {
    const header = ["#", "Name", ...state.columns.map((c) => c.label), "Done"];
    const lines = [header.map(escapeCsv).join(",")];

    state.rows.forEach((row, idx) => {
      let done = 0;
      const checks = state.columns.map((col) => {
        if (row.checks[col.id]) {
          done++;
          return "Yes";
        }
        return "";
      });
      lines.push(
        [idx + 1, row.name, ...checks, `${done}/${state.columns.length}`]
          .map(escapeCsv)
          .join(",")
      );
    });

    const blob = new Blob(["\uFEFF" + lines.join("\r\n")], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    const safeName = (state.title || "local-sheet").trim().replace(/[\\/:*?"<>|]+/g, "_");
    a.href = url;
    a.download = `${safeName}.csv`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  }

  // Events
  sheetTitleEl.addEventListener("input", (e) => {
    state.title = e.target.value;
    document.title = state.title || "Local Sheet";
    saveState();
  });

  searchInputEl.addEventListener("input", (e) => {
    filterText = e.target.value;
    renderBody();
  });

  addRowBtn.addEventListener("click", () => addRow(true));
  addRowBottomBtn.addEventListener("click", () => addRow(true));
  addColBtn.addEventListener("click", addColumn);
  clearChecksBtn.addEventListener("click", clearAllChecks);
  exportCsvBtn.addEventListener("click", exportCsv);
  saveFileBtn.addEventListener("click", saveCurrentAsFile);
  deleteFileBtn.addEventListener("click", deleteSelectedFile);
  savedFilesSelectEl.addEventListener("change", (e) => openSelectedFile(e.target.value));

  themeBtn.addEventListener("click", () => {
    state.theme = state.theme === "dark" ? "light" : "dark";
    applyTheme();
    saveState();
  });

  // Initial render, then hydrate from SQLite backend.
  document.title = state.title || "Local Sheet";
  render();
  syncFromServer();
  refreshFileList();
})();
