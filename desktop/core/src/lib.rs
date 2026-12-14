//! The desktop wrapper's rules, kept apart from Tauri so they are tested quickly and alone
//! (D-470): which server, where the window may go, which page may call which command, and what
//! of the watched folder the page may read.

pub mod guard;
pub mod navigation;
pub mod save;
pub mod server;
pub mod settings;
pub mod watch;
