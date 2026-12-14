//! Which page may call which command (D-470). Tauri's capabilities already grant the server's
//! commands only to the server's origin and the setup commands only to the bundled setup page;
//! every command checks again here against the page that is showing now, so a capability
//! mistake or a later navigation can't widen what a page may do.

use crate::server::{is_local_app_url, same_origin};
use url::Url;

/// Who may call a command.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Caller {
    /// The configured server's pages.
    Server,
    /// The wrapper's own setup page.
    Setup,
}

pub const REFUSED: &str = "Not allowed from this page.";

/// Ok when `page` (the calling webview's current address) is allowed to call a `caller`
/// command, given the configured server.
pub fn check(page: &Url, server: Option<&Url>, caller: Caller) -> Result<(), &'static str> {
    let allowed = match caller {
        Caller::Server => server.is_some_and(|s| same_origin(s, page)),
        Caller::Setup => is_local_app_url(page),
    };
    if allowed {
        Ok(())
    } else {
        Err(REFUSED)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn url(s: &str) -> Url {
        Url::parse(s).unwrap()
    }

    #[test]
    fn server_commands_only_from_the_server() {
        let server = url("https://travel.example.com");
        let ok = |page: &str| check(&url(page), Some(&server), Caller::Server);
        assert_eq!(ok("https://travel.example.com/app/history"), Ok(()));
        for page in [
            "https://auth.example.com/if/flow/login/",
            "http://travel.example.com/app/",
            "https://travel.example.com:444/app/",
            "https://travel.example.com.evil.net/app/",
            "tauri://localhost/index.html",
            "about:blank",
        ] {
            assert_eq!(ok(page), Err(REFUSED), "{page}");
        }
        // No server chosen yet: nobody.
        assert_eq!(
            check(
                &url("https://travel.example.com/app/"),
                None,
                Caller::Server
            ),
            Err(REFUSED)
        );
    }

    #[test]
    fn setup_commands_only_from_the_setup_page() {
        let server = url("https://travel.example.com");
        assert_eq!(
            check(
                &url("tauri://localhost/index.html"),
                Some(&server),
                Caller::Setup
            ),
            Ok(())
        );
        assert_eq!(
            check(
                &url("http://tauri.localhost/index.html"),
                None,
                Caller::Setup
            ),
            Ok(())
        );
        assert_eq!(
            check(
                &url("https://travel.example.com/app/"),
                Some(&server),
                Caller::Setup
            ),
            Err(REFUSED)
        );
        assert_eq!(
            check(
                &url("https://tauri.localhost.evil.net/"),
                None,
                Caller::Setup
            ),
            Err(REFUSED)
        );
    }
}
