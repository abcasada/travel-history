// Every app command gets an ACL permission (`allow-<command>`): with an app manifest, Tauri
// refuses any command a capability doesn't grant, also on local pages (D-470).
fn main() {
    tauri_build::try_build(tauri_build::Attributes::new().app_manifest(
        tauri_build::AppManifest::new().commands(&[
            "setup_info",
            "set_server",
            "cancel_setup",
            "desktop_info",
            "save_file",
            "watch_choose",
            "watch_stop",
            "watch_list",
            "watch_read",
            "watch_handled",
            "notify",
            "set_global_shortcut",
        ]),
    ))
    .expect("tauri-build");
}
