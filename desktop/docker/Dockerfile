# Build image for the desktop wrapper (desktop/, D-470): Rust, the WebKitGTK and GTK headers
# Tauri 2 links against on Linux, and the Tauri CLI (its bundler makes the .deb). The base is
# pinned by digest (D-78: at least 14 days old); Debian's security updates are taken at build
# time (D-111). The CLI is compiled here from crates.io with its own lockfile (--locked), so
# every binary in the image is built for this CPU: the host has no AVX. Runs as the caller's
# uid (`./dev desktop …`, scripts/desktop.sh); nothing here needs root at run time.
FROM rust:1.99.1-slim-bookworm@sha256:f2c004e3d2d8b547e8cf7ffbc29205385f4e71d23e53e4e383065db5e9f822cd

# Tauri 2's Linux prerequisites: WebKitGTK 4.1 (webview), GTK 3, librsvg (icons), libxdo (menu
# accelerators), plus pkg-config, a C toolchain and `file` for the bundler.
RUN apt-get update \
 && apt-get upgrade -y \
 && apt-get install -y --no-install-recommends \
      build-essential pkg-config file ca-certificates \
      libwebkit2gtk-4.1-dev libgtk-3-dev librsvg2-dev libxdo-dev libssl-dev \
 && rm -rf /var/lib/apt/lists/*

# Tauri CLI 2.12.6 (2026-11-18). Two jobs keep the compile within the host's memory budget.
ARG TAURI_CLI_VERSION=2.12.6
RUN CARGO_BUILD_JOBS=2 cargo install tauri-cli --version "$TAURI_CLI_VERSION" --locked \
      --root /opt/tauri-cli \
 && rm -rf "$CARGO_HOME/registry" "$CARGO_HOME/git"

# rustfmt and clippy for `./dev desktop test` (the slim image ships without them); made
# readable for the caller's uid.
RUN rustup component add rustfmt clippy && chmod -R a+rX "$RUSTUP_HOME"

ENV PATH=/opt/tauri-cli/bin:$PATH
WORKDIR /src
