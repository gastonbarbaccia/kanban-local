"use strict";

const $ = (sel) => document.querySelector(sel);

function getNextUrl() {
  const n = new URL(window.location.href).searchParams.get("next");
  if (n && n.startsWith("/") && !n.startsWith("//") && !n.includes("\\")) {
    return n;
  }
  return "/";
}

function showError(msg) {
  const err = $("#loginError");
  err.textContent = msg;
  err.hidden = false;
}

async function initLogin() {
  const nextUrl = getNextUrl();
  const form = $("#loginForm");
  const pwInput = $("#password");
  const toggleBtn = $("#togglePw");
  const submitBtn = $("#submitBtn");

  toggleBtn.addEventListener("click", () => {
    const show = pwInput.type === "password";
    pwInput.type = show ? "text" : "password";
    toggleBtn.textContent = show ? "Ocultar" : "Mostrar";
  });

  try {
    const res = await fetch("/auth/status?next=" + encodeURIComponent(nextUrl), {
      credentials: "same-origin",
    });
    if (res.ok) {
      const status = await res.json();
      if (status.authenticated) {
        window.location.replace(status.next || "/");
        return;
      }
      if (!status.initialized) {
        $("#setupNotice").hidden = false;
        $("#loginTitle").textContent = "Crear credenciales";
        $("#loginSubtitle").textContent = "Definí el usuario y la clave en este primer inicio de sesión.";
        pwInput.setAttribute("autocomplete", "new-password");
        submitBtn.textContent = "Guardar e ingresar";
      }
    }
  } catch (_) {
    // Si falla la consulta inicial, igual permitimos enviar el formulario.
  }

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    $("#loginError").hidden = true;

    const username = $("#username").value.trim();
    const password = pwInput.value;

    if (!username) {
      showError("Ingresá un usuario.");
      $("#username").focus();
      return;
    }
    if (!password) {
      showError("Ingresá una contraseña.");
      pwInput.focus();
      return;
    }

    submitBtn.disabled = true;
    try {
      const res = await fetch("/auth/login", {
        method: "POST",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
          "X-Requested-With": "kanban-semanal",
        },
        body: JSON.stringify({ username, password, next: nextUrl }),
      });
      let data = null;
      try {
        data = await res.json();
      } catch (_) {
        /* respuesta sin JSON */
      }
      if (!res.ok) {
        const msg = (data && typeof data.detail === "string" && data.detail) || "Usuario o contraseña incorrectos.";
        showError(msg);
        submitBtn.disabled = false;
        return;
      }
      window.location.replace((data && data.redirect) || nextUrl || "/");
    } catch (_) {
      showError("No se pudo conectar con el servidor. Intentá nuevamente.");
      submitBtn.disabled = false;
    }
  });
}

document.addEventListener("DOMContentLoaded", initLogin);
