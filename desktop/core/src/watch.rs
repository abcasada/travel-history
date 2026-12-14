//! The watched folder (D-470): opt-in, off by default. The person picks one folder in a native
//! dialog; the wrapper then offers new Timeline exports (`*.json`) that appear directly in it.
//!
//! The page never names a path. It sees file names, sizes and times from the one folder, and
//! reads a file only by its name, read-only, in bounded chunks. Names with separators, `..`,
//! hidden files, symbolic links, subfolders and anything not `.json` are refused.

use serde::Serialize;
use std::collections::HashSet;
use std::fs::{self, File};
use std::io::{Read, Seek, SeekFrom};
use std::path::{Path, PathBuf};
use std::time::UNIX_EPOCH;

/// The most one read may return; the page asks for a server chunk in several reads.
pub const MAX_READ: u64 = 8 * 1024 * 1024;

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Entry {
    pub name: String,
    pub size: u64,
    /// Last change, milliseconds since 1970 (UTC).
    pub modified_ms: u64,
}

impl Entry {
    /// What "already imported or ignored" remembers: a new export under the same name differs
    /// in size or time.
    pub fn fingerprint(&self) -> String {
        format!("{}|{}|{}", self.name, self.size, self.modified_ms)
    }
}

#[derive(Debug, PartialEq, Eq)]
pub enum ScopeError {
    BadName,
    NotFound,
    NotAFile,
    OutOfRange,
}

impl ScopeError {
    pub fn sentence(&self) -> &'static str {
        match self {
            ScopeError::BadName => "That isn't a file in the watched folder.",
            ScopeError::NotFound => "The file is no longer in the watched folder.",
            ScopeError::NotAFile => "That isn't a plain file.",
            ScopeError::OutOfRange => "That part of the file doesn't exist.",
        }
    }
}

/// A plain `.json` file name: no separators, no `..`, not hidden, no control characters.
pub fn valid_name(name: &str) -> bool {
    !name.is_empty()
        && name.len() <= 255
        && !name.starts_with('.')
        && !name.contains(['/', '\\', ':'])
        && !name.chars().any(char::is_control)
        && name.to_ascii_lowercase().ends_with(".json")
}

/// The path of `name` inside `folder`, if it is a regular file there (not a link, not in a
/// subfolder). The folder itself is resolved first, so a folder reached through a link works,
/// but a link inside it never does.
pub fn scoped_file(folder: &Path, name: &str) -> Result<PathBuf, ScopeError> {
    if !valid_name(name) {
        return Err(ScopeError::BadName);
    }
    let folder = fs::canonicalize(folder).map_err(|_| ScopeError::NotFound)?;
    let path = folder.join(name);
    if path.parent() != Some(folder.as_path()) {
        return Err(ScopeError::BadName);
    }
    let meta = fs::symlink_metadata(&path).map_err(|_| ScopeError::NotFound)?;
    if !meta.file_type().is_file() {
        return Err(ScopeError::NotAFile);
    }
    Ok(path)
}

/// The `.json` files directly in the folder, newest first; links, hidden files and folders
/// are left out.
pub fn list(folder: &Path) -> Vec<Entry> {
    let Ok(dir) = fs::read_dir(folder) else {
        return Vec::new();
    };
    let mut entries: Vec<Entry> = dir
        .filter_map(Result::ok)
        .filter_map(|item| {
            let name = item.file_name().into_string().ok()?;
            if !valid_name(&name) {
                return None;
            }
            // DirEntry::metadata doesn't follow links.
            let meta = item.metadata().ok()?;
            if !meta.file_type().is_file() {
                return None;
            }
            let modified_ms = meta
                .modified()
                .ok()
                .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
                .map_or(0, |d| d.as_millis() as u64);
            Some(Entry {
                name,
                size: meta.len(),
                modified_ms,
            })
        })
        .collect();
    entries.sort_by(|a, b| b.modified_ms.cmp(&a.modified_ms).then(a.name.cmp(&b.name)));
    entries
}

/// The files the page should offer: not yet imported or ignored.
pub fn offered(folder: &Path, handled: &HashSet<String>) -> Vec<Entry> {
    list(folder)
        .into_iter()
        .filter(|e| !handled.contains(&e.fingerprint()))
        .collect()
}

/// Up to `length` bytes (at most [MAX_READ]) of `name` from `offset`.
pub fn read_chunk(
    folder: &Path,
    name: &str,
    offset: u64,
    length: u64,
) -> Result<Vec<u8>, ScopeError> {
    let path = scoped_file(folder, name)?;
    let mut file = File::open(&path).map_err(|_| ScopeError::NotFound)?;
    let size = file.metadata().map_err(|_| ScopeError::NotFound)?.len();
    if offset > size {
        return Err(ScopeError::OutOfRange);
    }
    let length = length.min(MAX_READ).min(size - offset);
    file.seek(SeekFrom::Start(offset))
        .map_err(|_| ScopeError::OutOfRange)?;
    let mut bytes = Vec::with_capacity(length as usize);
    file.take(length)
        .read_to_end(&mut bytes)
        .map_err(|_| ScopeError::NotFound)?;
    Ok(bytes)
}

/// Files to announce: changed since watching began (`since_ms`; exports already lying in the
/// folder are offered on the page but not announced), unchanged in size and time since the last
/// poll (a download still being written changes between polls), and not announced before.
pub fn settled_new(
    previous: &[Entry],
    now: &[Entry],
    announced: &HashSet<String>,
    since_ms: u64,
) -> Vec<Entry> {
    now.iter()
        .filter(|e| {
            e.modified_ms >= since_ms
                && previous.contains(e)
                && !announced.contains(&e.fingerprint())
        })
        .cloned()
        .collect()
}

/// Standard base64 with padding: a watched file's bytes travel to the page as a string (the
/// server's CSP blocks Tauri's binary IPC channel, and its fallback sends raw bytes as a JSON
/// array, four times larger).
pub fn base64(bytes: &[u8]) -> String {
    const ABC: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::with_capacity(bytes.len().div_ceil(3) * 4);
    for chunk in bytes.chunks(3) {
        let n = (u32::from(chunk[0]) << 16)
            | (u32::from(*chunk.get(1).unwrap_or(&0)) << 8)
            | u32::from(*chunk.get(2).unwrap_or(&0));
        for i in 0..4 {
            if i <= chunk.len() {
                out.push(ABC[((n >> (18 - 6 * i)) & 63) as usize] as char);
            } else {
                out.push('=');
            }
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicUsize, Ordering};

    static NEXT: AtomicUsize = AtomicUsize::new(0);

    /// A fresh temporary folder per test (no tempfile crate: one less dependency).
    fn temp() -> PathBuf {
        let n = NEXT.fetch_add(1, Ordering::SeqCst);
        let dir =
            std::env::temp_dir().join(format!("travel-desktop-test-{}-{n}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn names_are_plain_json_files() {
        assert!(valid_name("Timeline.json"));
        assert!(valid_name("location-history (1).JSON"));
        for bad in [
            "",
            ".hidden.json",
            "../Timeline.json",
            "sub/Timeline.json",
            "sub\\Timeline.json",
            "C:Timeline.json",
            "Timeline.json.exe",
            "notes.txt",
            "a\nb.json",
            "..",
        ] {
            assert!(!valid_name(bad), "{bad:?}");
        }
    }

    #[test]
    fn reads_only_files_directly_in_the_folder() {
        let root = temp();
        let folder = root.join("watched");
        fs::create_dir(&folder).unwrap();
        fs::write(folder.join("Timeline.json"), b"{\"a\":1}").unwrap();
        fs::write(root.join("secret.json"), b"secret").unwrap();
        fs::create_dir(folder.join("sub.json")).unwrap();

        assert_eq!(
            read_chunk(&folder, "Timeline.json", 0, 100).unwrap(),
            b"{\"a\":1}"
        );
        assert_eq!(read_chunk(&folder, "Timeline.json", 2, 3).unwrap(), b"a\":");
        assert_eq!(read_chunk(&folder, "Timeline.json", 7, 100).unwrap(), b"");
        assert_eq!(
            read_chunk(&folder, "Timeline.json", 8, 1),
            Err(ScopeError::OutOfRange)
        );
        assert_eq!(
            read_chunk(&folder, "../secret.json", 0, 10),
            Err(ScopeError::BadName)
        );
        assert_eq!(
            read_chunk(&folder, "missing.json", 0, 10),
            Err(ScopeError::NotFound)
        );
        assert_eq!(
            read_chunk(&folder, "sub.json", 0, 10),
            Err(ScopeError::NotAFile)
        );
        assert_eq!(
            read_chunk(&folder, "/etc/passwd", 0, 10),
            Err(ScopeError::BadName)
        );
    }

    #[cfg(unix)]
    #[test]
    fn links_inside_the_folder_are_refused() {
        let root = temp();
        let folder = root.join("watched");
        fs::create_dir(&folder).unwrap();
        fs::write(root.join("secret.json"), b"secret").unwrap();
        std::os::unix::fs::symlink(root.join("secret.json"), folder.join("link.json")).unwrap();
        assert_eq!(
            read_chunk(&folder, "link.json", 0, 10),
            Err(ScopeError::NotAFile)
        );
        assert!(list(&folder).is_empty());
        // The watched folder itself may be reached through a link.
        std::os::unix::fs::symlink(&folder, root.join("alias")).unwrap();
        fs::write(folder.join("Timeline.json"), b"{}").unwrap();
        assert_eq!(
            read_chunk(&root.join("alias"), "Timeline.json", 0, 10).unwrap(),
            b"{}"
        );
    }

    #[test]
    fn reads_are_bounded() {
        let folder = temp();
        fs::write(
            folder.join("big.json"),
            vec![b'x'; (MAX_READ + 10) as usize],
        )
        .unwrap();
        assert_eq!(
            read_chunk(&folder, "big.json", 0, u64::MAX).unwrap().len() as u64,
            MAX_READ
        );
        assert_eq!(
            read_chunk(&folder, "big.json", MAX_READ, u64::MAX)
                .unwrap()
                .len(),
            10
        );
    }

    #[test]
    fn lists_json_files_and_leaves_out_handled_ones() {
        let folder = temp();
        fs::write(folder.join("Timeline.json"), b"{}").unwrap();
        fs::write(folder.join("photo.jpg"), b"x").unwrap();
        fs::write(folder.join(".partial.json"), b"x").unwrap();
        fs::create_dir(folder.join("dir.json")).unwrap();
        let all = list(&folder);
        assert_eq!(
            all.iter().map(|e| e.name.as_str()).collect::<Vec<_>>(),
            ["Timeline.json"]
        );
        assert_eq!(all[0].size, 2);
        let mut handled = HashSet::new();
        assert_eq!(offered(&folder, &handled).len(), 1);
        handled.insert(all[0].fingerprint());
        assert!(offered(&folder, &handled).is_empty());
        assert!(list(&folder.join("missing")).is_empty());
    }

    #[test]
    fn announces_a_file_once_it_has_settled() {
        let a1 = Entry {
            name: "Timeline.json".into(),
            size: 10,
            modified_ms: 1,
        };
        let a2 = Entry {
            name: "Timeline.json".into(),
            size: 20,
            modified_ms: 2,
        };
        let none = HashSet::new();
        // Still growing between polls: not yet.
        assert!(settled_new(
            std::slice::from_ref(&a1),
            std::slice::from_ref(&a2),
            &none,
            0
        )
        .is_empty());
        // The same on two polls: announce it, once.
        assert_eq!(
            settled_new(
                std::slice::from_ref(&a2),
                std::slice::from_ref(&a2),
                &none,
                0
            ),
            vec![a2.clone()]
        );
        let announced: HashSet<String> = [a2.fingerprint()].into();
        assert!(settled_new(
            std::slice::from_ref(&a2),
            std::slice::from_ref(&a2),
            &announced,
            0
        )
        .is_empty());
        // Older than the watch: offered on the page, never announced.
        assert!(settled_new(
            std::slice::from_ref(&a2),
            std::slice::from_ref(&a2),
            &none,
            3
        )
        .is_empty());
    }

    #[test]
    fn base64_matches_the_standard() {
        assert_eq!(base64(b""), "");
        assert_eq!(base64(b"f"), "Zg==");
        assert_eq!(base64(b"fo"), "Zm8=");
        assert_eq!(base64(b"foo"), "Zm9v");
        assert_eq!(base64(b"foobar"), "Zm9vYmFy");
        assert_eq!(base64(&[0xff, 0xfe, 0x00, 0x10]), "//4AEA==");
    }
}
