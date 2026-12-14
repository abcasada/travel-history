// First-run setup (D-470): the server's address. Rust checks it (https, or http on the LAN),
// stores it and restarts the app on it. This page never reads its own URL or query: a link
// can't pre-fill a server.
"use strict";

const invoke = (cmd, args) => window.__TAURI_INTERNALS__.invoke(cmd, args);
const form = document.getElementById("server-form");
const address = document.getElementById("address");
const error = document.getElementById("error");
const save = document.getElementById("save");
const cancel = document.getElementById("cancel");

function showError(text) {
  error.textContent = text;
  error.hidden = !text;
}

invoke("setup_info").then(
  (info) => {
    document.getElementById("version").textContent = `Version ${info.version}`;
    if (info.current) {
      address.value = info.current;
      cancel.hidden = false;
    }
    address.focus();
  },
  () => address.focus(),
);

form.addEventListener("submit", (event) => {
  event.preventDefault();
  showError("");
  save.disabled = true;
  invoke("set_server", { address: address.value }).then(
    () => {
      save.textContent = "Opening…";
    },
    (message) => {
      save.disabled = false;
      showError(String(message));
    },
  );
});

cancel.addEventListener("click", () => {
  invoke("cancel_setup").catch((message) => showError(String(message)));
});
