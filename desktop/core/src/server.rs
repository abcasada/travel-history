//! The server the wrapper loads (D-470): chosen on first run, stored, never built in.
//!
//! Only an origin is kept (`scheme://host[:port]`): the app lives at `/app/` and its API at
//! `/api/`, so a path prefix can't work. HTTPS anywhere; plain HTTP only to a loopback or
//! private address or a LAN name (the dev stack before go-live), the same rule as the Android
//! companion's debug builds (android/core PairLink.isPrivateHost).

use std::net::{Ipv4Addr, Ipv6Addr};
use url::{Host, Url};

/// Why a typed address was refused; the setup page shows the sentence.
#[derive(Debug, PartialEq, Eq)]
pub enum ServerError {
    Invalid,
    Credentials,
    Cleartext,
}

impl ServerError {
    pub fn sentence(&self) -> &'static str {
        match self {
            ServerError::Invalid => "That isn't a web address. Type it like https://travel.example.com.",
            ServerError::Credentials => "The address can't contain a user name or password.",
            ServerError::Cleartext => {
                "Use https://. Plain http:// works only for a server on this computer or your home network."
            }
        }
    }
}

/// Parses what the person typed into the server's origin, e.g. `https://travel.example.com`.
/// A bare host name means HTTPS. Any path, query or fragment is dropped.
pub fn parse_server(input: &str) -> Result<Url, ServerError> {
    let text = input.trim();
    if text.is_empty() || text.chars().any(char::is_whitespace) {
        return Err(ServerError::Invalid);
    }
    let with_scheme = if text.contains("://") {
        text.to_string()
    } else {
        format!("https://{text}")
    };
    let url = Url::parse(&with_scheme).map_err(|_| ServerError::Invalid)?;
    if !url.username().is_empty() || url.password().is_some() {
        return Err(ServerError::Credentials);
    }
    let host = url.host().ok_or(ServerError::Invalid)?;
    match url.scheme() {
        "https" => {}
        "http" if is_private_host(&host) => {}
        "http" => return Err(ServerError::Cleartext),
        _ => return Err(ServerError::Invalid),
    }
    let origin = url.origin().ascii_serialization();
    Url::parse(&origin).map_err(|_| ServerError::Invalid)
}

/// The origin string of a URL (`https://host[:port]`), or None for opaque origins
/// (`data:`, `about:`, custom schemes without a host).
pub fn origin_of(url: &Url) -> Option<String> {
    match url.origin() {
        url::Origin::Tuple(..) => Some(url.origin().ascii_serialization()),
        url::Origin::Opaque(_) => None,
    }
}

pub fn same_origin(a: &Url, b: &Url) -> bool {
    match (origin_of(a), origin_of(b)) {
        (Some(x), Some(y)) => x == y,
        _ => false,
    }
}

/// The page the wrapper opens on a server.
pub fn app_url(server: &Url) -> Url {
    server.join("/app/").expect("an origin joins with a path")
}

/// A host plain HTTP may go to: loopback, private, link-local or carrier-grade NAT (VPN)
/// addresses, `localhost`, and LAN names (no dot, `.lan`, `.local`, `.home.arpa`,
/// `.internal`). Literal addresses only: names are never resolved here.
pub fn is_private_host(host: &Host<&str>) -> bool {
    match host {
        Host::Ipv4(ip) => is_private_v4(*ip),
        Host::Ipv6(ip) => is_private_v6(*ip),
        Host::Domain(name) => {
            let name = name.to_ascii_lowercase();
            name == "localhost"
                || name.ends_with(".localhost")
                || !name.contains('.')
                || [".lan", ".local", ".home.arpa", ".internal"]
                    .iter()
                    .any(|suffix| name.ends_with(suffix))
        }
    }
}

fn is_private_v4(ip: Ipv4Addr) -> bool {
    let [a, b, ..] = ip.octets();
    ip.is_loopback()
        || ip.is_private()
        || ip.is_link_local()
        || (a == 100 && (64..=127).contains(&b))
}

fn is_private_v6(ip: Ipv6Addr) -> bool {
    let first = ip.segments()[0];
    ip.is_loopback() || (first & 0xffc0) == 0xfe80 || (first & 0xfe00) == 0xfc00
}

/// The wrapper's own bundled pages (first-run setup): `tauri://localhost` on Linux and
/// macOS, `http(s)://tauri.localhost` on Windows.
pub fn is_local_app_url(url: &Url) -> bool {
    match url.scheme() {
        "tauri" => url.host_str() == Some("localhost"),
        "http" | "https" => url.host_str() == Some("tauri.localhost"),
        _ => false,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn ok(input: &str) -> String {
        parse_server(input).unwrap().as_str().to_string()
    }

    #[test]
    fn https_hosts_are_kept_as_origins() {
        assert_eq!(
            ok("https://travel.example.com"),
            "https://travel.example.com/"
        );
        assert_eq!(ok("travel.example.com"), "https://travel.example.com/");
        assert_eq!(
            ok("  https://Travel.Example.com/app/trips/3?x=1#y "),
            "https://travel.example.com/"
        );
        assert_eq!(
            ok("https://travel.example.com:8443"),
            "https://travel.example.com:8443/"
        );
        assert_eq!(
            ok("https://travel.example.com:443"),
            "https://travel.example.com/"
        );
    }

    #[test]
    fn plain_http_only_on_the_lan() {
        assert_eq!(ok("http://192.168.1.20:8780"), "http://192.168.1.20:8780/");
        assert_eq!(ok("http://10.0.0.5"), "http://10.0.0.5/");
        assert_eq!(ok("http://172.20.1.1"), "http://172.20.1.1/");
        assert_eq!(ok("http://100.100.1.1"), "http://100.100.1.1/");
        assert_eq!(ok("http://127.0.0.1:8784"), "http://127.0.0.1:8784/");
        assert_eq!(ok("http://localhost:8784"), "http://localhost:8784/");
        assert_eq!(ok("http://homeserver:8780"), "http://homeserver:8780/");
        assert_eq!(ok("http://server.lan:8780"), "http://server.lan:8780/");
        assert_eq!(ok("http://server.home.arpa"), "http://server.home.arpa/");
        assert_eq!(ok("http://[::1]:8780"), "http://[::1]:8780/");
        assert_eq!(ok("http://[fd00::1]"), "http://[fd00::1]/");
        for public in [
            "http://travel.example.com",
            "http://8.8.8.8",
            "http://172.32.0.1",
            "http://100.128.0.1",
            "http://[2001:db8::1]",
            "http://localhost.example.com",
        ] {
            assert_eq!(
                parse_server(public),
                Err(ServerError::Cleartext),
                "{public}"
            );
        }
    }

    #[test]
    fn refuses_other_schemes_credentials_and_junk() {
        assert_eq!(parse_server(""), Err(ServerError::Invalid));
        assert_eq!(
            parse_server("file:///etc/passwd"),
            Err(ServerError::Invalid)
        );
        assert_eq!(parse_server("ftp://example.com"), Err(ServerError::Invalid));
        assert_eq!(
            parse_server("javascript:alert(1)"),
            Err(ServerError::Invalid)
        );
        assert_eq!(parse_server("tauri://localhost"), Err(ServerError::Invalid));
        assert_eq!(parse_server("https://a b.com"), Err(ServerError::Invalid));
        assert_eq!(
            parse_server("https://user:pw@example.com"),
            Err(ServerError::Credentials)
        );
        assert_eq!(
            parse_server("https://user@example.com"),
            Err(ServerError::Credentials)
        );
    }

    #[test]
    fn origins_compare_scheme_host_and_port() {
        let server = parse_server("https://travel.example.com").unwrap();
        let same = Url::parse("https://travel.example.com/app/trips/1").unwrap();
        let other_port = Url::parse("https://travel.example.com:8443/app/").unwrap();
        let http = Url::parse("http://travel.example.com/app/").unwrap();
        let sub = Url::parse("https://evil.travel.example.com/app/").unwrap();
        let suffix = Url::parse("https://travel.example.com.evil.net/app/").unwrap();
        assert!(same_origin(&server, &same));
        for url in [other_port, http, sub, suffix] {
            assert!(!same_origin(&server, &url), "{url}");
        }
        assert!(!same_origin(
            &server,
            &Url::parse("data:text/html,hi").unwrap()
        ));
    }

    #[test]
    fn app_url_is_under_app() {
        let server = parse_server("https://travel.example.com").unwrap();
        assert_eq!(app_url(&server).as_str(), "https://travel.example.com/app/");
    }

    #[test]
    fn local_app_urls() {
        assert!(is_local_app_url(
            &Url::parse("tauri://localhost/index.html").unwrap()
        ));
        assert!(is_local_app_url(
            &Url::parse("http://tauri.localhost/index.html").unwrap()
        ));
        assert!(!is_local_app_url(
            &Url::parse("https://localhost/").unwrap()
        ));
        assert!(!is_local_app_url(&Url::parse("tauri://evil/").unwrap()));
    }
}
