//! The wrapper's settings: one small JSON file in the app's config folder (on Linux
//! `~/.config/<identifier>/settings.json`), replaced atomically on every change. Holds no
//! secret: the session lives in the webview's own cookie store.

use serde::{Deserialize, Serialize};
use std::fs;
use std::io::Write;
use std::path::{Path, PathBuf};
use url::Url;

/// How many imported or ignored exports are remembered (oldest dropped first).
const MAX_HANDLED: usize = 200;

#[derive(Debug, Default, Clone, Serialize, Deserialize, PartialEq)]
#[serde(default)]
pub struct Settings {
    /// The server's origin; None until the first run's setup.
    pub server: Option<String>,
    /// The watched folder; None = not watching (the default).
    pub watch_folder: Option<PathBuf>,
    /// When watching began (ms since 1970): only exports changed after it are announced.
    pub watch_since_ms: u64,
    /// Fingerprints of exports already imported or ignored (watch::Entry::fingerprint).
    pub handled: Vec<String>,
    /// The "show Travel" global shortcut (off by default).
    pub global_shortcut: bool,
}

impl Settings {
    pub fn load(path: &Path) -> Settings {
        fs::read(path)
            .ok()
            .and_then(|bytes| serde_json::from_slice(&bytes).ok())
            .unwrap_or_default()
    }

    pub fn save(&self, path: &Path) -> std::io::Result<()> {
        if let Some(dir) = path.parent() {
            fs::create_dir_all(dir)?;
        }
        let tmp = path.with_extension("json.tmp");
        {
            let mut file = fs::File::create(&tmp)?;
            file.write_all(&serde_json::to_vec_pretty(self).expect("settings serialize"))?;
            file.sync_all()?;
        }
        fs::rename(&tmp, path)
    }

    /// The stored server, if it still passes today's rules.
    pub fn server_url(&self) -> Option<Url> {
        crate::server::parse_server(self.server.as_deref()?).ok()
    }

    pub fn remember_handled(&mut self, fingerprint: String) {
        if !self.handled.contains(&fingerprint) {
            self.handled.push(fingerprint);
        }
        let excess = self.handled.len().saturating_sub(MAX_HANDLED);
        self.handled.drain(..excess);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn round_trips_and_defaults() {
        let dir =
            std::env::temp_dir().join(format!("travel-desktop-settings-{}", std::process::id()));
        let path = dir.join("settings.json");
        let _ = fs::remove_dir_all(&dir);
        assert_eq!(Settings::load(&path), Settings::default());
        let settings = Settings {
            server: Some("https://travel.example.com".into()),
            watch_folder: Some(PathBuf::from("/home/someone/Downloads")),
            watch_since_ms: 5,
            handled: vec!["a|1|2".into()],
            global_shortcut: true,
        };
        settings.save(&path).unwrap();
        assert_eq!(Settings::load(&path), settings);
        fs::write(&path, b"not json").unwrap();
        assert_eq!(Settings::load(&path), Settings::default());
    }

    #[test]
    fn a_stored_server_must_still_be_valid() {
        let mut settings = Settings {
            server: Some("http://travel.example.com".into()),
            ..Default::default()
        };
        assert_eq!(settings.server_url(), None);
        settings.server = Some("https://travel.example.com".into());
        assert_eq!(
            settings.server_url().unwrap().as_str(),
            "https://travel.example.com/"
        );
    }

    #[test]
    fn handled_is_capped() {
        let mut settings = Settings::default();
        for i in 0..(MAX_HANDLED + 5) {
            settings.remember_handled(format!("f{i}"));
        }
        settings.remember_handled("f10".into());
        assert_eq!(settings.handled.len(), MAX_HANDLED);
        assert_eq!(settings.handled[0], "f5");
    }
}
