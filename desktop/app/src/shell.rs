//! The window, its menu, the folder watcher and the global shortcut.

use std::collections::HashSet;
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;

use tauri::ipc::CapabilityBuilder;
use tauri::menu::{Menu, MenuItem, PredefinedMenuItem, Submenu};
use tauri::webview::{DownloadEvent, NewWindowResponse};
use tauri::{AppHandle, Manager, Url, WebviewUrl, WebviewWindowBuilder};
use tauri_plugin_global_shortcut::{Code, GlobalShortcutExt, Modifiers, Shortcut, ShortcutState};
use tauri_plugin_opener::OpenerExt;
use travel_desktop_core::navigation::{self, Decision};
use travel_desktop_core::server::{app_url, same_origin};
use travel_desktop_core::settings::Settings;
use travel_desktop_core::watch;

pub const MAIN: &str = "main";
/// How often the watched folder is looked at. Exports arrive a few times a year; a short
/// interval only matters for the notification.
const WATCH_POLL: Duration = Duration::from_secs(10);

/// Commands the server's pages may call (granted at start-up to the server's origin only).
pub const SERVER_PERMISSIONS: &[&str] = &[
    "allow-desktop-info",
    "allow-save-file",
    "allow-watch-choose",
    "allow-watch-stop",
    "allow-watch-list",
    "allow-watch-read",
    "allow-watch-handled",
    "allow-notify",
    "allow-set-global-shortcut",
];

pub struct Shared {
    pub settings_path: PathBuf,
    pub settings: Mutex<Settings>,
    /// The server for this run. Choosing another one restarts the app, so the capability
    /// granted at start-up always names the right origin.
    pub server: Option<Url>,
    pub nav: Mutex<Nav>,
}

#[derive(Default)]
pub struct Nav {
    pub setup: bool,
    pub sign_in_origin: Option<String>,
}

impl Shared {
    pub fn save(&self, settings: &Settings) -> Result<(), String> {
        settings
            .save(&self.settings_path)
            .map_err(|_| "Couldn't save the desktop app's settings.".to_string())
    }
}

/// The wrapper's own setup page (bundled from desktop/ui/).
pub fn setup_url() -> Url {
    let base = if cfg!(windows) {
        "http://tauri.localhost/index.html"
    } else {
        "tauri://localhost/index.html"
    };
    Url::parse(base).expect("static URL")
}

/// "Show Travel": Ctrl+Alt+Shift+T (⌘⌥⇧T on a Mac). Fixed here: a page can't choose keys to
/// listen for system-wide.
pub fn global_shortcut() -> Shortcut {
    let primary = if cfg!(target_os = "macos") {
        Modifiers::SUPER
    } else {
        Modifiers::CONTROL
    };
    Shortcut::new(
        Some(primary | Modifiers::ALT | Modifiers::SHIFT),
        Code::KeyT,
    )
}

pub fn global_shortcut_label() -> &'static str {
    if cfg!(target_os = "macos") {
        "⌘⌥⇧T"
    } else {
        "Ctrl+Alt+Shift+T"
    }
}

pub fn run() {
    tauri::Builder::default()
        // Opener: Rust side only (links leaving the server go to the system browser). Its click
        // script is off, so it adds nothing to pages.
        .plugin(
            tauri_plugin_opener::Builder::new()
                .open_js_links_on_click(false)
                .build(),
        )
        .plugin(
            tauri_plugin_global_shortcut::Builder::new()
                .with_handler(|app, _shortcut, event| {
                    if event.state == ShortcutState::Pressed {
                        show_main(app);
                    }
                })
                .build(),
        )
        .invoke_handler(tauri::generate_handler![
            crate::commands::setup_info,
            crate::commands::set_server,
            crate::commands::cancel_setup,
            crate::commands::desktop_info,
            crate::commands::save_file,
            crate::commands::watch_choose,
            crate::commands::watch_stop,
            crate::commands::watch_list,
            crate::commands::watch_read,
            crate::commands::watch_handled,
            crate::commands::notify,
            crate::commands::set_global_shortcut,
        ])
        .setup(|app| {
            let settings_path = app.path().app_config_dir()?.join("settings.json");
            let settings = Settings::load(&settings_path);
            let server = settings.server_url();
            if let Some(server) = &server {
                // The server's pages get the server commands; nothing else remote gets any.
                let mut capability = CapabilityBuilder::new("server")
                    .remote(format!("{}/*", server.as_str().trim_end_matches('/')))
                    .local(false)
                    .window(MAIN);
                for permission in SERVER_PERMISSIONS {
                    capability = capability.permission(*permission);
                }
                app.add_capability(capability)?;
            }
            let shortcut_on = settings.global_shortcut;
            let shared = Arc::new(Shared {
                settings_path,
                settings: Mutex::new(settings),
                server: server.clone(),
                nav: Mutex::new(Nav {
                    setup: server.is_none(),
                    sign_in_origin: None,
                }),
            });
            app.manage(shared.clone());
            build_menu(app.handle())?;
            build_window(app.handle(), shared.clone())?;
            if shortcut_on {
                // Another program may hold the keys; the setting stays and the page says so.
                let _ = app.global_shortcut().register(global_shortcut());
            }
            start_watcher(app.handle().clone(), shared);
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("error while running the Travel History desktop app");
}

fn build_window(app: &AppHandle, shared: Arc<Shared>) -> tauri::Result<()> {
    let start = match &shared.server {
        Some(server) => WebviewUrl::External(app_url(server)),
        None => WebviewUrl::App("index.html".into()),
    };
    let nav_shared = shared.clone();
    let nav_app = app.clone();
    let window_app = app.clone();
    let download_shared = shared.clone();
    WebviewWindowBuilder::new(app, MAIN, start)
        .title("Travel History")
        .inner_size(1280.0, 820.0)
        .min_inner_size(400.0, 500.0)
        .on_navigation(move |url| {
            let decision = {
                let nav = nav_shared.nav.lock().unwrap();
                navigation::decide(
                    url,
                    &navigation::Context {
                        server: nav_shared.server.as_ref(),
                        setup: nav.setup,
                        sign_in_origin: nav.sign_in_origin.as_deref(),
                    },
                )
            };
            match decision {
                Decision::Allow => true,
                Decision::AllowSignIn(origin) => {
                    nav_shared.nav.lock().unwrap().sign_in_origin = Some(origin);
                    true
                }
                Decision::External => {
                    let _ = nav_app.opener().open_url(url.as_str(), None::<&str>);
                    false
                }
                Decision::Block => false,
            }
        })
        // `window.open` and target=_blank: never a second app window; web links go to the
        // system browser.
        .on_new_window(move |url, _features| {
            if matches!(url.scheme(), "https" | "http" | "mailto") {
                let _ = window_app.opener().open_url(url.as_str(), None::<&str>);
            }
            NewWindowResponse::Deny
        })
        // Downloads only from the server's own pages (blob: URLs carry their page's origin),
        // into the system's download folder as a browser would.
        .on_download(move |_webview, event| match event {
            DownloadEvent::Requested { url, .. } => download_shared
                .server
                .as_ref()
                .is_some_and(|server| same_origin(server, &url)),
            _ => true,
        })
        .build()?;
    Ok(())
}

fn build_menu(app: &AppHandle) -> tauri::Result<()> {
    let change = MenuItem::with_id(app, "change-server", "Change server…", true, None::<&str>)?;
    let reload = MenuItem::with_id(app, "reload", "Reload", true, Some("CmdOrCtrl+R"))?;
    let travel = Submenu::with_items(
        app,
        "Travel",
        true,
        &[
            &change,
            &reload,
            &PredefinedMenuItem::separator(app)?,
            &PredefinedMenuItem::quit(app, None)?,
        ],
    )?;
    // Copy and paste need an Edit menu on macOS.
    let edit = Submenu::with_items(
        app,
        "Edit",
        true,
        &[
            &PredefinedMenuItem::undo(app, None)?,
            &PredefinedMenuItem::redo(app, None)?,
            &PredefinedMenuItem::separator(app)?,
            &PredefinedMenuItem::cut(app, None)?,
            &PredefinedMenuItem::copy(app, None)?,
            &PredefinedMenuItem::paste(app, None)?,
            &PredefinedMenuItem::select_all(app, None)?,
        ],
    )?;
    app.set_menu(Menu::with_items(app, &[&travel, &edit])?)?;
    app.on_menu_event(|app, event| {
        let Some(window) = app.get_webview_window(MAIN) else {
            return;
        };
        match event.id().as_ref() {
            "change-server" => {
                if let Some(shared) = app.try_state::<Arc<Shared>>() {
                    shared.nav.lock().unwrap().setup = true;
                }
                let _ = window.navigate(setup_url());
            }
            "reload" => {
                let _ = window.reload();
            }
            _ => {}
        }
    });
    Ok(())
}

pub fn show_main(app: &AppHandle) {
    if let Some(window) = app.get_webview_window(MAIN) {
        let _ = window.unminimize();
        let _ = window.show();
        let _ = window.set_focus();
    }
}

/// A native notification. Failures (no notification service) are ignored: nothing depends on it.
pub fn notify(app: &AppHandle, title: &str, body: &str) {
    let mut notification = notify_rust::Notification::new();
    notification
        .summary(title)
        .body(body)
        .appname("Travel History");
    #[cfg(windows)]
    notification.app_id(&app.config().identifier);
    #[cfg(not(windows))]
    let _ = app;
    let _ = notification.show();
}

/// Looks at the watched folder every few seconds and announces new exports once they have
/// stopped growing. Reads names, sizes and times only; never a file's content.
fn start_watcher(app: AppHandle, shared: Arc<Shared>) {
    thread::spawn(move || {
        let mut previous: Vec<watch::Entry> = Vec::new();
        let mut announced: HashSet<String> = HashSet::new();
        let mut folder_seen: Option<PathBuf> = None;
        loop {
            thread::sleep(WATCH_POLL);
            let (folder, since, handled) = {
                let settings = shared.settings.lock().unwrap();
                (
                    settings.watch_folder.clone(),
                    settings.watch_since_ms,
                    settings.handled.iter().cloned().collect::<HashSet<_>>(),
                )
            };
            if folder != folder_seen {
                previous.clear();
                folder_seen = folder.clone();
            }
            let Some(folder) = folder else {
                continue;
            };
            let now = watch::list(&folder);
            let skip: HashSet<String> = announced.union(&handled).cloned().collect();
            for entry in watch::settled_new(&previous, &now, &skip, since) {
                announced.insert(entry.fingerprint());
                notify(
                    &app,
                    "New Timeline export",
                    &format!(
                        "{} is in the watched folder. Open Raw history to import it.",
                        entry.name
                    ),
                );
            }
            previous = now;
        }
    });
}
