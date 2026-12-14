//! Travel History desktop app (D-470; android-desktop.md §19.2, docs/desktop.md).
//!
//! A window on the server chosen at first run, plus the native side of the frontend's platform
//! adapters (frontend/src/platform/desktop.ts): a save dialog, the watched folder for Timeline
//! exports, notifications and one global shortcut. Security notes in threat-model.md
//! ("Desktop wrapper"): the page reaches only this file's commands, only from the server's
//! origin (Tauri's capability, then `guard::check` again in each command); no Tauri plugin's
//! commands are granted to any page.

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod commands;
mod shell;

fn main() {
    shell::run();
}
