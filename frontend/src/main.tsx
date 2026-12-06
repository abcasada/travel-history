import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { listenForInstallPrompt } from "./platform/install";
import { startServiceWorker } from "./platform/updates";
import "./styles.css";

listenForInstallPrompt();
// The dev server has no service worker (it would cache over hot reload); builds register one.
if (import.meta.env.PROD) {
  void import("virtual:pwa-register").then(({ registerSW }) => startServiceWorker(registerSW));
}

const root = document.getElementById("root");
if (!root) throw new Error("missing #root");
createRoot(root).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
