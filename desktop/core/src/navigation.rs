//! Where the wrapper's window may go (D-470, threat-model.md "Desktop wrapper").
//!
//! The window shows the configured server and nothing else. Two exceptions: the wrapper's own
//! setup page while the person is choosing a server, and the sign-in provider during a sign-in
//! the server started. Every other web link opens in the system browser; anything else
//! (`file:`, `data:`, custom schemes) goes nowhere.

use crate::server::{is_local_app_url, is_private_host, origin_of, same_origin};
use url::Url;

#[derive(Debug, PartialEq, Eq)]
pub enum Decision {
    /// Load it in the window.
    Allow,
    /// Load it in the window and from now on allow this origin as the sign-in provider.
    AllowSignIn(String),
    /// Open it in the system browser instead.
    External,
    /// Go nowhere.
    Block,
}

/// What the window knows when it decides.
pub struct Context<'a> {
    pub server: Option<&'a Url>,
    /// The setup page is open (first run, or "Change server…" from the menu).
    pub setup: bool,
    /// The provider's origin, learned from the sign-in request the server redirected to.
    pub sign_in_origin: Option<&'a str>,
}

pub fn decide(url: &Url, cx: &Context) -> Decision {
    if is_local_app_url(url) {
        // A remote page can't send the window to the setup page: that page may choose the
        // server.
        return if cx.setup {
            Decision::Allow
        } else {
            Decision::Block
        };
    }
    if url.scheme() == "about" && url.path() == "blank" {
        return Decision::Allow;
    }
    if let Some(server) = cx.server {
        if same_origin(server, url) {
            return Decision::Allow;
        }
        let origin = origin_of(url);
        if origin.is_some() && origin.as_deref() == cx.sign_in_origin {
            return Decision::Allow;
        }
        if let Some(provider) = sign_in_request_origin(url, server) {
            return Decision::AllowSignIn(provider);
        }
    }
    match url.scheme() {
        "https" | "http" | "mailto" => Decision::External,
        _ => Decision::Block,
    }
}

/// An OpenID Connect authorization request back to this server (`response_type=code`, a
/// `client_id`, and a `redirect_uri` on the server's origin) is the server's own sign-in
/// redirect: its origin is the provider's. The provider must be HTTPS, or plain HTTP on the LAN
/// when the server is (the dev stack's mock provider).
fn sign_in_request_origin(url: &Url, server: &Url) -> Option<String> {
    let mut code = false;
    let mut client = false;
    let mut back_here = false;
    for (key, value) in url.query_pairs() {
        match key.as_ref() {
            "response_type" => code = value == "code",
            "client_id" => client = !value.is_empty(),
            "redirect_uri" => {
                back_here = Url::parse(&value)
                    .map(|r| same_origin(&r, server))
                    .unwrap_or(false)
            }
            _ => {}
        }
    }
    if !(code && client && back_here) {
        return None;
    }
    let host = url.host()?;
    let allowed = match url.scheme() {
        "https" => true,
        "http" => server.scheme() == "http" && is_private_host(&host),
        _ => false,
    };
    if allowed {
        origin_of(url)
    } else {
        None
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn url(s: &str) -> Url {
        Url::parse(s).unwrap()
    }

    fn cx<'a>(server: &'a Url, sign_in: Option<&'a str>) -> Context<'a> {
        Context {
            server: Some(server),
            setup: false,
            sign_in_origin: sign_in,
        }
    }

    const AUTHORIZE: &str = "https://auth.example.com/application/o/authorize/?response_type=code\
        &client_id=travel&redirect_uri=https%3A%2F%2Ftravel.example.com%2Fauth%2Fcallback&state=x";

    #[test]
    fn the_server_loads_in_the_window() {
        let server = url("https://travel.example.com");
        assert_eq!(
            decide(
                &url("https://travel.example.com/app/trips/1"),
                &cx(&server, None)
            ),
            Decision::Allow
        );
        assert_eq!(
            decide(
                &url("https://travel.example.com/auth/login"),
                &cx(&server, None)
            ),
            Decision::Allow
        );
    }

    #[test]
    fn other_sites_open_in_the_browser() {
        let server = url("https://travel.example.com");
        for other in [
            "https://www.openstreetmap.org/copyright",
            "http://travel.example.com/app/",
            "https://travel.example.com.evil.net/app/",
            "https://travel.example.com:8443/",
            "mailto:someone@example.com",
        ] {
            assert_eq!(
                decide(&url(other), &cx(&server, None)),
                Decision::External,
                "{other}"
            );
        }
    }

    #[test]
    fn anything_else_goes_nowhere() {
        let server = url("https://travel.example.com");
        for other in [
            "file:///etc/passwd",
            "data:text/html,<script>1</script>",
            "javascript:alert(1)",
            "ftp://example.com/",
            "smb://share/",
        ] {
            assert_eq!(
                decide(&url(other), &cx(&server, None)),
                Decision::Block,
                "{other}"
            );
        }
    }

    #[test]
    fn the_setup_page_only_while_setting_up() {
        let server = url("https://travel.example.com");
        let setup = url("tauri://localhost/index.html");
        assert_eq!(decide(&setup, &cx(&server, None)), Decision::Block);
        let setting_up = Context {
            server: Some(&server),
            setup: true,
            sign_in_origin: None,
        };
        assert_eq!(decide(&setup, &setting_up), Decision::Allow);
        let first_run = Context {
            server: None,
            setup: true,
            sign_in_origin: None,
        };
        assert_eq!(
            decide(&url("http://tauri.localhost/index.html"), &first_run),
            Decision::Allow
        );
        assert_eq!(
            decide(&url("https://example.com/"), &first_run),
            Decision::External
        );
    }

    #[test]
    fn the_servers_sign_in_request_opens_the_provider() {
        let server = url("https://travel.example.com");
        assert_eq!(
            decide(&url(AUTHORIZE), &cx(&server, None)),
            Decision::AllowSignIn("https://auth.example.com".into())
        );
        // The provider's own pages (its login flow) then stay in the window, its links don't.
        let learned = cx(&server, Some("https://auth.example.com"));
        assert_eq!(
            decide(&url("https://auth.example.com/if/flow/login/"), &learned),
            Decision::Allow
        );
        assert_eq!(
            decide(&url("https://auth.example.com.evil.net/"), &learned),
            Decision::External
        );
        assert_eq!(
            decide(&url("https://help.example.com/"), &learned),
            Decision::External
        );
    }

    #[test]
    fn a_sign_in_request_for_another_site_is_just_a_link() {
        let server = url("https://travel.example.com");
        let elsewhere = "https://auth.example.com/authorize?response_type=code&client_id=x\
            &redirect_uri=https%3A%2F%2Fevil.example.net%2Fcb";
        assert_eq!(
            decide(&url(elsewhere), &cx(&server, None)),
            Decision::External
        );
        let no_client = "https://auth.example.com/authorize?response_type=code\
            &redirect_uri=https%3A%2F%2Ftravel.example.com%2Fauth%2Fcallback";
        assert_eq!(
            decide(&url(no_client), &cx(&server, None)),
            Decision::External
        );
        let token = "https://auth.example.com/authorize?response_type=token&client_id=x\
            &redirect_uri=https%3A%2F%2Ftravel.example.com%2Fauth%2Fcallback";
        assert_eq!(decide(&url(token), &cx(&server, None)), Decision::External);
    }

    #[test]
    fn a_plain_http_provider_only_for_a_lan_server() {
        let dev = url("http://192.168.1.20:8780");
        let mock = "http://192.168.1.20:8781/authorize?response_type=code&client_id=travel\
            &redirect_uri=http%3A%2F%2F192.168.1.20%3A8780%2Fauth%2Fcallback";
        assert_eq!(
            decide(&url(mock), &cx(&dev, None)),
            Decision::AllowSignIn("http://192.168.1.20:8781".into())
        );
        let server = url("https://travel.example.com");
        let cleartext = "http://auth.example.com/authorize?response_type=code&client_id=travel\
            &redirect_uri=https%3A%2F%2Ftravel.example.com%2Fauth%2Fcallback";
        assert_eq!(
            decide(&url(cleartext), &cx(&server, None)),
            Decision::External
        );
    }
}
