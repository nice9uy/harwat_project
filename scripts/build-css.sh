#!/usr/bin/env bash
set -euo pipefail

VERSION="${TAILWIND_VERSION:-v4.3.3}"
BIN="bin/tailwindcss"

# The binary is there and runs. A download cut short (a dropped connection,
# Ctrl+C) used to stay behind as a broken file without the executable bit,
# and every later run then failed on it ("Permission denied") instead of
# fetching it again.
bisa_jalan() {
    [ -x "$1" ] && "$1" --help >/dev/null 2>&1
}

if ! bisa_jalan "$BIN"; then
    mkdir -p bin
    ARCH="$(uname -m)"
    case "$ARCH" in
        aarch64|arm64) ASSET="tailwindcss-linux-arm64" ;;
        x86_64) ASSET="tailwindcss-linux-x64" ;;
        *) echo "Unsupported arch: $ARCH" >&2; exit 1 ;;
    esac
    URL="https://github.com/tailwindlabs/tailwindcss/releases/download/${VERSION}/${ASSET}"
    echo "Mengunduh Tailwind ${VERSION} (${ASSET})..."
    # Into a temporary file first, moved into place only once complete and
    # runnable: bin/tailwindcss is never a half-written file.
    SEMENTARA="$(mktemp bin/.tailwindcss.XXXXXX)"
    trap 'rm -f "$SEMENTARA"' EXIT
    # --fail: an HTTP error stops here instead of saving the error page as the
    # binary; --retry: a dropped connection is tried again.
    if ! curl --fail --location --silent --show-error --retry 3 --retry-delay 2 --connect-timeout 20 \
            -o "$SEMENTARA" "$URL"; then
        echo "Gagal mengunduh Tailwind dari ${URL}. Periksa koneksi internet lalu jalankan lagi." >&2
        exit 1
    fi
    chmod 755 "$SEMENTARA"  # mktemp makes it 600
    if ! bisa_jalan "$SEMENTARA"; then
        echo "Tailwind yang diunduh tidak bisa dijalankan (unduhan rusak?). Jalankan lagi." >&2
        exit 1
    fi
    mv -f "$SEMENTARA" "$BIN"
    trap - EXIT
fi

mkdir -p static/dist
"$BIN" -i static/src/input.css -o static/dist/output.css --minify
