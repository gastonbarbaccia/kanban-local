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
  maxUploadMb: 25,
  week: currentWeek(),
  tasks: [],
  onlyMine: false,
  editingId: null,
  draggingId: null,
  draggingCol: null,
  columns: [],
  editingCol: null,
  descAttachments: [],     // adjuntos guardados de la descripción de la tarea abierta
  draftDescFiles: [],      // archivos locales de descripción (tarea nueva sin guardar)
  stagedCommentFiles: [],  // archivos seleccionados para el comentario que se está escribiendo
  draftComments: [],       // [{ texto, files }] de una tarea nueva, se publican al guardarla
  objectUrls: [],          // URLs blob: creadas para vistas previas locales
  people: null,
  peopleAt: 0,
};

const $ = (sel) => document.querySelector(sel);
const PRIORIDAD_LABEL = { alta: "Alta", media: "Media", baja: "Baja" };
const SAFE_PREVIEW_TYPES = new Set(["image/png", "image/jpeg", "image/webp", "image/gif"]);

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
  } catch (_) {
    throw new Error("No se pudo conectar. Revisá la conexión y recargá la página.");
  }
  if (res.status === 401) {
    window.location.assign("/auth/login?next=" + encodeURIComponent(window.location.pathname));
    throw new Error("La sesión venció. Redirigiendo al inicio de sesión...");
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

async function uploadFile(path, file) {
  let res;
  try {
    res = await fetch(path, {
      method: "POST",
      credentials: "same-origin",
      headers: {
        "X-Requested-With": "kanban-semanal",
        "X-Filename": encodeURIComponent(file.name || "adjunto"),
        "Content-Type": file.type || "application/octet-stream",
      },
      body: file,
    });
  } catch (_) {
    throw new Error(`No se pudo subir "${file.name}". Revisá la conexión.`);
  }
  if (res.status === 401) {
    window.location.assign("/auth/login?next=" + encodeURIComponent(window.location.pathname));
    throw new Error("La sesión venció. Redirigiendo al inicio de sesión...");
  }
  let data = null;
  try { data = await res.json(); } catch (_) { /* sin cuerpo JSON */ }
  if (!res.ok) {
    const msg = (data && typeof data.detail === "string" && data.detail) || `Error ${res.status} al subir "${file.name}"`;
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
// Utilidades de adjuntos y vistas previas
// ---------------------------------------------------------------------------
function formatBytes(n) {
  if (!n || n < 1024) return `${n || 0} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(n < 10240 ? 1 : 0)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

function makeObjectUrl(file) {
  const u = URL.createObjectURL(file);
  state.objectUrls.push(u);
  return u;
}

function revokeAllObjectUrls() {
  for (const u of state.objectUrls) {
    try { URL.revokeObjectURL(u); } catch (_) { /* ignorar */ }
  }
  state.objectUrls = [];
}

function normalizeIncomingFiles(fileList) {
  const out = [];
  const maxBytes = state.maxUploadMb * 1024 * 1024;
  for (const raw of fileList || []) {
    if (!raw) continue;
    if (raw.size === 0) {
      showFormError(`El archivo "${raw.name || "adjunto"}" está vacío.`);
      continue;
    }
    if (raw.size > maxBytes) {
      showFormError(`"${raw.name}" supera el límite de ${state.maxUploadMb} MB.`);
      continue;
    }
    // Imágenes pegadas desde el portapapeles suelen venir como "image.png"
    let f = raw;
    if ((!raw.name || raw.name === "image.png") && raw.type && raw.type.startsWith("image/")) {
      const ext = raw.type.split("/")[1] || "png";
      const ts = new Date().toISOString().replace(/[:.]/g, "-").slice(0, 19);
      try {
        f = new File([raw], `captura-${ts}.${ext}`, { type: raw.type });
      } catch (_) {
        f = raw;
      }
    }
    out.push(f);
  }
  return out;
}

function openPreview(srcUrl, downloadUrl, name) {
  $("#previewName").textContent = name || "Vista previa";
  $("#previewImg").src = srcUrl;
  $("#previewImg").alt = name || "";
  const dl = $("#previewDownload");
  dl.href = downloadUrl || srcUrl;
  dl.setAttribute("download", name || "imagen");
  $("#previewDialog").showModal();
}

function renderSavedAttachmentChip(taskId, att, canDelete, onDeleted) {
  const inlineUrl = `/api/tasks/${taskId}/attachments/${att.id}`;
  const downloadUrl = `${inlineUrl}?download=1`;
  const chip = el("div", `att-item${att.esImagen ? " att-is-img" : ""}`);

  if (att.esImagen) {
    const thumbBtn = el("button", "att-thumb-btn");
    thumbBtn.type = "button";
    thumbBtn.title = `Ver ${att.nombre}`;
    const img = el("img", "att-thumb");
    img.src = inlineUrl;
    img.alt = att.nombre;
    img.loading = "lazy";
    thumbBtn.append(img);
    thumbBtn.addEventListener("click", () => openPreview(inlineUrl, downloadUrl, att.nombre));
    chip.append(thumbBtn);
  } else {
    chip.append(el("span", "att-icon", "📄"));
  }

  const info = el("div", "att-info");
  if (att.esImagen) {
    const nameBtn = el("button", "att-name-btn", att.nombre);
    nameBtn.type = "button";
    nameBtn.title = att.nombre;
    nameBtn.addEventListener("click", () => openPreview(inlineUrl, downloadUrl, att.nombre));
    info.append(nameBtn);
  } else {
    const link = el("a", "att-name-link", att.nombre);
    link.href = downloadUrl;
    link.title = `Descargar ${att.nombre}`;
    link.setAttribute("download", att.nombre);
    info.append(link);
  }
  info.append(el("span", "att-size", formatBytes(att.tamano)));
  chip.append(info);

  const actions = el("div", "att-actions");
  const dl = el("a", "att-action-btn", "⬇");
  dl.href = downloadUrl;
  dl.title = "Descargar archivo";
  dl.setAttribute("aria-label", `Descargar ${att.nombre}`);
  dl.setAttribute("download", att.nombre);
  actions.append(dl);

  if (canDelete) {
    const del = el("button", "att-action-btn att-del", "✕");
    del.type = "button";
    del.title = "Eliminar adjunto";
    del.setAttribute("aria-label", `Eliminar ${att.nombre}`);
    del.addEventListener("click", async () => {
      if (!del.dataset.confirm) {
        del.dataset.confirm = "1";
        del.textContent = "¿Seguro?";
        del.classList.add("confirming");
        return;
      }
      del.disabled = true;
      try {
        await api("DELETE", `/api/tasks/${taskId}/attachments/${att.id}`);
        state.attachmentsChanged = true;
        await onDeleted();
      } catch (err) {
        del.disabled = false;
        showFormError(err.message);
      }
    });
    actions.append(del);
  }

  chip.append(actions);
  return chip;
}

function renderLocalFileChip(file, subtitle, onRemove) {
  const isImg = SAFE_PREVIEW_TYPES.has(file.type);
  const chip = el("div", `att-item att-local${isImg ? " att-is-img" : ""}`);

  if (isImg) {
    const blobUrl = makeObjectUrl(file);
    const thumbBtn = el("button", "att-thumb-btn");
    thumbBtn.type = "button";
    thumbBtn.title = `Vista previa de ${file.name}`;
    const img = el("img", "att-thumb");
    img.src = blobUrl;
    img.alt = file.name;
    thumbBtn.append(img);
    thumbBtn.addEventListener("click", () => openPreview(blobUrl, blobUrl, file.name));
    chip.append(thumbBtn);
  } else {
    chip.append(el("span", "att-icon", "📎"));
  }

  const info = el("div", "att-info");
  info.append(
    el("span", "att-name-plain", file.name),
    el("span", "att-size", subtitle ? `${formatBytes(file.size)} · ${subtitle}` : formatBytes(file.size)),
  );
  chip.append(info);

  if (onRemove) {
    const actions = el("div", "att-actions");
    const rm = el("button", "att-action-btn att-del", "✕");
    rm.type = "button";
    rm.title = "Quitar archivo";
    rm.addEventListener("click", onRemove);
    actions.append(rm);
    chip.append(actions);
  }
  return chip;
}

// ---------------------------------------------------------------------------
// Adjuntos de la descripción
// ---------------------------------------------------------------------------
function renderDescAttachments() {
  const box = $("#descAttachments");
  const taskId = state.editingId;
  const items = [];

  if (taskId) {
    for (const att of state.descAttachments) {
      items.push(renderSavedAttachmentChip(taskId, att, true, () => loadDescAttachments(taskId)));
    }
  } else {
    state.draftDescFiles.forEach((file, idx) => {
      items.push(renderLocalFileChip(file, "se sube al guardar", () => {
        state.draftDescFiles.splice(idx, 1);
        renderDescAttachments();
      }));
    });
  }

  box.replaceChildren(...items);
  box.hidden = items.length === 0;
}

async function loadDescAttachments(taskId) {
  try {
    const list = await api("GET", `/api/tasks/${taskId}/attachments`);
    if (state.editingId === taskId) {
      state.descAttachments = list;
      renderDescAttachments();
    }
  } catch (err) {
    showFormError(err.message);
  }
}

async function handleDescFiles(fileList) {
  $("#formError").hidden = true;
  const files = normalizeIncomingFiles(fileList);
  if (!files.length) return;

  const taskId = state.editingId;
  if (!taskId) {
    state.draftDescFiles.push(...files);
    renderDescAttachments();
    return;
  }

  const btn = $("#attachDescBtn");
  const prevText = btn.textContent;
  btn.disabled = true;
  btn.textContent = "Subiendo…";
  try {
    for (const f of files) {
      await uploadFile(`/api/tasks/${taskId}/attachments`, f);
      state.attachmentsChanged = true;
    }
    await loadDescAttachments(taskId);
  } catch (err) {
    showFormError(err.message);
    await loadDescAttachments(taskId);
  } finally {
    btn.disabled = false;
    btn.textContent = prevText;
  }
}

// ---------------------------------------------------------------------------
// Adjuntos preparados en la caja de comentario
// ---------------------------------------------------------------------------
function renderStagedCommentFiles() {
  const box = $("#commentStagedFiles");
  const chips = state.stagedCommentFiles.map((file, idx) =>
    renderLocalFileChip(file, null, () => {
      state.stagedCommentFiles.splice(idx, 1);
      renderStagedCommentFiles();
      updateCommentInput();
    }),
  );
  box.replaceChildren(...chips);
  box.hidden = chips.length === 0;
}

function handleCommentFiles(fileList) {
  $("#formError").hidden = true;
  const files = normalizeIncomingFiles(fileList);
  if (!files.length) return;
  state.stagedCommentFiles.push(...files);
  renderStagedCommentFiles();
  updateCommentInput();
}

function bindFileDropAndPaste(dropEl, textEl, onFiles) {
  dropEl.addEventListener("dragover", (e) => {
    if (!e.dataTransfer || !Array.from(e.dataTransfer.types || []).includes("Files")) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = "copy";
    dropEl.classList.add("file-drop-over");
  });
  dropEl.addEventListener("dragleave", (e) => {
    if (!dropEl.contains(e.relatedTarget)) dropEl.classList.remove("file-drop-over");
  });
  dropEl.addEventListener("drop", (e) => {
    dropEl.classList.remove("file-drop-over");
    if (!e.dataTransfer || !e.dataTransfer.files || !e.dataTransfer.files.length) return;
    e.preventDefault();
    e.stopPropagation();
    onFiles(e.dataTransfer.files);
  });
  textEl.addEventListener("paste", (e) => {
    const files = e.clipboardData && e.clipboardData.files;
    if (files && files.length > 0) {
      e.preventDefault();
      onFiles(files);
    }
  });
}

// ---------------------------------------------------------------------------
// Render del tablero
// ---------------------------------------------------------------------------
function visibleTasks() {
  return state.tasks.filter((t) => !state.onlyMine || t.responsable === state.me);
}

function personName(email) {
  if (!email || !state.people) return null;
  const p = state.people.find((x) => x.email === email);
  return p ? p.nombre : null;
}

function shortName(email) {
  if (!email) return "Sin asignar";
  return personName(email) || email.split("@")[0];
}

function initials(email) {
  if (!email) return "?";
  const name = personName(email);
  const parts = name ? name.split(/\s+/).filter(Boolean) : email.split("@")[0].split(/[._-]+/).filter(Boolean);
  return ((parts[0] || "?")[0] + (parts[1] ? parts[1][0] : "")).toUpperCase();
}

async function loadPeople(force = false) {
  if (!force && state.peopleAt && Date.now() - state.peopleAt < 5 * 60 * 1000) return;
  try {
    const r = await api("GET", "/api/people");
    state.people = r.disponible ? r.personas : null;
    state.peopleAt = Date.now();
  } catch (_) { /* sin directorio: queda el campo de texto */ }
}

function setupResponsable(value) {
  const form = $("#taskForm");
  const sel = $("#responsableSelect");
  const useList = Array.isArray(state.people) && state.people.length > 0;
  sel.hidden = !useList;
  form.responsable.hidden = useList;
  form.responsable.value = value || "";
  if (!useList) return;
  const opts = [];
  const none = el("option", "", "Sin asignar"); none.value = ""; opts.push(none);
  for (const p of state.people) {
    const o = el("option", "", p.nombre);
    o.value = p.email; opts.push(o);
  }
  if (value && !state.people.some((p) => p.email === value)) {
    const o = el("option", "", `${shortName(value)} (fuera del directorio)`); o.value = value; opts.push(o);
  }
  sel.replaceChildren(...opts);
  sel.value = value || "";
}

function responsableValue() {
  const sel = $("#responsableSelect");
  return sel.hidden ? $("#taskForm").responsable.value.trim() : sel.value;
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
  who.title = t.responsable ? shortName(t.responsable) : "Sin asignar";
  foot.append(who);

  const badges = el("span", "card-badges");
  if (t.adjuntos > 0) {
    const a = el("span", "comment-badge", `📎 ${t.adjuntos}`);
    a.title = `${t.adjuntos} archivo(s) adjunto(s)`;
    badges.append(a);
  }
  if (t.comentarios > 0) {
    const c = el("span", "comment-badge", `💬 ${t.comentarios}`);
    c.title = `${t.comentarios} comentario(s)`;
    badges.append(c);
  }
  if (badges.childNodes.length) foot.append(badges);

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
  board.style.gridTemplateColumns = `repeat(${cols.length}, var(--col-w)) var(--add-w)`;
  sizeColumns();

  const people = new Set([state.me, ...state.tasks.map((t) => t.responsable)].filter(Boolean));
  $("#peopleList").replaceChildren(...[...people].sort().map((p) => { const o = el("option"); o.value = p; return o; }));
}

const COLUMNAS_VISIBLES = 3;
const ANCHO_MINIMO = 280;
function sizeColumns() {
  const board = $("#board");
  const cs = getComputedStyle(board);
  if (cs.gridAutoFlow.startsWith("row")) return;
  const padding = parseFloat(cs.paddingLeft) + parseFloat(cs.paddingRight);
  const gap = parseFloat(cs.columnGap) || 18;
  const addW = parseFloat(cs.getPropertyValue("--add-w")) || 190;
  const libre = board.clientWidth - padding - addW - COLUMNAS_VISIBLES * gap;
  const w = Math.max(ANCHO_MINIMO, Math.floor(libre / COLUMNAS_VISIBLES));
  board.style.setProperty("--col-w", `${w}px`);
}

async function load() {
  try {
    const [columns, , tasks] = await Promise.all([
      api("GET", "/api/columns"),
      loadPeople(),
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
    if (!state.draggingId) return;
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
    Object.assign(task, { estado, orden });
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
  render();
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
// Diálogo de columna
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
    const isNew = !state.editingCol;
    $("#columnDialog").close();
    await load();
    if (isNew) $("#board").scrollTo({ left: $("#board").scrollWidth, behavior: "smooth" });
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
// Diálogo crear / editar tarea
// ---------------------------------------------------------------------------
function openDialog(task, colId) {
  revokeAllObjectUrls();
  const form = $("#taskForm");
  form.reset();
  form.estado.replaceChildren(...state.columns.map((c) => { const o = el("option", "", c.nombre); o.value = c.id; return o; }));
  $("#formError").hidden = true;
  state.editingId = task ? task.id : null;
  state.descAttachments = [];
  state.draftDescFiles = [];
  state.stagedCommentFiles = [];
  state.draftComments = [];

  $("#dialogTitle").textContent = task ? "Editar tarea" : "Nueva tarea";
  $("#deleteTask").hidden = !task;
  $("#deleteTask").textContent = "Eliminar";
  $("#deleteTask").dataset.confirm = "";

  if (task) {
    form.titulo.value = task.titulo || "";
    form.descripcion.value = task.descripcion || "";
    setupResponsable(task.responsable || "");
    form.prioridad.value = task.prioridad || "media";
    form.estado.value = task.estado;
    const fmt = (s) => (s ? new Date(s).toLocaleString("es-AR") : "");
    $("#taskMeta").textContent =
      `Creada por ${shortName(task.creadoPor)} el ${fmt(task.creadoEn)} · Última modificación: ${shortName(task.modificadoPor)} el ${fmt(task.modificadoEn)}`;
  } else {
    setupResponsable(state.me || "");
    form.estado.value = colId || (state.columns[0] && state.columns[0].id) || "";
    $("#taskMeta").textContent = "";
  }

  renderDescAttachments();
  renderStagedCommentFiles();

  $("#commentsSection").hidden = false;
  $("#commentText").value = "";
  updateCommentInput();
  $("#commentList").replaceChildren();
  $("#commentsCount").textContent = task ? String(task.comentarios || 0) : "0";

  if (task) {
    loadDescAttachments(task.id);
    loadComments(task.id);
  } else {
    renderDrafts();
  }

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
    head.append(el("strong", "", shortName(c.autor)));
    const when = el("time", "comment-time", relativeTime(c.creadoEn));
    when.dateTime = c.creadoEn;
    when.title = new Date(c.creadoEn).toLocaleString("es-AR");
    head.append(when);
    const isMine = c.autor === state.me;
    if (isMine) {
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
    body.append(head);
    if (c.texto) {
      body.append(el("p", "comment-text", c.texto));
    }
    const atts = c.adjuntos || [];
    if (atts.length > 0) {
      const attWrap = el("div", "att-list att-in-comment");
      for (const att of atts) {
        attWrap.append(renderSavedAttachmentChip(taskId, att, isMine, () => loadComments(taskId)));
      }
      body.append(attWrap);
    }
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
  const hasFiles = state.stagedCommentFiles.length > 0;
  $("#sendComment").disabled = len === 0 && !hasFiles;
  $("#commentChars").textContent = len > 2500 ? `${len}/3000` : "";
}

// Tarea nueva: los comentarios y sus archivos quedan en borrador y se publican al guardar.
function renderDrafts() {
  const drafts = state.draftComments;
  $("#commentsCount").textContent = String(drafts.length);
  const list = $("#commentList");
  if (!drafts.length) {
    list.replaceChildren(el("li", "comment-empty", "Todavía no hay comentarios. Los que agregues se publican al guardar la tarea."));
    return;
  }
  list.replaceChildren(...drafts.map((item, i) => ({ item, i })).reverse().map(({ item, i }) => {
    const li = el("li", "comment comment-draft");
    li.append(el("span", "avatar", initials(state.me)));
    const body = el("div", "comment-body");
    const head = el("div", "comment-head");
    head.append(el("strong", "", shortName(state.me)), el("span", "comment-time", "se publica al guardar"));
    const del = el("button", "link-btn", "Quitar");
    del.type = "button";
    del.addEventListener("click", () => { state.draftComments.splice(i, 1); renderDrafts(); });
    head.append(del);
    body.append(head);
    if (item.texto) {
      body.append(el("p", "comment-text", item.texto));
    }
    if (item.files && item.files.length) {
      const attWrap = el("div", "att-list att-in-comment");
      for (const f of item.files) {
        attWrap.append(renderLocalFileChip(f, "se sube al guardar", null));
      }
      body.append(attWrap);
    }
    li.append(body);
    return li;
  }));
}

async function sendComment() {
  const text = $("#commentText").value.trim();
  const files = [...state.stagedCommentFiles];
  const taskId = state.editingId;
  if (!text && !files.length) return;

  if (!taskId) {
    state.draftComments.push({ texto: text, files });
    $("#commentText").value = "";
    state.stagedCommentFiles = [];
    renderStagedCommentFiles();
    updateCommentInput();
    renderDrafts();
    return;
  }

  const sendBtn = $("#sendComment");
  const prevLabel = sendBtn.textContent;
  sendBtn.disabled = true;
  sendBtn.textContent = files.length ? "Subiendo…" : "Enviando…";

  try {
    const created = await api("POST", `/api/tasks/${taskId}/comments`, {
      texto: text,
      conAdjuntos: files.length > 0,
    });
    let uploaded = 0;
    let lastErr = null;
    for (const f of files) {
      try {
        await uploadFile(`/api/tasks/${taskId}/comments/${created.id}/attachments`, f);
        uploaded += 1;
        state.attachmentsChanged = true;
      } catch (err) {
        lastErr = err;
      }
    }
    if (!text && uploaded === 0 && files.length > 0) {
      try { await api("DELETE", `/api/tasks/${taskId}/comments/${created.id}`); } catch (_) { /* ignorar */ }
      throw lastErr || new Error("No se pudo adjuntar el archivo al comentario.");
    }
    $("#commentText").value = "";
    state.stagedCommentFiles = [];
    renderStagedCommentFiles();
    updateCommentInput();
    state.commentsChanged = true;
    await loadComments(taskId);
    $("#commentList").scrollIntoView({ block: "nearest", behavior: "smooth" });
    if (lastErr) showFormError(lastErr.message);
  } catch (err) {
    showFormError(err.message);
    updateCommentInput();
  } finally {
    sendBtn.textContent = prevLabel;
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
    responsable: responsableValue(),
    prioridad: form.prioridad.value,
    estado: form.estado.value,
  };
  if (!payload.titulo) {
    showFormError("El título es obligatorio.");
    return;
  }

  const pendingComments = [...state.draftComments];
  const typedComment = $("#commentText").value.trim();
  const stagedFiles = [...state.stagedCommentFiles];
  if (typedComment || stagedFiles.length) {
    pendingComments.push({ texto: typedComment, files: stagedFiles });
  }
  const pendingDescFiles = [...state.draftDescFiles];

  let taskId = state.editingId;
  try {
    if (taskId) {
      await api("PATCH", `/api/tasks/${taskId}`, payload);
    } else {
      const sameCol = state.tasks.filter((t) => t.estado === payload.estado);
      const maxOrden = sameCol.reduce((m, t) => Math.max(m, t.orden || 0), 0);
      const created = await api("POST", "/api/tasks", { ...payload, semana: state.week, orden: maxOrden + 1000 });
      taskId = created.id;
    }
  } catch (err) {
    showFormError(err.message);
    return;
  }

  let failedItems = 0;
  for (const f of pendingDescFiles) {
    try {
      await uploadFile(`/api/tasks/${taskId}/attachments`, f);
    } catch (_) {
      failedItems += 1;
    }
  }
  for (const item of pendingComments) {
    try {
      const hasFiles = item.files && item.files.length > 0;
      const created = await api("POST", `/api/tasks/${taskId}/comments`, {
        texto: item.texto || "",
        conAdjuntos: hasFiles,
      });
      if (hasFiles) {
        let okCount = 0;
        for (const f of item.files) {
          try {
            await uploadFile(`/api/tasks/${taskId}/comments/${created.id}/attachments`, f);
            okCount += 1;
          } catch (_) {
            failedItems += 1;
          }
        }
        if (!item.texto && okCount === 0) {
          try { await api("DELETE", `/api/tasks/${taskId}/comments/${created.id}`); } catch (_) { /* ignorar */ }
        }
      }
    } catch (_) {
      failedItems += 1;
    }
  }

  state.draftDescFiles = [];
  state.stagedCommentFiles = [];
  state.draftComments = [];
  $("#taskDialog").close();
  await load();
  if (failedItems) {
    showBanner(`La tarea se guardó, pero ${failedItems} elemento(s) o adjunto(s) no se pudieron subir.`);
  }
}

async function deleteCurrent() {
  const btn = $("#deleteTask");
  if (!btn.dataset.confirm) {
    btn.dataset.confirm = "1";
    btn.textContent = "¿Confirmar eliminación?";
    return;
  }
  try {
    await api("DELETE", `/api/tasks/${state.editingId}`);
    $("#taskDialog").close();
    await load();
  } catch (err) {
    showFormError(err.message);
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

  // Adjuntos en descripción
  $("#attachDescBtn").addEventListener("click", () => $("#descFileInput").click());
  $("#descFileInput").addEventListener("change", (e) => {
    handleDescFiles(e.target.files);
    e.target.value = "";
  });
  bindFileDropAndPaste($("#descDropZone"), $("#descInput"), handleDescFiles);

  // Adjuntos y envío en comentarios
  $("#attachCommentBtn").addEventListener("click", () => $("#commentFileInput").click());
  $("#commentFileInput").addEventListener("change", (e) => {
    handleCommentFiles(e.target.files);
    e.target.value = "";
  });
  bindFileDropAndPaste($("#commentDropZone"), $("#commentText"), handleCommentFiles);

  $("#commentText").addEventListener("input", updateCommentInput);
  $("#commentText").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); sendComment(); }
  });
  $("#sendComment").addEventListener("click", sendComment);

  // Lightbox de vista previa de imágenes
  $("#closePreview").addEventListener("click", () => $("#previewDialog").close());
  $("#previewDialog").addEventListener("click", (e) => {
    if (e.target === $("#previewDialog")) $("#previewDialog").close();
  });
  $("#previewDialog").addEventListener("close", () => {
    $("#previewImg").removeAttribute("src");
  });

  // Al cerrar el diálogo, liberar blobs y refrescar contadores del tablero si cambiaron comentarios o adjuntos.
  $("#taskDialog").addEventListener("close", () => {
    state.editingId = null;
    revokeAllObjectUrls();
    if (state.commentsChanged || state.attachmentsChanged) {
      state.commentsChanged = false;
      state.attachmentsChanged = false;
      load();
    }
  });

  const meAvatar = () => { $("#myAvatar").textContent = initials(state.me); };
  buildSwatches();
  let resizeTimer;
  window.addEventListener("resize", () => { clearTimeout(resizeTimer); resizeTimer = setTimeout(sizeColumns, 100); });
  $("#columnForm").addEventListener("submit", saveColumn);
  $("#cancelColumn").addEventListener("click", () => $("#columnDialog").close());
  $("#deleteColumn").addEventListener("click", deleteColumn);
  $("#moveLeft").addEventListener("click", () => moveColumn(-1));
  $("#moveRight").addEventListener("click", () => moveColumn(1));
  $("#logout").addEventListener("click", async () => {
    try {
      const r = await api("POST", "/auth/logout");
      window.location.assign(r && r.redirect ? r.redirect : "/");
    } catch (e) { showBanner(e.message); }
  });

  try {
    const me = await api("GET", "/api/me");
    state.me = me.email;
    if (me.maxUploadMb) state.maxUploadMb = me.maxUploadMb;
    $("#userEmail").textContent = me.nombre || shortName(me.email);
    meAvatar();
  } catch (e) {
    showBanner(e.message);
  }
  await loadPeople(true);
  await load();
  setInterval(() => {
    if (!document.hidden && !$("#taskDialog").open && !$("#columnDialog").open && !$("#previewDialog").open && !state.draggingId && !state.draggingCol) {
      load();
    }
  }, 30000);
}

document.addEventListener("DOMContentLoaded", init);
