const state = {
  items: [],
  logs: [],
  profile: {},
  viewDate: new Date(),
  selectedDate: null,
  selectedItem: null,
  botUsername: "Starmanager007_bot",
};

const PEAK_WEEKDAYS = new Set([1, 2, 4, 5]); // Tue, Wed, Fri, Sat (Mon=0..Sun=6)
const $ = (id) => document.getElementById(id);

function syncTelegramColors(theme) {
  const bg = theme === "light" ? "#f6f6f4" : "#0b0c10";
  const meta = $("themeColorMeta");
  if (meta) meta.setAttribute("content", bg);
  const wa = window.Telegram?.WebApp;
  if (wa) {
    wa.ready();
    wa.expand();
    try {
      wa.setHeaderColor?.(bg);
      wa.setBackgroundColor?.(bg);
    } catch (_) {}
  }
}

function applyTheme(theme) {
  document.documentElement.setAttribute("data-theme", theme);
  localStorage.setItem("sm_theme", theme);
  const isDark = theme === "dark";
  $("iconSun").classList.toggle("hidden", !isDark);
  $("iconMoon").classList.toggle("hidden", isDark);
  $("themeToggle").setAttribute("aria-pressed", String(isDark));
  syncTelegramColors(theme);
}

async function api(url, opts = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  if (!res.ok) throw new Error(await res.text());
  return res.json();
}

function isoDate(d) {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

function renderStatus() {
  const active = state.items.filter((i) => i.status !== "posted").length;
  $("cadenceStat").textContent = `${active} queued · 2/wk TikTok`;
  $("nicheStat").textContent = `Focus: ${state.profile.niche || "creator"}`;
  $("agentSummary").textContent = `@${state.botUsername || "Starmanager007_bot"} · Live`;
}

function renderCalendar() {
  const year = state.viewDate.getFullYear();
  const month = state.viewDate.getMonth();
  const first = new Date(year, month, 1);
  $("monthLabel").textContent = first.toLocaleDateString(undefined, { month: "long", year: "numeric" });

  const startOffset = (first.getDay() + 6) % 7;
  const gridStart = new Date(year, month, 1 - startOffset);
  const todayIso = isoDate(new Date());

  const byDate = new Map();
  for (const item of state.items) {
    if (!byDate.has(item.scheduled_date)) byDate.set(item.scheduled_date, []);
    byDate.get(item.scheduled_date).push(item);
  }

  const grid = $("calendarGrid");
  grid.innerHTML = "";
  for (let i = 0; i < 42; i++) {
    const cur = new Date(gridStart);
    cur.setDate(gridStart.getDate() + i);
    const ds = isoDate(cur);
    const wd = (cur.getDay() + 6) % 7;
    const dayItems = byDate.get(ds) || [];

    const cell = document.createElement("button");
    cell.type = "button";
    cell.className = "day-cell";
    cell.setAttribute("aria-label", `${ds}${dayItems.length ? `, ${dayItems.length} scheduled` : ""}`);
    if (cur.getMonth() !== month) cell.classList.add("is-outside");
    if (PEAK_WEEKDAYS.has(wd)) cell.classList.add("is-peak");
    if (ds === todayIso) cell.classList.add("is-today");
    if (ds === state.selectedDate) cell.classList.add("is-selected");

    const top = document.createElement("div");
    top.className = "day-num";
    top.innerHTML = `<span>${cur.getDate()}</span>${PEAK_WEEKDAYS.has(wd) ? '<span class="peak-dot" title="TikTok FYP peak day"></span>' : ""}`;
    cell.appendChild(top);

    if (dayItems.length) {
      const dots = document.createElement("div");
      dots.className = "cal-dots";
      for (const item of dayItems.slice(0, 3)) {
        const dot = document.createElement("span");
        dot.className = `cal-dot dot-${item.status}`;
        dots.appendChild(dot);
      }
      cell.appendChild(dots);

      for (const item of dayItems.slice(0, 2)) {
        const pill = document.createElement("div");
        pill.className = `cal-pill status-${item.status}`;
        pill.textContent = `${item.scheduled_time} ${item.title}`;
        cell.appendChild(pill);
      }
    }

    cell.addEventListener("click", () => {
      state.selectedDate = ds;
      renderCalendar();
      renderQueue();
      if (dayItems.length === 1) {
        openModal(dayItems[0]);
      }
    });
    grid.appendChild(cell);
  }
}

function renderQueue() {
  const list = $("upcomingList");
  list.innerHTML = "";
  const sorted = [...state.items].sort((a, b) => a.scheduled_date.localeCompare(b.scheduled_date));
  const filtered = state.selectedDate
    ? sorted.filter((i) => i.scheduled_date === state.selectedDate)
    : sorted;

  $("queueHeading").textContent = state.selectedDate ? `Day: ${state.selectedDate}` : "Upcoming Queue";
  $("showAllBtn").classList.toggle("hidden", !state.selectedDate);

  if (!filtered.length) {
    if (state.selectedDate) {
      const box = document.createElement("div");
      box.className = "queue-empty-action";
      box.innerHTML = `<span>No video on ${state.selectedDate}.</span>`;
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn btn-primary btn-sm";
      btn.textContent = "Plan Here";
      btn.addEventListener("click", () => planForDay(state.selectedDate));
      box.appendChild(btn);
      list.appendChild(box);
    } else {
      list.innerHTML = `<p class="muted-sm">No content planned yet. Tap Plan 2.</p>`;
    }
    return;
  }

  for (const item of filtered.slice(0, 6)) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "queue-item";
    btn.innerHTML = `
      <div class="queue-top">
        <span>${item.scheduled_date} · ${item.scheduled_time}</span>
        <span>${item.status.toUpperCase()}</span>
      </div>
      <div class="queue-title">${item.title}</div>
    `;
    btn.addEventListener("click", () => openModal(item));
    list.appendChild(btn);
  }
}

function renderLogs() {
  const ul = $("agentLogs");
  ul.innerHTML = "";
  for (const log of state.logs) {
    const li = document.createElement("li");
    li.innerHTML = `<span class="log-agent">${log.agent_name}</span><span class="log-time">${log.created_at}</span><div>${log.summary}</div>`;
    ul.appendChild(li);
  }
}

function openModal(item) {
  state.selectedItem = item;
  $("modalTitle").textContent = item.title;
  $("modalSlot").textContent = `${item.scheduled_date} at ${item.scheduled_time} · ${item.trend_source}`;
  const badge = $("modalBadge");
  badge.textContent = item.status.toUpperCase();
  badge.className = `badge status-${item.status}`;
  $("modalAlgo").textContent = item.algorithm_reason;
  $("modalTopic").textContent = item.topic;
  $("modalHook").textContent = item.hook;
  $("modalScript").textContent = item.script;
  $("modalDesc").textContent = item.description;

  const ul = $("modalTodo");
  ul.innerHTML = "";
  for (const step of item.todo_steps || []) {
    const li = document.createElement("li");
    li.textContent = step;
    ul.appendChild(li);
  }
  $("reschedFeedback").textContent = "";
  $("editForm").classList.add("hidden");
  $("detailModal").classList.remove("hidden");
  $("closeModal").focus();
}

function openEditForm() {
  const item = state.selectedItem;
  if (!item) return;
  $("editDate").value = item.scheduled_date;
  $("editTime").value = item.scheduled_time;
  $("editTitle").value = item.title;
  $("editTopic").value = item.topic;
  $("editHook").value = item.hook;
  $("editScript").value = item.script;
  $("editDesc").value = item.description;
  $("editTodo").value = (item.todo_steps || []).join("\n");
  $("editForm").classList.remove("hidden");
}

function closeModal() {
  $("detailModal").classList.add("hidden");
  state.selectedItem = null;
}

async function planForDay(ds) {
  $("createDate").value = ds;
  $("createTime").value = "18:30";
  $("createTitle").value = "";
  $("createTopic").value = "";
  $("createHook").value = "";
  $("createScript").value = "";
  $("createModal").classList.remove("hidden");
  $("createTitle").focus();
}

function closeCreateModal() {
  $("createModal").classList.add("hidden");
}

async function refresh() {
  const data = await api("/api/calendar");
  state.items = data.items || [];
  state.logs = data.logs || [];
  state.profile = data.profile || {};
  state.botUsername = data.bot_username;
  renderStatus();
  renderCalendar();
  renderQueue();
  renderLogs();
  if (state.selectedItem) {
    const updated = state.items.find((i) => i.id === state.selectedItem.id);
    if (updated) openModal(updated);
  }
}

applyTheme(document.documentElement.getAttribute("data-theme") || "dark");

$("themeToggle").addEventListener("click", () => {
  const cur = document.documentElement.getAttribute("data-theme") || "dark";
  applyTheme(cur === "dark" ? "light" : "dark");
});

$("prevMonth").addEventListener("click", () => {
  state.viewDate.setMonth(state.viewDate.getMonth() - 1);
  renderCalendar();
});
$("nextMonth").addEventListener("click", () => {
  state.viewDate.setMonth(state.viewDate.getMonth() + 1);
  renderCalendar();
});
$("todayBtn").addEventListener("click", () => {
  state.viewDate = new Date();
  state.selectedDate = null;
  renderCalendar();
  renderQueue();
});
$("showAllBtn").addEventListener("click", () => {
  state.selectedDate = null;
  renderCalendar();
  renderQueue();
});

$("planBtn").addEventListener("click", async () => {
  const btn = $("planBtn");
  btn.disabled = true;
  btn.querySelector("span").textContent = "Planning...";
  try {
    await api("/api/agents/plan", { method: "POST", body: JSON.stringify({ count: 2 }) });
    await refresh();
  } finally {
    btn.disabled = false;
    btn.querySelector("span").textContent = "Plan 2";
  }
});

$("globalChatForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const input = $("globalChatInput");
  const msg = input.value.trim();
  if (!msg) return;
  $("chatFeedback").textContent = "Agent working...";
  const res = await api("/api/chat", { method: "POST", body: JSON.stringify({ message: msg }) });
  input.value = "";
  $("chatFeedback").textContent = res.reply;
  await refresh();
});

$("closeModal").addEventListener("click", closeModal);
$("modalBackdrop").addEventListener("click", closeModal);
$("closeCreateModal").addEventListener("click", closeCreateModal);
$("createBackdrop").addEventListener("click", closeCreateModal);
$("cancelCreateBtn").addEventListener("click", closeCreateModal);

$("editItemBtn").addEventListener("click", openEditForm);
$("cancelEditBtn").addEventListener("click", () => $("editForm").classList.add("hidden"));

$("editForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!state.selectedItem) return;
  const todoLines = $("editTodo").value.split("\n").map((s) => s.trim()).filter(Boolean);
  await api(`/api/content/${state.selectedItem.id}`, {
    method: "PATCH",
    body: JSON.stringify({
      scheduled_date: $("editDate").value,
      scheduled_time: $("editTime").value,
      title: $("editTitle").value.trim(),
      topic: $("editTopic").value.trim(),
      hook: $("editHook").value.trim(),
      script: $("editScript").value,
      description: $("editDesc").value,
      todo_steps: todoLines,
    }),
  });
  $("editForm").classList.add("hidden");
  await refresh();
});

$("deleteItemBtn").addEventListener("click", async () => {
  if (!state.selectedItem) return;
  const id = state.selectedItem.id;
  await api(`/api/content/${id}`, { method: "DELETE" });
  closeModal();
  await refresh();
});

document.getElementById("createForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const btn = $("submitCreateBtn");
  btn.disabled = true;
  btn.textContent = "Saving...";
  try {
    await api("/api/content", {
      method: "POST",
      body: JSON.stringify({
        scheduled_date: $("createDate").value,
        scheduled_time: $("createTime").value,
        title: $("createTitle").value.trim(),
        topic: $("createTopic").value.trim(),
        hook: $("createHook").value.trim(),
        script: $("createScript").value.trim(),
      }),
    });
    closeCreateModal();
    state.selectedDate = null;
    await refresh();
  } finally {
    btn.disabled = false;
    btn.textContent = "Save Plan";
  }
});

document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    if (!$("detailModal").classList.contains("hidden")) closeModal();
    if (!$("createModal").classList.contains("hidden")) closeCreateModal();
  }
});

document.querySelectorAll("[data-status]").forEach((btn) => {
  btn.addEventListener("click", async () => {
    if (!state.selectedItem) return;
    await api(`/api/content/${state.selectedItem.id}/status`, {
      method: "PATCH",
      body: JSON.stringify({ status: btn.dataset.status }),
    });
    await refresh();
  });
});

async function submitReschedule(msg) {
  if (!state.selectedItem || !msg) return;
  $("reschedFeedback").textContent = "Moving to best TikTok slot...";
  const res = await api(`/api/content/${state.selectedItem.id}/reschedule`, {
    method: "POST",
    body: JSON.stringify({ message: msg }),
  });
  $("reschedFeedback").textContent = res.reply;
  await refresh();
}

document.querySelectorAll(".chip[data-msg]").forEach((chip) => {
  chip.addEventListener("click", () => submitReschedule(chip.dataset.msg));
});

$("reschedForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const input = $("reschedInput");
  const msg = input.value.trim();
  if (!msg) return;
  input.value = "";
  await submitReschedule(msg);
});

refresh();
setInterval(refresh, 15000);
