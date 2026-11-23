// Same-origin (/api) when served by the backend or deployed; the local Live Server (another port)
// talks to the backend on :8000 instead.
const LOCAL_DEV_SERVER = ["localhost", "127.0.0.1"].includes(location.hostname) && !["", "8000"].includes(location.port);
const API = LOCAL_DEV_SERVER ? "http://127.0.0.1:8000/api" : "/api";

let tasks = [];
let activeFilter = "all";
let currentView = "overview";
let inboxStatus = "pending";
let inboxItems = [];
let accounts = [];
let editingId = null;      // task being edited in the dialog
let reviewItem = null;     // inbox item being reviewed in the dialog
let scanTimer = null;
const expandedSteps = new Set();

const $ = (id) => document.getElementById(id);
const taskList = $("task-list");
const dialog = $("task-dialog");

/* ------------------------------------------------------------------ helpers */

async function api(path, options = {}) {
  const response = await fetch(`${API}${path}`, {
    headers: { "Content-Type": "application/json" },
    credentials: "include",
    ...options,
  });
  if (response.status === 401) {
    showLogin();
    throw new Error("Please sign in again.");
  }
  if (!response.ok) {
    let detail = "Request failed";
    try {
      const body = await response.json();
      detail = typeof body.detail === "string" ? body.detail : body.detail?.[0]?.msg || detail;
    } catch { /* keep default */ }
    throw new Error(detail);
  }
  return response.json();
}

function toast(message, isError = false) {
  document.querySelectorAll(".toast").forEach(old => old.remove());
  const el = document.createElement("div");
  el.className = `toast${isError ? " error" : ""}`;
  el.textContent = message;
  document.body.appendChild(el);
  setTimeout(() => el.remove(), isError ? 5000 : 3200);
}

const fromApi = (task) => ({ ...task, dueDate: task.due_date, steps: task.steps || [] });

function startOfToday() {
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  return today;
}

function formatDate(value) {
  if (!value) return "No date";
  const date = new Date(`${String(value).slice(0, 10)}T00:00:00`);
  const today = startOfToday();
  const tomorrow = new Date(today); tomorrow.setDate(today.getDate() + 1);
  if (date.getTime() === today.getTime()) return "Today";
  if (date.getTime() === tomorrow.getTime()) return "Tomorrow";
  return date.toLocaleDateString("en-IN", { day: "numeric", month: "short" });
}

function isOverdue(task) {
  return !task.completed && task.dueDate && new Date(`${task.dueDate}T00:00:00`) < startOfToday();
}

function isDueSoon(task) {
  if (!task.dueDate || task.completed) return false;
  return new Date(`${task.dueDate}T00:00:00`) <= startOfToday();
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

/* ------------------------------------------------------------------ tasks */

async function loadTasks() {
  try {
    tasks = (await api("/tasks")).map(fromApi);
    render();
  } catch (error) {
    console.error("Task loading failed:", error);
    toast("Could not connect to Daywell's backend.", true);
  }
}

function renderStats() {
  const completed = tasks.filter(task => task.completed).length;
  const due = tasks.filter(isDueSoon).length;
  const progress = tasks.length ? Math.round((completed / tasks.length) * 100) : 0;
  $("total-count").textContent = tasks.length;
  $("completed-count").textContent = completed;
  $("due-count").textContent = due;
  $("progress-value").textContent = `${progress}%`;
  $("progress-fill").style.width = `${progress}%`;
  $("completion-caption").textContent = tasks.length ? `${progress}% of your tasks` : "Add your first task";
  $("nav-task-count").textContent = tasks.filter(task => !task.completed).length;
}

const PRIORITY_ORDER = { High: 0, Medium: 1, Low: 2 };

function sortedForDisplay(list) {
  return [...list].sort((a, b) =>
    Number(a.completed) - Number(b.completed) ||
    (a.dueDate || "9999-12-31").localeCompare(b.dueDate || "9999-12-31") ||
    (PRIORITY_ORDER[a.priority] ?? 1) - (PRIORITY_ORDER[b.priority] ?? 1) ||
    b.id - a.id);
}

async function saveSteps(task, steps) {
  try {
    const updated = fromApi(await api(`/tasks/${task.id}`, { method: "PUT", body: JSON.stringify({ steps }) }));
    tasks = tasks.map(item => item.id === updated.id ? updated : item);
    renderTasks();
  } catch (error) {
    toast(error.message, true);
  }
}

function renderTasks() {
  const filtered = tasks.filter(task => activeFilter === "all" || task.category === activeFilter);
  const ordered = sortedForDisplay(filtered);
  const visible = currentView === "overview" ? ordered.slice(0, 5) : ordered;
  taskList.innerHTML = "";

  visible.forEach(task => {
    const showSteps = task.steps.length > 0 && expandedSteps.has(task.id);
    const item = el("div", `task-item ${task.completed ? "done" : ""} ${showSteps ? "expanded" : ""}`);
    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.className = "task-check";
    checkbox.checked = task.completed;
    checkbox.setAttribute("aria-label", `Mark ${task.title} complete`);
    checkbox.addEventListener("change", async () => {
      try {
        const updated = fromApi(await api(`/tasks/${task.id}`, {
          method: "PUT", body: JSON.stringify({ completed: checkbox.checked }),
        }));
        tasks = tasks.map(t => t.id === updated.id ? updated : t);
        render();
      } catch (error) {
        console.error(error);
        toast("Could not update task.", true);
        checkbox.checked = task.completed;
      }
    });

    const details = el("div");
    const name = el("span", "task-name clickable", task.title);
    name.title = "Edit task";
    name.addEventListener("click", () => openTaskDialog(task));
    const meta = el("div", "task-meta");
    meta.append(el("span", "", `${task.category} · ${formatDate(task.dueDate)}`));
    if (isOverdue(task)) meta.append(el("span", "pill overdue", "Overdue"));
    if (task.source_account) {
      const source = el("span", "pill source", `✉ ${task.source_account}`);
      source.title = "This task came from this Gmail account";
      meta.append(source);
    }
    if (task.steps.length) {
      const done = task.steps.filter(s => s.done).length;
      const open = expandedSteps.has(task.id);
      const toggle = el("button", "steps-toggle", `${open ? "▾" : "▸"} ${done}/${task.steps.length} steps`);
      toggle.type = "button";
      toggle.addEventListener("click", () => {
        open ? expandedSteps.delete(task.id) : expandedSteps.add(task.id);
        renderTasks();
      });
      meta.append(toggle);
    }
    details.append(name, meta);

    if (showSteps) {
      const list = el("div", "steps-list");
      task.steps.forEach((step, index) => {
        const row = el("label", `step-row ${step.done ? "done" : ""}`);
        const box = document.createElement("input");
        box.type = "checkbox";
        box.checked = step.done;
        box.addEventListener("change", () => {
          const steps = task.steps.map((s, i) => i === index ? { ...s, done: box.checked } : s);
          saveSteps(task, steps);
        });
        row.append(box, el("span", "", step.text));
        list.appendChild(row);
      });
      details.appendChild(list);
    }

    const priority = el("span", `priority ${task.priority.toLowerCase()}`, task.priority);
    const edit = el("button", "icon-button", "✎");
    edit.type = "button";
    edit.title = "Edit task";
    edit.setAttribute("aria-label", `Edit ${task.title}`);
    edit.addEventListener("click", () => openTaskDialog(task));
    item.append(checkbox, details, priority, edit);
    taskList.appendChild(item);
  });

  $("empty-state").classList.toggle("hidden", visible.length > 0);
  $("task-list").classList.toggle("hidden", visible.length === 0);
}

function renderUpcoming() {
  const upcoming = tasks
    .filter(task => !task.completed && task.dueDate)
    .sort((a, b) => a.dueDate.localeCompare(b.dueDate))
    .slice(0, 3);
  $("upcoming-list").innerHTML = "";
  if (!upcoming.length) {
    $("upcoming-list").textContent = "Nothing scheduled yet.";
    return;
  }
  upcoming.forEach(task => {
    const row = el("div", "upcoming-item");
    row.append(el("span", "", task.title), el("span", "upcoming-date", formatDate(task.dueDate)));
    $("upcoming-list").appendChild(row);
  });
}

function renderCategories() {
  const categories = ["Job", "Project", "Personal", "Learning"];
  const counts = categories.map(category => ({
    category, count: tasks.filter(task => task.category === category).length,
  }));
  const max = Math.max(1, ...counts.map(item => item.count));
  $("category-breakdown").innerHTML = "";
  counts.forEach(item => {
    const row = el("div", "category-row");
    const track = el("div", "category-track");
    const fill = el("div", "category-fill");
    fill.style.width = `${(item.count / max) * 100}%`;
    track.appendChild(fill);
    row.append(el("span", "", item.category), track, el("span", "category-number", item.count));
    $("category-breakdown").appendChild(row);
  });
}

/* ------------------------------------------------------------------ AI recommendation */

let aiRec = null;
let aiRecSig = "";
let aiRecRequest = 0;

function taskSignature() {
  return tasks.map(t => `${t.id}:${t.completed ? 1 : 0}:${t.dueDate || ""}:${t.priority}`).join("|");
}

function paintLocalRecommendation() {
  const next = tasks
    .filter(task => !task.completed)
    .sort((a, b) =>
      (PRIORITY_ORDER[a.priority] ?? 1) - (PRIORITY_ORDER[b.priority] ?? 1) ||
      (a.dueDate || "9999-12-31").localeCompare(b.dueDate || "9999-12-31"))[0];
  $("ai-insights").classList.add("hidden");
  if (!next) {
    $("recommendation-title").textContent = "You've cleared your list!";
    $("recommendation-reason").textContent = "Enjoy the breathing room, or add another task when you're ready.";
    return;
  }
  $("recommendation-title").textContent = next.title;
  $("recommendation-reason").textContent =
    `${next.priority} priority · ${next.category}. ${next.dueDate ? `Due ${formatDate(next.dueDate)}.` : "No deadline set."}`;
}

function paintRemoteRecommendation(rec) {
  if (!rec.task) {
    paintLocalRecommendation();
  } else {
    $("recommendation-title").textContent = rec.task.title;
    $("recommendation-reason").textContent = rec.reason;
  }

  const lines = [];
  if (rec.workload.overdue) {
    const names = rec.overdue.slice(0, 2).map(t => t.title).join(", ");
    lines.push([`${rec.workload.overdue} overdue`, names ? `: ${names}` : ""]);
  }
  if (rec.workload.due_today) lines.push([`${rec.workload.due_today} due today`, ""]);
  if (rec.neglected.length) {
    lines.push([`${rec.neglected.length} untouched for a week`, `: ${rec.neglected.slice(0, 2).map(t => t.title).join(", ")}`]);
  }
  const box = $("ai-insights");
  box.innerHTML = "";
  lines.forEach(([bold, rest]) => {
    const row = el("div");
    row.append(el("strong", "", bold), document.createTextNode(rest));
    box.appendChild(row);
  });
  box.classList.toggle("hidden", lines.length === 0);

  const smart = rec.source === "llm";
  $("ai-badge").textContent = smart ? "AI" : "PREVIEW";
  $("ai-footnote-text").textContent = smart
    ? `AI · ${rec.model}`
    : "Rule-based · connect an AI model for smarter reasoning";
}

async function loadRecommendation(fresh = false) {
  const signature = taskSignature();
  const request = ++aiRecRequest;
  $("ai-footnote-text").textContent = "Thinking…";
  try {
    const rec = await api(`/ai/recommendation${fresh ? "?fresh=true" : ""}`);
    if (request !== aiRecRequest) return;  // a newer request superseded this one
    aiRec = rec;
    aiRecSig = signature;
    paintRemoteRecommendation(rec);
  } catch (error) {
    if (request !== aiRecRequest) return;
    $("ai-footnote-text").textContent = "Rule-based suggestion";
  }
}

function renderRecommendation() {
  if (aiRec && aiRecSig === taskSignature()) {
    paintRemoteRecommendation(aiRec);
    return;
  }
  paintLocalRecommendation();
  loadRecommendation();
}

function render() {
  renderStats();
  renderTasks();
  renderUpcoming();
  renderCategories();
  renderRecommendation();
}

/* ------------------------------------------------------------------ task dialog */

function fillForm({ title = "", category = "Job", priority = "Medium", dueDate = "", description = "" }) {
  $("task-form").reset();
  $("task-title").value = title;
  $("task-category").value = category;
  $("task-priority").value = priority;
  $("task-due").value = dueDate || "";
  $("task-description").value = description || "";
}

function openTaskDialog(task = null) {
  editingId = task ? task.id : null;
  reviewItem = null;
  fillForm(task ? { ...task } : {});
  $("dialog-eyebrow").textContent = "YOUR WORKSPACE";
  $("dialog-title").textContent = task ? "Edit task" : "Add a task";
  $("save-task").textContent = "Save task";
  $("dialog-extra").classList.toggle("hidden", !task);
  dialog.showModal();
  $("task-title").focus();
}

function openReviewDialog(item) {
  editingId = null;
  reviewItem = item;
  fillForm({
    title: item.title || item.subject || "", category: item.category || "Personal",
    priority: item.priority || "Medium", dueDate: item.due_date || "",
    description: `From ${item.sender || "unknown sender"}: ${item.subject || ""}`.trim(),
  });
  $("dialog-eyebrow").textContent = `FROM ${item.account_email || "EMAIL"}`.toUpperCase();
  $("dialog-title").textContent = "Review & add";
  $("save-task").textContent = "Add to tasks";
  $("dialog-extra").classList.add("hidden");
  dialog.showModal();
  $("task-title").focus();
}

async function submitTask(event) {
  event.preventDefault();
  const form = new FormData(event.currentTarget);
  const title = String(form.get("title")).trim();
  if (!title) return;

  const body = {
    title,
    category: form.get("category"),
    priority: form.get("priority"),
    due_date: form.get("dueDate") || null,
    description: String(form.get("description") || "").trim() || null,
  };
  const saveButton = $("save-task");
  saveButton.disabled = true;

  try {
    if (reviewItem) {
      await api(`/inbox/${reviewItem.id}/accept`, { method: "POST", body: JSON.stringify(body) });
      dialog.close();
      toast("Added to your tasks");
      await Promise.all([loadTasks(), loadInbox(), refreshInboxCount()]);
    } else if (editingId) {
      const updated = fromApi(await api(`/tasks/${editingId}`, { method: "PUT", body: JSON.stringify(body) }));
      tasks = tasks.map(t => t.id === updated.id ? updated : t);
      dialog.close();
      render();
    } else {
      const saved = fromApi(await api("/tasks", { method: "POST", body: JSON.stringify(body) }));
      tasks.unshift(saved);
      activeFilter = "all";
      document.querySelectorAll("#filter-row .filter-chip").forEach(chip =>
        chip.classList.toggle("selected", chip.dataset.filter === "all"));
      dialog.close();
      setView("tasks");
      render();
    }
  } catch (error) {
    console.error(error);
    toast(error.message || "Could not save task. Check your backend.", true);
  } finally {
    saveButton.disabled = false;
  }
}

async function deleteEditingTask() {
  const task = tasks.find(t => t.id === editingId);
  if (!task || !confirm(`Delete "${task.title}"? This can't be undone.`)) return;
  try {
    await api(`/tasks/${task.id}`, { method: "DELETE" });
    tasks = tasks.filter(t => t.id !== task.id);
    dialog.close();
    render();
    toast("Task deleted");
  } catch (error) {
    toast(error.message, true);
  }
}

async function breakDownEditingTask() {
  const task = tasks.find(t => t.id === editingId);
  if (!task) return;
  if (task.steps.length && !confirm("This replaces the task's current steps. Continue?")) return;
  const button = $("breakdown-task");
  button.disabled = true;
  button.textContent = "✧ Thinking…";
  try {
    const { task: updated, source } = await api(`/tasks/${task.id}/breakdown`, { method: "POST" });
    const saved = fromApi(updated);
    tasks = tasks.map(t => t.id === saved.id ? saved : t);
    expandedSteps.add(saved.id);
    dialog.close();
    render();
    toast(source === "llm"
      ? `Added ${saved.steps.length} steps`
      : `Added ${saved.steps.length} generic steps. Connect an AI model for steps tailored to the task.`);
  } catch (error) {
    toast(error.message, true);
  } finally {
    button.disabled = false;
    button.textContent = "✧ Break into steps with AI";
  }
}

/* ------------------------------------------------------------------ inbox */

async function refreshInboxCount() {
  try {
    const summary = await api("/analytics/summary");
    $("nav-inbox-count").textContent = summary.inbox_pending;
  } catch { /* backend offline; loadTasks already warned */ }
}

async function loadInbox() {
  try {
    inboxItems = await api(`/inbox?status=${inboxStatus}`);
    renderInbox();
  } catch (error) {
    toast(error.message, true);
  }
}

const INBOX_EMPTY = {
  pending: ["Nothing to review", "Scan your accounts to pull tasks out of your email."],
  accepted: ["Nothing added yet", "Items you add from your inbox will show up here."],
  dismissed: ["Nothing dismissed", "Items you dismiss will show up here."],
};

function renderInbox() {
  const list = $("inbox-list");
  list.innerHTML = "";
  inboxItems.forEach(item => {
    const row = el("div", "inbox-item");
    const info = el("div");
    info.append(el("div", "inbox-title", item.title || item.subject || "(no subject)"));
    const received = item.received_at ? ` · ${formatDate(item.received_at)}` : "";
    info.append(el("div", "inbox-sub", `${item.sender || "Unknown sender"} · ${item.account_email || ""}${received}`));
    if (item.reason) info.append(el("div", "inbox-reason", item.reason));

    const tags = el("div", "inbox-tags");
    tags.append(el("span", `priority ${(item.priority || "Medium").toLowerCase()}`, item.priority || "Medium"));
    tags.append(el("span", "pill", item.category || "Personal"));
    if (item.due_date) tags.append(el("span", "pill", `Due ${formatDate(item.due_date)}`));
    if (item.confidence < 0.6) tags.append(el("span", "pill warn", "Not sure, please check"));
    if (item.is_duplicate) tags.append(el("span", "pill warn", "Possible duplicate"));
    if (item.analysed_by === "rules") tags.append(el("span", "pill", "Keyword match"));
    info.append(tags);

    const actions = el("div", "inbox-actions");
    if (item.status === "accepted") {
      actions.append(el("span", "pill source", "Added ✓"));
    } else {
      const review = el("button", "primary-button", "Review & add");
      review.type = "button";
      review.addEventListener("click", () => openReviewDialog(item));
      actions.append(review);
      if (item.status === "pending") {
        const dismiss = el("button", "secondary-button", "Dismiss");
        dismiss.type = "button";
        dismiss.addEventListener("click", async () => {
          try {
            await api(`/inbox/${item.id}/dismiss`, { method: "POST" });
            await Promise.all([loadInbox(), refreshInboxCount()]);
          } catch (error) { toast(error.message, true); }
        });
        actions.append(dismiss);
      }
    }
    row.append(info, actions);
    list.appendChild(row);
  });

  const [title, text] = INBOX_EMPTY[inboxStatus];
  $("inbox-empty-title").textContent = title;
  $("inbox-empty-text").textContent = text;
  $("inbox-empty").classList.toggle("hidden", inboxItems.length > 0);
  $("accept-confident").classList.toggle("hidden", inboxStatus !== "pending");
}

async function acceptConfident() {
  try {
    const { added } = await api("/inbox/accept-confident", { method: "POST" });
    toast(added ? `Added ${added} task${added === 1 ? "" : "s"}. Uncertain and duplicate items are left for you.`
                : "No confident, non-duplicate items to add.");
    await Promise.all([loadTasks(), loadInbox(), refreshInboxCount()]);
  } catch (error) { toast(error.message, true); }
}

/* ------------------------------------------------------------------ accounts + scanning */

async function loadAccounts() {
  try {
    accounts = await api("/gmail/accounts");
    renderAccounts();
  } catch (error) { toast(error.message, true); }
}

function formatDateTime(value) {
  return value ? new Date(value).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" }) : "never";
}

async function connectGmail() {
  try {
    const { auth_url } = await api("/gmail/connect");
    window.location.href = auth_url;
  } catch (error) { toast(error.message, true); }
}

function renderAccounts() {
  const list = $("account-list");
  list.innerHTML = "";
  accounts.forEach(account => {
    const row = el("div", "account-row");
    const info = el("div", "account-info");
    info.append(el("strong", "", account.email));
    info.append(el("small", "", `Last scanned ${formatDateTime(account.last_scanned_at)}`));
    if (account.last_error) info.append(el("small", "error", account.last_error));
    row.append(el("div", "avatar", account.email[0].toUpperCase()), info);

    if (account.last_error) {
      const reconnect = el("button", "secondary-button", "Reconnect");
      reconnect.type = "button";
      reconnect.addEventListener("click", connectGmail);
      row.append(reconnect);
    }
    const remove = el("button", "secondary-button danger", "Disconnect");
    remove.type = "button";
    remove.addEventListener("click", async () => {
      if (!confirm(`Disconnect ${account.email}? Its scanned emails are removed; tasks you already added stay.`)) return;
      try {
        await api(`/gmail/accounts/${account.id}`, { method: "DELETE" });
        await Promise.all([loadAccounts(), refreshInboxCount()]);
        toast("Account disconnected");
      } catch (error) { toast(error.message, true); }
    });
    row.append(remove);
    list.appendChild(row);
  });
  $("accounts-empty").classList.toggle("hidden", accounts.length > 0);
}

async function loadAiStatus() {
  try {
    const status = await api("/ai/status");
    $("ai-status-text").textContent = status.available
      ? `${status.model} · ${status.detail}`
      : `${status.detail} Until then Daywell uses simple rules instead of AI.`;
  } catch { $("ai-status-text").textContent = "Could not reach the backend."; }
}

function paintScanStatus(state) {
  const text = $("scan-status");
  if (state.running) {
    text.textContent = state.total
      ? `Scanning… ${state.scanned} of ${state.total} emails`
      : "Scanning… looking for new emails";
  } else if (state.finished_at) {
    const found = state.total === 0
      ? "No new emails to analyse."
      : `Analysed ${state.new_items} new email${state.new_items === 1 ? "" : "s"}; ${state.actionable} look actionable.`;
    text.textContent = state.errors.length ? `${found} Problems: ${state.errors.join(" | ")}` : found;
  }
  $("scan-now").disabled = state.running;
  $("open-add-task").disabled = state.running && currentView === "inbox";
}

async function pollScan() {
  clearTimeout(scanTimer);
  try {
    const state = await api("/gmail/scan/status");
    paintScanStatus(state);
    if (state.running) {
      scanTimer = setTimeout(pollScan, 1500);
    } else {
      if (state.finished_at) {
        await Promise.all([loadAccounts(), loadInbox(), refreshInboxCount()]);
      }
    }
  } catch { /* ignore transient errors */ }
}

async function startScan() {
  if (!accounts.length) await loadAccounts();
  if (!accounts.length) {
    toast("Connect a Gmail account first.", true);
    setView("accounts");
    return;
  }
  try {
    await api(`/gmail/scan?days=${$("scan-days").value}`, { method: "POST" });
    paintScanStatus({ running: true, scanned: 0, total: 0, errors: [] });
    pollScan();
  } catch (error) {
    toast(error.message, true);
    if (error.message.includes("already running")) pollScan();
  }
}

/* ------------------------------------------------------------------ views */

const VIEW_COPY = {
  overview: ["A calmer way to get things done.", "A clear view of what matters today.", "Overview", "＋ Add task"],
  tasks: ["All your tasks, in one place.", "Filter, review and update your tasks.", "My tasks", "＋ Add task"],
  inbox: ["Everything that needs you.", "Review tasks found in your email before they join your list.", "Inbox", "↻ Scan accounts"],
  accounts: ["Your connected inboxes.", "Connect Gmail accounts and let Daywell look for tasks.", "Accounts", "＋ Connect Gmail"],
};

function setView(view) {
  currentView = view;
  const [title, subtitle, crumb, button] = VIEW_COPY[view];
  const isTaskView = view === "overview" || view === "tasks";
  $("page-title").textContent = title;
  $("page-subtitle").textContent = subtitle;
  $("breadcrumb-current").textContent = crumb;
  $("open-add-task").textContent = button;
  $("open-add-task").disabled = false;
  $("task-section-title").textContent = view === "tasks" ? "All tasks" : "Today's focus";
  $("stats-grid").classList.toggle("hidden", !isTaskView);
  $("content-grid").classList.toggle("hidden", !isTaskView);
  $("view-inbox").classList.toggle("hidden", view !== "inbox");
  $("view-accounts").classList.toggle("hidden", view !== "accounts");
  document.querySelectorAll(".nav-link").forEach(link => link.classList.toggle("active", link.dataset.view === view));

  if (isTaskView) renderTasks();
  if (view === "inbox") { loadInbox(); loadAccounts(); pollScan(); }
  if (view === "accounts") { loadAccounts(); loadAiStatus(); pollScan(); }
}

function primaryAction() {
  if (currentView === "inbox") return startScan();
  if (currentView === "accounts") return connectGmail();
  return openTaskDialog();
}

function showLogin(message) {
  $("app-shell").classList.add("hidden");
  $("login-screen").classList.remove("hidden");
  const box = $("login-error");
  box.textContent = message || "";
  box.classList.toggle("hidden", !message);
}

function handleOAuthReturn() {
  const params = new URLSearchParams(location.search);
  const login = params.get("login");
  const gmail = params.get("gmail");
  if (!login && !gmail) return { login: null, gmail: false };
  history.replaceState(null, "", location.pathname);
  if (gmail === "connected") {
    toast(`Connected ${params.get("email") || "Gmail account"}. Run a scan to find tasks.`);
  } else if (gmail) {
    toast(`Gmail sign-in did not finish${params.get("message") ? `: ${params.get("message")}` : "."}`, true);
  }
  return { login: login ? (params.get("message") || "Sign-in did not finish. Please try again.") : null, gmail: Boolean(gmail) };
}

function startApp(user) {
  $("login-screen").classList.add("hidden");
  $("app-shell").classList.remove("hidden");
  const label = user.name || user.email;
  $("user-name").textContent = label;
  $("user-email").textContent = user.email;
  $("user-avatar").textContent = $("top-avatar").textContent = label[0].toUpperCase();
}

async function signOut() {
  try { await api("/auth/logout", { method: "POST" }); } catch { /* already signed out */ }
  location.reload();
}

function bindEvents() {
  $("today-label").textContent = new Date().toLocaleDateString("en-IN", { weekday: "short", day: "numeric", month: "short", year: "numeric" });
  $("greeting").textContent = `YOUR PERSONAL WORKSPACE · ${new Date().toLocaleDateString("en-IN", { weekday: "long" }).toUpperCase()}`;
  $("open-add-task").addEventListener("click", primaryAction);
  $("empty-add-task").addEventListener("click", () => openTaskDialog());
  $("close-dialog").addEventListener("click", () => dialog.close());
  $("cancel-dialog").addEventListener("click", () => dialog.close());
  $("task-form").addEventListener("submit", submitTask);
  $("delete-task").addEventListener("click", deleteEditingTask);
  $("breakdown-task").addEventListener("click", breakDownEditingTask);
  $("view-all-tasks").addEventListener("click", () => setView("tasks"));
  $("ai-refresh").addEventListener("click", () => loadRecommendation(true));
  $("accept-confident").addEventListener("click", acceptConfident);
  $("scan-now").addEventListener("click", startScan);
  $("logout").addEventListener("click", signOut);
  $("top-avatar").title = "Sign out";
  $("top-avatar").style.cursor = "pointer";
  $("top-avatar").addEventListener("click", () => { if (confirm("Sign out of Daywell?")) signOut(); });  // also works on mobile

  document.querySelectorAll("#filter-row .filter-chip").forEach(chip => {
    chip.addEventListener("click", () => {
      activeFilter = chip.dataset.filter;
      document.querySelectorAll("#filter-row .filter-chip").forEach(item => item.classList.toggle("selected", item === chip));
      renderTasks();
    });
  });

  document.querySelectorAll("#inbox-filter-row .filter-chip").forEach(chip => {
    chip.addEventListener("click", () => {
      inboxStatus = chip.dataset.inboxStatus;
      document.querySelectorAll("#inbox-filter-row .filter-chip").forEach(item => item.classList.toggle("selected", item === chip));
      loadInbox();
    });
  });

  document.querySelectorAll(".nav-link").forEach(link => {
    link.addEventListener("click", () => setView(link.dataset.view));
  });
}

async function init() {
  $("google-login").addEventListener("click", () => { window.location.href = `${API}/auth/login`; });
  const returned = handleOAuthReturn();

  let user;
  try {
    const response = await fetch(`${API}/auth/me`, { credentials: "include" });
    if (response.status === 401) return showLogin(returned.login);
    if (!response.ok) throw new Error();
    user = await response.json();
  } catch {
    return showLogin("Could not reach Daywell's backend. Is it running?");
  }

  startApp(user);
  bindEvents();
  loadTasks();
  refreshInboxCount();
  if (returned.gmail) setView("accounts");
}

init();
