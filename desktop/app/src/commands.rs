//! The commands a page may call (frontend/src/platform/desktop.ts, desktop/ui/setup.js).
//!
//! Setup commands: only the bundled setup page. Server commands: only the configured server's
//! pages. Tauri's capabilities say so (capabilities/setup.json; the "server" capability added
//! at start-up), and every command checks the calling page again (`guard::check`). No command
//! takes a path: the watched folder is chosen in a native dialog, and files in it are named by
//! their plain file name only.

use std::path::PathBuf;
use std::sync::{mpsc, Arc};
use std::time::{SystemTime, UNIX_EPOCH};

use serde::Serialize;
use tauri::{AppHandle, Manager, State, Webview};
use tauri_plugin_global_shortcut::GlobalShortcutExt;
use travel_desktop_core::guard::{self, Caller};
use travel_desktop_core::save::suggested_name;
use travel_desktop_core::server::{app_url, parse_server};
use travel_desktop_core::watch;

use crate::shell::{self, Shared, MAIN};

type Result<T> = std::result::Result<T, String>;

/// A report the page saves (CSV, text): far below this.
const MAX_SAVE_BYTES: usize = 20 * 1024 * 1024;
const MAX_TITLE: usize = 100;
const MAX_BODY: usize = 300;

fn check(webview: &Webview, shared: &Shared, caller: Caller) -> Result<()> {
    let page = webview.url().map_err(|_| guard::REFUSED.to_string())?;
    if webview.window().label() != MAIN {
        return Err(guard::REFUSED.into());
    }
    guard::check(&page, shared.server.as_ref(), caller).map_err(String::from)
}

// --- Setup page ---------------------------------------------------------------------------

#[derive(Serialize)]
pub struct SetupInfo {
    current: Option<String>,
    version: String,
}

#[tauri::command]
pub fn setup_info(
    app: AppHandle,
    webview: Webview,
    shared: State<'_, Arc<Shared>>,
) -> Result<SetupInfo> {
    check(&webview, &shared, Caller::Setup)?;
    Ok(SetupInfo {
        current: shared
            .server
            .as_ref()
            .map(|s| s.as_str().trim_end_matches('/').to_string()),
        version: app.package_info().version.to_string(),
    })
}

/// Stores the server and restarts, so the new origin gets the capability at start-up and the
/// old one keeps nothing.
#[tauri::command]
pub fn set_server(
    app: AppHandle,
    webview: Webview,
    shared: State<'_, Arc<Shared>>,
    address: String,
) -> Result<()> {
    check(&webview, &shared, Caller::Setup)?;
    let server = parse_server(&address).map_err(|e| e.sentence().to_string())?;
    let mut settings = shared.settings.lock().unwrap().clone();
    let origin = server.as_str().trim_end_matches('/').to_string();
    if settings.server.as_deref() != Some(origin.as_str()) {
        // Another server: what this computer remembered for the old one doesn't apply.
        settings.handled.clear();
    }
    settings.server = Some(origin);
    shared.save(&settings)?;
    app.request_restart();
    Ok(())
}

/// "Cancel" on the setup page when a server is already chosen: back to it.
#[tauri::command]
pub fn cancel_setup(webview: Webview, shared: State<'_, Arc<Shared>>) -> Result<()> {
    check(&webview, &shared, Caller::Setup)?;
    let Some(server) = &shared.server else {
        return Err("Choose a server first.".into());
    };
    shared.nav.lock().unwrap().setup = false;
    webview.navigate(app_url(server)).map_err(|e| e.to_string())
}

// --- Server pages --------------------------------------------------------------------------

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct DesktopInfo {
    version: String,
    /// The watched folder's own name (not its path), or None when not watching.
    watch_folder: Option<String>,
    global_shortcut: bool,
    global_shortcut_keys: &'static str,
}

fn info(app: &AppHandle, shared: &Shared) -> DesktopInfo {
    let settings = shared.settings.lock().unwrap();
    DesktopInfo {
        version: app.package_info().version.to_string(),
        watch_folder: settings.watch_folder.as_ref().map(|f| {
            f.file_name()
                .map(|n| n.to_string_lossy().into_owned())
                .unwrap_or_else(|| f.to_string_lossy().into_owned())
        }),
        global_shortcut: settings.global_shortcut,
        global_shortcut_keys: shell::global_shortcut_label(),
    }
}

#[tauri::command]
pub fn desktop_info(
    app: AppHandle,
    webview: Webview,
    shared: State<'_, Arc<Shared>>,
) -> Result<DesktopInfo> {
    check(&webview, &shared, Caller::Server)?;
    Ok(info(&app, &shared))
}

/// Runs a native file dialog the way tauri-plugin-dialog does: built on the main thread,
/// awaited on another, so neither the UI nor the IPC thread blocks.
async fn dialog<F>(app: &AppHandle, open: F) -> Option<PathBuf>
where
    F: FnOnce() -> std::pin::Pin<
            Box<dyn std::future::Future<Output = Option<rfd::FileHandle>> + Send>,
        > + Send
        + 'static,
{
    let (tx, rx) = mpsc::channel();
    app.run_on_main_thread(move || {
        let pending = open();
        std::thread::spawn(move || {
            let _ = tx.send(tauri::async_runtime::block_on(pending));
        });
    })
    .ok()?;
    tauri::async_runtime::spawn_blocking(move || rx.recv().ok().flatten())
        .await
        .ok()
        .flatten()
        .map(|handle| handle.path().to_path_buf())
}

/// Saves text the page made (a report) where the person chooses in a native dialog. The page
/// suggests a name; only the dialog decides the folder. True when saved.
#[tauri::command]
pub async fn save_file(
    app: AppHandle,
    webview: Webview,
    shared: State<'_, Arc<Shared>>,
    name: String,
    content: String,
) -> Result<bool> {
    check(&webview, &shared, Caller::Server)?;
    if content.len() > MAX_SAVE_BYTES {
        return Err("That file is too large to save.".into());
    }
    let window = webview.window();
    let suggested = suggested_name(&name);
    let path = dialog(&app, move || {
        Box::pin(
            rfd::AsyncFileDialog::new()
                .set_parent(&window)
                .set_title("Save")
                .set_file_name(suggested)
                .save_file(),
        )
    })
    .await;
    let Some(path) = path else {
        return Ok(false);
    };
    std::fs::write(&path, content).map_err(|_| "Couldn't save the file there.".to_string())?;
    Ok(true)
}

/// Picks the folder to watch in a native dialog and starts watching it.
#[tauri::command]
pub async fn watch_choose(
    app: AppHandle,
    webview: Webview,
    shared: State<'_, Arc<Shared>>,
) -> Result<DesktopInfo> {
    check(&webview, &shared, Caller::Server)?;
    let window = webview.window();
    let start = shared
        .settings
        .lock()
        .unwrap()
        .watch_folder
        .clone()
        .or_else(|| app.path().download_dir().ok());
    let folder = dialog(&app, move || {
        let mut picker = rfd::AsyncFileDialog::new()
            .set_parent(&window)
            .set_title("Folder to watch for Timeline exports");
        if let Some(start) = start {
            picker = picker.set_directory(start);
        }
        Box::pin(picker.pick_folder())
    })
    .await;
    if let Some(folder) = folder {
        let mut settings = shared.settings.lock().unwrap().clone();
        settings.watch_folder = Some(folder);
        settings.watch_since_ms = now_ms();
        shared.save(&settings)?;
        *shared.settings.lock().unwrap() = settings;
    }
    Ok(info(&app, &shared))
}

#[tauri::command]
pub fn watch_stop(
    app: AppHandle,
    webview: Webview,
    shared: State<'_, Arc<Shared>>,
) -> Result<DesktopInfo> {
    check(&webview, &shared, Caller::Server)?;
    let mut settings = shared.settings.lock().unwrap().clone();
    settings.watch_folder = None;
    shared.save(&settings)?;
    *shared.settings.lock().unwrap() = settings;
    Ok(info(&app, &shared))
}

/// The exports in the watched folder not yet imported or ignored, newest first.
#[tauri::command]
pub fn watch_list(webview: Webview, shared: State<'_, Arc<Shared>>) -> Result<Vec<watch::Entry>> {
    check(&webview, &shared, Caller::Server)?;
    let settings = shared.settings.lock().unwrap().clone();
    let Some(folder) = settings.watch_folder else {
        return Ok(Vec::new());
    };
    Ok(watch::offered(
        &folder,
        &settings.handled.into_iter().collect(),
    ))
}

/// Part of a file in the watched folder, base64 (watch::base64 says why), at most
/// watch::MAX_READ bytes.
#[tauri::command]
pub fn watch_read(
    webview: Webview,
    shared: State<'_, Arc<Shared>>,
    name: String,
    offset: u64,
    length: u64,
) -> Result<String> {
    check(&webview, &shared, Caller::Server)?;
    let folder = shared.settings.lock().unwrap().watch_folder.clone();
    let Some(folder) = folder else {
        return Err("No folder is being watched.".into());
    };
    watch::read_chunk(&folder, &name, offset, length)
        .map(|bytes| watch::base64(&bytes))
        .map_err(|e| e.sentence().to_string())
}

/// Imported or ignored: don't offer this version of the file again.
#[tauri::command]
pub fn watch_handled(
    webview: Webview,
    shared: State<'_, Arc<Shared>>,
    entry: WatchedRef,
) -> Result<()> {
    check(&webview, &shared, Caller::Server)?;
    if !watch::valid_name(&entry.name) {
        return Err(watch::ScopeError::BadName.sentence().into());
    }
    let fingerprint = watch::Entry {
        name: entry.name,
        size: entry.size,
        modified_ms: entry.modified_ms,
    }
    .fingerprint();
    let mut settings = shared.settings.lock().unwrap().clone();
    settings.remember_handled(fingerprint);
    shared.save(&settings)?;
    *shared.settings.lock().unwrap() = settings;
    Ok(())
}

#[derive(serde::Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct WatchedRef {
    name: String,
    size: u64,
    modified_ms: u64,
}

/// A native notification from the page (an import finished while the window was in the
/// background). Text only, capped.
#[tauri::command]
pub fn notify(
    app: AppHandle,
    webview: Webview,
    shared: State<'_, Arc<Shared>>,
    title: String,
    body: String,
) -> Result<()> {
    check(&webview, &shared, Caller::Server)?;
    let title: String = title
        .chars()
        .filter(|c| !c.is_control())
        .take(MAX_TITLE)
        .collect();
    let body: String = body
        .chars()
        .filter(|c| *c == '\n' || !c.is_control())
        .take(MAX_BODY)
        .collect();
    shell::notify(&app, &title, &body);
    Ok(())
}

/// Turns the fixed "show Travel" shortcut on or off. False in `globalShortcut` afterwards means
/// another program holds the keys.
#[tauri::command]
pub fn set_global_shortcut(
    app: AppHandle,
    webview: Webview,
    shared: State<'_, Arc<Shared>>,
    enabled: bool,
) -> Result<DesktopInfo> {
    check(&webview, &shared, Caller::Server)?;
    let shortcuts = app.global_shortcut();
    let shortcut = shell::global_shortcut();
    let registered = if enabled {
        shortcuts.is_registered(shortcut) || shortcuts.register(shortcut).is_ok()
    } else {
        let _ = shortcuts.unregister(shortcut);
        false
    };
    let mut settings = shared.settings.lock().unwrap().clone();
    settings.global_shortcut = registered;
    shared.save(&settings)?;
    *shared.settings.lock().unwrap() = settings;
    Ok(info(&app, &shared))
}

fn now_ms() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_or(0, |d| d.as_millis() as u64)
}
