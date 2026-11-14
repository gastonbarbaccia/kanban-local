"use strict";

// ---------------------------------------------------------------------------
// Utilidades de semana ISO (AAAA-Wnn)
// ---------------------------------------------------------------------------
const DAY = 86400000;

function isoWeekOfUTC(d) {
  const t = new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate()));
  const day = t.getUTCDay() || 7;
  t.setUTCDate(t.getUTCDate() + 4 - day); // jueves de esa semana
  const yearStart = new Date(Date.UTC(t.getUTCFullYear(), 0, 1));
  const week = Math.ceil(((t - yearStart) / DAY + 1) / 7);
  return `${t.getUTCFullYear()}-W${String(week).padStart(2, "0")}`;
}

function currentWeek() {
  const n = new Date();
  return isoWeekOfUTC(new Date(Date.UTC(n.getFullYear(), n.getMonth(), n.getDate())));
}

function mondayOf(week) {
  const [y, w] = week.split("-W").map(Number);
  const jan4 = new Date(Date.UTC(y, 0, 4));
  const day = jan4.getUTCDay() || 7;
  const monday = new Date(jan4);
  monday.setUTCDate(jan4.getUTCDate() - day + 1 + (w - 1) * 7);
  return monday;
}

function shiftWeek(week, delta) {
  const m = mondayOf(week);
  m.setUTCDate(m.getUTCDate() + 7 * delta);
  return isoWeekOfUTC(m);
}

function weekRangeLabel(week) {
  const mon = mondayOf(week);
  const sun = new Date(mon.getTime() + 6 * DAY);
  const fmt = (d, opts) => d.toLocaleDateString("es-AR", { timeZone: "UTC", ...opts });
  const sameMonth = mon.getUTCMonth() === sun.getUTCMonth();
  const left = sameMonth ? fmt(mon, { day: "numeric" }) : fmt(mon, { day: "numeric", month: "short" });
  return `${left} – ${fmt(sun, { day: "numeric", month: "short", year: "numeric" })}`;
}

// ---------------------------------------------------------------------------
// Estado
// ---------------------------------------------------------------------------
const state = {
  me: null,
  week: currentWeek(),
  tasks: [],
  onlyMine: false,
  editingId: null,
  draggingId: null,
  draggingCol: null,
  columns: [],
  editingCol: null,
};

const $ = (sel) => document.querySelector(sel);
const PRIORIDAD_LABEL = { alta: "Alta", media: "Media", baja: "Baja" };

// ---------------------------------------------------------------------------
// API
// ---------------------------------------------------------------------------
async function api(method, path, body) {
  let res;
  try {
    res = await fetch(path, {
      method,
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-Requested-With": "kanban-semanal" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch (e) {
    // Si la sesión de IAP venció, el fetch suele fallar por la redirección al login.
    throw new Error("No se pudo conectar. Si la sesión venció, recargá la página.");
  }
  if (res.status === 204) return null;
  let data = null;
  try { data = await res.json(); } catch (_) { /* sin cuerpo JSON */ }
  if (!res.ok) {
    let msg = `Error ${res.status}`;
    if (data && typeof data.detail === "string") msg = data.detail;
    else if (data && Array.isArray(data.detail) && data.detail[0]) {
      msg = data.detail.map((d) => d.msg.replace(/^Value error, /, "")).join(". ");
    }
    throw new Error(msg);
  }
  return data;
}

function showBanner(msg, kind = "error") {
  const b = $("#banner");
  b.textContent = msg;
  b.className = `banner ${kind}`;
  b.hidden = false;
  clearTimeout(showBanner._t);
  showBanner._t = setTimeout(() => { b.hidden = true; }, 5000);
}

// ---------------------------------------------------------------------------
// Render
// ---------------------------------------------------------------------------
function visibleTasks() {
  return state.tasks.filter((t) => !state.onlyMine || t.responsable === state.me);
}

function shortName(email) {
  return email ? email.split("@")[0] : "Sin asignar";
}

function initials(email) {
  if (!email) return "?";
  const parts = email.split("@")[0].split(/[._-]+/).filter(Boolean);
  return ((parts[0] || "?")[0] + (parts[1] ? parts[1][0] : "")).toUpperCase();
}

function el(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined) n.textContent = text; // siempre textContent: sin riesgo de XSS
  return n;
}

function renderCard(t) {
  const card = el("article", `card p-${t.prioridad}`);
  card.draggable = true;
  card.dataset.id = t.id;
  card.tabIndex = 0;

  const top = el("div", "card-top");
  top.append(el("span", `prio prio-${t.prioridad}`, PRIORIDAD_LABEL[t.prioridad] || t.prioridad));
  card.append(top);

  card.append(el("h3", "card-title", t.titulo));
  if (t.descripcion) card.append(el("p", "card-desc", t.descripcion));

  const foot = el("div", "card-foot");
  const who = el("span", `who ${t.responsable ? "" : "unassigned"}`);
  who.append(el("span", "avatar", initials(t.responsable)), el("span", "", shortName(t.responsable)));
  who.title = t.responsable || "Sin asignar";
  foot.append(who);
  if (t.comentarios > 0) {
    const c = el("span", "comment-badge", `💬 ${t.comentarios}`);
    c.title = `${t.comentarios} comentario(s)`;
    foot.append(c);
  }
  card.append(foot);

  card.addEventListener("click", () => openDialog(t));
  card.addEventListener("keydown", (e) => { if (e.key === "Enter") openDialog(t); });
  card.addEventListener("dragstart", (e) => {
    state.draggingId = t.id;
    card.classList.add("dragging");
    e.dataTransfer.effectAllowed = "move";
    e.dataTransfer.setData("text/plain", t.id);
  });
  card.addEventListener("dragend", () => {
    state.draggingId = null;
    card.classList.remove("dragging");
    document.querySelectorAll(".cards.over").forEach((c) => c.classList.remove("over"));
  });
  return card;
}

function isFinal(colId) {
  const c = state.columns.find((x) => x.id === colId);
  return !!(c && c.final);
}

function renderColumn(col, tasks) {
  const section = el("section", `column glass c-${col.color}${col.final ? " final" : ""}`);
  section.dataset.col = col.id;

  const header = el("header", "col-head");
  header.draggable = true;
  header.title = "Arrastrá para cambiar el orden de la columna";
  const handle = el("span", "col-handle", "⋮⋮");
  handle.setAttribute("aria-hidden", "true");
  const name = el("h2", "col-name", col.nombre);
  const list = tasks.filter((t) => t.estado === col.id).sort((a, b) => (a.orden || 0) - (b.orden || 0));
  const count = el("span", "count", String(list.length));
  const add = el("button", "col-btn", "+");
  add.type = "button";
  add.title = `Nueva tarea en "${col.nombre}"`;
  add.setAttribute("aria-label", add.title);
  add.addEventListener("click", () => openDialog(null, col.id));
  const menu = el("button", "col-btn", "⋯");
  menu.type = "button";
  menu.title = "Editar columna";
  menu.setAttribute("aria-label", `Editar columna ${col.nombre}`);
  menu.addEventListener("click", () => openColumnDialog(col));
  header.append(handle, name, count, add, menu);

  header.addEventListener("dragstart", (e) => {
    state.draggingCol = col.id;
    section.classList.add("col-dragging");
    e.dataTransfer.effectAllowed = "move";
    e.dataTransfer.setData("text/plain", `col:${col.id}`);
  });
  header.addEventListener("dragend", () => {
    state.draggingCol = null;
    section.classList.remove("col-dragging");
    clearColumnMarks();
  });

  const cards = el("div", "cards");
  cards.dataset.drop = col.id;
  cards.replaceChildren(...list.map(renderCard));
  if (!list.length) cards.append(el("p", "empty", "Sin tareas"));
  attachCardDrop(cards);

  section.append(header, cards);
  attachColumnDrop(section);
  return section;
}

function render() {
  $("#weekTitle").textContent = `Semana ${Number(state.week.split("-W")[1])}`;
  $("#weekRange").textContent = weekRangeLabel(state.week);
  $("#todayWeek").disabled = state.week === currentWeek();

  const tasks = visibleTasks();
  const board = $("#board");
  const cols = state.columns.map((c) => renderColumn(c, tasks));

  const addCol = el("button", "add-column glass", "+ Agregar columna");
  addCol.type = "button";
  addCol.addEventListener("click", () => openColumnDialog(null));
  board.replaceChildren(...cols, addCol);
  // Columnas iguales + una franja angosta para "Agregar columna" (CSSOM: permitido por la CSP).
  board.style.gridTemplateColumns = `repeat(${cols.length}, minmax(270px, 1fr)) 190px`;

  // Sugerencias de responsables: yo + personas que ya aparecen en las tareas.
  const people = new Set([state.me, ...state.tasks.map((t) => t.responsable)].filter(Boolean));
  $("#peopleList").replaceChildren(...[...people].sort().map((p) => { const o = el("option"); o.value = p; return o; }));
}

async function load() {
  try {
    const [columns, tasks] = await Promise.all([
      api("GET", "/api/columns"),
      api("GET", `/api/tasks?semana=${encodeURIComponent(state.week)}`),
    ]);
    state.columns = columns;
    state.tasks = tasks;
    render();
  } catch (e) {
    showBanner(e.message);
  }
}

// ---------------------------------------------------------------------------
// Drag & drop de tarjetas entre columnas
// ---------------------------------------------------------------------------
function dropIndex(container, y) {
  const cards = [...container.querySelectorAll(".card:not(.dragging)")];
  for (let i = 0; i < cards.length; i++) {
    const r = cards[i].getBoundingClientRect();
    if (y < r.top + r.height / 2) return { index: i, cards };
  }
  return { index: cards.length, cards };
}

function attachCardDrop(container) {
  container.addEventListener("dragover", (e) => {
    if (!state.draggingId) return; // si se arrastra una columna, lo maneja la columna
    e.preventDefault();
    e.dataTransfer.dropEffect = "move";
    container.classList.add("over");
  });
  container.addEventListener("dragleave", (e) => {
    if (!container.contains(e.relatedTarget)) container.classList.remove("over");
  });
  container.addEventListener("drop", async (e) => {
    if (!state.draggingId) return;
    e.preventDefault();
    e.stopPropagation();
    container.classList.remove("over");
    const task = state.tasks.find((t) => t.id === state.draggingId);
    if (!task) return;

    const estado = container.dataset.drop;
    const { index, cards } = dropIndex(container, e.clientY);
    const byId = (cid) => state.tasks.find((t) => t.id === cid);
    const prev = index > 0 ? byId(cards[index - 1].dataset.id) : null;
    const next = index < cards.length ? byId(cards[index].dataset.id) : null;
    let orden;
    if (prev && next) orden = ((prev.orden || 0) + (next.orden || 0)) / 2;
    else if (prev) orden = (prev.orden || 0) + 1000;
    else if (next) orden = (next.orden || 0) - 1000;
    else orden = 1000;

    if (task.estado === estado && task.orden === orden) return;
    const before = { estado: task.estado, orden: task.orden };
    Object.assign(task, { estado, orden }); // actualización optimista
    render();
    try {
      const updated = await api("PATCH", `/api/tasks/${task.id}`, { estado, orden });
      Object.assign(task, updated);
    } catch (err) {
      Object.assign(task, before);
      render();
      showBanner(err.message);
    }
  });
}

// ---------------------------------------------------------------------------
// Drag & drop de columnas (reordenar)
// ---------------------------------------------------------------------------
function clearColumnMarks() {
  document.querySelectorAll(".drop-before, .drop-after").forEach((n) => n.classList.remove("drop-before", "drop-after"));
}

function attachColumnDrop(section) {
  section.addEventListener("dragover", (e) => {
    if (!state.draggingCol || state.draggingCol === section.dataset.col) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = "move";
    const r = section.getBoundingClientRect();
    const after = e.clientX > r.left + r.width / 2;
    clearColumnMarks();
    section.classList.add(after ? "drop-after" : "drop-before");
  });
  section.addEventListener("drop", async (e) => {
    if (!state.draggingCol || state.draggingCol === section.dataset.col) return;
    e.preventDefault();
    const after = section.classList.contains("drop-after");
    clearColumnMarks();
    const ids = state.columns.map((c) => c.id).filter((id) => id !== state.draggingCol);
    let idx = ids.indexOf(section.dataset.col) + (after ? 1 : 0);
    ids.splice(idx, 0, state.draggingCol);
    await saveColumnOrder(ids);
  });
}

async function saveColumnOrder(ids) {
  const before = state.columns;
  state.columns = ids.map((id) => before.find((c) => c.id === id));
  render(); // optimista
  try {
    state.columns = await api("PUT", "/api/columns/order", { ids });
    render();
  } catch (err) {
    state.columns = before;
    render();
    showBanner(err.message);
    load();
  }
}

// ---------------------------------------------------------------------------
// Diálogo de columna (crear / renombrar / color / eliminar / mover)
// ---------------------------------------------------------------------------
const COLORS = [
  ["azul", "Azul"], ["celeste", "Celeste"], ["verde", "Verde"], ["ambar", "Ámbar"], ["naranja", "Naranja"],
  ["rojo", "Rojo"], ["rosa", "Rosa"], ["violeta", "Violeta"], ["gris", "Gris"],
];

function buildSwatches() {
  $("#swatches").replaceChildren(...COLORS.map(([key, label]) => {
    const lab = el("label", `swatch c-${key}`);
    lab.title = label;
    const input = el("input");
    input.type = "radio";
    input.name = "color";
    input.value = key;
    input.setAttribute("aria-label", label);
    lab.append(input, el("span", "dot"));
    return lab;
  }));
}

function openColumnDialog(col) {
  const form = $("#columnForm");
  form.reset();
  state.editingCol = col ? col.id : null;
  $("#columnError").hidden = true;
  $("#columnDialogTitle").textContent = col ? "Editar columna" : "Nueva columna";
  form.nombre.value = col ? col.nombre : "";
  const color = col ? col.color : COLORS[state.columns.length % COLORS.length][0];
  form.querySelector(`input[name="color"][value="${color}"]`).checked = true;
  form.final.checked = !!(col && col.final);
  const del = $("#deleteColumn");
  del.hidden = !col;
  del.dataset.confirm = "";
  del.textContent = "Eliminar columna";
  const idx = col ? state.columns.findIndex((c) => c.id === col.id) : -1;
  $("#moveLeft").hidden = !col;
  $("#moveRight").hidden = !col;
  $("#moveLeft").disabled = idx <= 0;
  $("#moveRight").disabled = idx < 0 || idx >= state.columns.length - 1;
  $("#columnDialog").showModal();
  form.nombre.focus();
}

function showColumnError(msg) {
  $("#columnError").textContent = msg;
  $("#columnError").hidden = false;
}

async function saveColumn(e) {
  e.preventDefault();
  const form = $("#columnForm");
  const payload = {
    nombre: form.nombre.value.trim(),
    color: (form.querySelector('input[name="color"]:checked') || {}).value || "gris",
    final: form.final.checked,
  };
  if (!payload.nombre) return showColumnError("El nombre es obligatorio.");
  try {
    if (state.editingCol) await api("PATCH", `/api/columns/${state.editingCol}`, payload);
    else await api("POST", "/api/columns", payload);
    $("#columnDialog").close();
    await load();
  } catch (err) {
    showColumnError(err.message);
  }
}

async function deleteColumn() {
  const btn = $("#deleteColumn");
  if (!btn.dataset.confirm) {
    btn.dataset.confirm = "1";
    btn.textContent = "¿Confirmar eliminación?";
    return;
  }
  try {
    await api("DELETE", `/api/columns/${state.editingCol}`);
    $("#columnDialog").close();
    await load();
  } catch (err) {
    btn.dataset.confirm = "";
    btn.textContent = "Eliminar columna";
    showColumnError(err.message);
  }
}

async function moveColumn(delta) {
  const ids = state.columns.map((c) => c.id);
  const i = ids.indexOf(state.editingCol);
  const j = i + delta;
  if (i < 0 || j < 0 || j >= ids.length) return;
  [ids[i], ids[j]] = [ids[j], ids[i]];
  $("#columnDialog").close();
  await saveColumnOrder(ids);
}

// ---------------------------------------------------------------------------
// Diálogo crear / editar
// ---------------------------------------------------------------------------
function openDialog(task, colId) {
  const form = $("#taskForm");
  form.reset();
  form.estado.replaceChildren(...state.columns.map((c) => { const o = el("option", "", c.nombre); o.value = c.id; return o; }));
  $("#formError").hidden = true;
  state.editingId = task ? task.id : null;
  $("#dialogTitle").textContent = task ? "Editar tarea" : "Nueva tarea";
  $("#deleteTask").hidden = !task;
  $("#deleteTask").textContent = "Eliminar";
  $("#deleteTask").dataset.confirm = "";

  if (task) {
    form.titulo.value = task.titulo || "";
    form.descripcion.value = task.descripcion || "";
    form.responsable.value = task.responsable || "";
    form.prioridad.value = task.prioridad || "media";
    form.estado.value = task.estado;
    const fmt = (s) => (s ? new Date(s).toLocaleString("es-AR") : "");
    $("#taskMeta").textContent =
      `Creada por ${task.creadoPor} el ${fmt(task.creadoEn)} · Última modificación: ${task.modificadoPor} el ${fmt(task.modificadoEn)}`;
  } else {
    form.responsable.value = state.me || "";
    form.estado.value = colId || (state.columns[0] && state.columns[0].id) || "";
    $("#taskMeta").textContent = "";
  }

  // Comentarios: solo para tareas ya guardadas
  $("#commentsSection").hidden = !task;
  $("#commentsDisabled").hidden = !!task;
  $("#commentText").value = "";
  updateCommentInput();
  $("#commentList").replaceChildren();
  $("#commentsCount").textContent = task ? String(task.comentarios || 0) : "0";
  if (task) loadComments(task.id);

  $("#taskDialog").showModal();
  if (!task) form.titulo.focus();
}

// ---------------------------------------------------------------------------
// Comentarios (más nuevo arriba, más viejo abajo)
// ---------------------------------------------------------------------------
function relativeTime(iso) {
  const diff = (Date.now() - new Date(iso).getTime()) / 1000;
  if (diff < 45) return "hace un momento";
  if (diff < 3600) return `hace ${Math.round(diff / 60)} min`;
  if (diff < 86400) return `hace ${Math.round(diff / 3600)} h`;
  if (diff < 7 * 86400) {
    const d = Math.round(diff / 86400);
    return d === 1 ? "ayer" : `hace ${d} días`;
  }
  return new Date(iso).toLocaleDateString("es-AR", { day: "numeric", month: "short", year: "numeric" });
}

function renderComments(taskId, comments) {
  $("#commentsCount").textContent = String(comments.length);
  const list = $("#commentList");
  if (!comments.length) {
    list.replaceChildren(el("li", "comment-empty", "Todavía no hay comentarios."));
    return;
  }
  list.replaceChildren(...comments.map((c) => {
    const li = el("li", "comment");
    li.append(el("span", "avatar", initials(c.autor)));
    const body = el("div", "comment-body");
    const head = el("div", "comment-head");
    head.append(el("strong", "", c.autor));
    const when = el("time", "comment-time", relativeTime(c.creadoEn));
    when.dateTime = c.creadoEn;
    when.title = new Date(c.creadoEn).toLocaleString("es-AR");
    head.append(when);
    if (c.autor === state.me) {
      const del = el("button", "link-btn", "Eliminar");
      del.type = "button";
      del.addEventListener("click", async () => {
        if (!del.dataset.confirm) { del.dataset.confirm = "1"; del.textContent = "¿Seguro?"; return; }
        try {
          await api("DELETE", `/api/tasks/${taskId}/comments/${c.id}`);
          state.commentsChanged = true;
          await loadComments(taskId);
        } catch (err) { showFormError(err.message); }
      });
      head.append(del);
    }
    body.append(head, el("p", "comment-text", c.texto));
    li.append(body);
    return li;
  }));
}

async function loadComments(taskId) {
  try {
    const comments = await api("GET", `/api/tasks/${taskId}/comments`);
    if (state.editingId === taskId) renderComments(taskId, comments);
  } catch (err) {
    showFormError(err.message);
  }
}

function updateCommentInput() {
  const len = $("#commentText").value.trim().length;
  $("#sendComment").disabled = len === 0;
  $("#commentChars").textContent = len > 2500 ? `${len}/3000` : "";
}

async function sendComment() {
  const text = $("#commentText").value.trim();
  const taskId = state.editingId;
  if (!text || !taskId) return;
  $("#sendComment").disabled = true;
  try {
    await api("POST", `/api/tasks/${taskId}/comments`, { texto: text });
    $("#commentText").value = "";
    updateCommentInput();
    state.commentsChanged = true;
    await loadComments(taskId);
    $("#commentList").scrollIntoView({ block: "nearest", behavior: "smooth" });
  } catch (err) {
    showFormError(err.message);
    updateCommentInput();
  }
}

function showFormError(msg) {
  $("#formError").textContent = msg;
  $("#formError").hidden = false;
}

async function saveDialog(e) {
  e.preventDefault();
  const form = $("#taskForm");
  const payload = {
    titulo: form.titulo.value.trim(),
    descripcion: form.descripcion.value,
    responsable: form.responsable.value.trim(),
    prioridad: form.prioridad.value,
    estado: form.estado.value,
  };
  if (!payload.titulo) {
    $("#formError").textContent = "El título es obligatorio.";
    $("#formError").hidden = false;
    return;
  }
  try {
    if (state.editingId) {
      await api("PATCH", `/api/tasks/${state.editingId}`, payload);
    } else {
      const sameCol = state.tasks.filter((t) => t.estado === payload.estado);
      const maxOrden = sameCol.reduce((m, t) => Math.max(m, t.orden || 0), 0);
      await api("POST", "/api/tasks", { ...payload, semana: state.week, orden: maxOrden + 1000 });
    }
    $("#taskDialog").close();
    await load();
  } catch (err) {
    $("#formError").textContent = err.message;
    $("#formError").hidden = false;
  }
}

async function deleteCurrent() {
  const btn = $("#deleteTask");
  if (!btn.dataset.confirm) { // doble clic para confirmar, sin diálogos del navegador
    btn.dataset.confirm = "1";
    btn.textContent = "¿Confirmar eliminación?";
    return;
  }
  try {
    await api("DELETE", `/api/tasks/${state.editingId}`);
    $("#taskDialog").close();
    await load();
  } catch (err) {
    $("#formError").textContent = err.message;
    $("#formError").hidden = false;
  }
}

async function movePending() {
  const btn = $("#movePending");
  if (!btn.dataset.confirm) {
    btn.dataset.confirm = "1";
    btn.textContent = "Clic de nuevo para confirmar";
    setTimeout(() => { btn.dataset.confirm = ""; btn.textContent = "Pasar pendientes a la semana siguiente →"; }, 4000);
    return;
  }
  btn.dataset.confirm = "";
  btn.textContent = "Pasar pendientes a la semana siguiente →";
  try {
    const hacia = shiftWeek(state.week, 1);
    const r = await api("POST", "/api/tasks/move-pending", { desde: state.week, hacia });
    showBanner(`${r.movidas} tarea(s) movidas a la semana ${Number(hacia.split("-W")[1])}.`, "ok");
    await load();
  } catch (err) {
    showBanner(err.message);
  }
}

// ---------------------------------------------------------------------------
// Inicio
// ---------------------------------------------------------------------------
function goTo(week) {
  state.week = week;
  const url = new URL(location.href);
  url.searchParams.set("semana", week);
  history.replaceState(null, "", url);
  load();
}

async function init() {
  const fromUrl = new URL(location.href).searchParams.get("semana");
  if (fromUrl && /^\d{4}-W\d{2}$/.test(fromUrl)) state.week = fromUrl;

  $("#prevWeek").addEventListener("click", () => goTo(shiftWeek(state.week, -1)));
  $("#nextWeek").addEventListener("click", () => goTo(shiftWeek(state.week, 1)));
  $("#todayWeek").addEventListener("click", () => goTo(currentWeek()));
  $("#newTask").addEventListener("click", () => openDialog(null));
  $("#onlyMine").addEventListener("change", (e) => { state.onlyMine = e.target.checked; render(); });
  $("#movePending").addEventListener("click", movePending);
  $("#taskForm").addEventListener("submit", saveDialog);
  $("#cancelTask").addEventListener("click", () => $("#taskDialog").close());
  $("#deleteTask").addEventListener("click", deleteCurrent);
  $("#commentText").addEventListener("input", updateCommentInput);
  $("#commentText").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); sendComment(); }
  });
  $("#sendComment").addEventListener("click", sendComment);
  // Al cerrar el diálogo, refrescar el tablero si cambiaron comentarios (contador en tarjetas).
  $("#taskDialog").addEventListener("close", () => {
    state.editingId = null;
    if (state.commentsChanged) { state.commentsChanged = false; load(); }
  });
  const meAvatar = () => { $("#myAvatar").textContent = initials(state.me); };
  buildSwatches();
  $("#columnForm").addEventListener("submit", saveColumn);
  $("#cancelColumn").addEventListener("click", () => $("#columnDialog").close());
  $("#deleteColumn").addEventListener("click", deleteColumn);
  $("#moveLeft").addEventListener("click", () => moveColumn(-1));
  $("#moveRight").addEventListener("click", () => moveColumn(1));

  try {
    const me = await api("GET", "/api/me");
    state.me = me.email;
    $("#userEmail").textContent = me.email;
    meAvatar();
  } catch (e) {
    showBanner(e.message);
  }
  await load();
  // Refresco periódico para ver cambios de otras personas.
  setInterval(() => { if (!document.hidden && !$("#taskDialog").open && !$("#columnDialog").open && !state.draggingId && !state.draggingCol) load(); }, 30000);
}

document.addEventListener("DOMContentLoaded", init);
