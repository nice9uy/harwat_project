#!/usr/bin/env bash
set -euo pipefail

VERSION="${TAILWIND_VERSION:-v4.3.3}"
BIN="bin/tailwindcss"

ARCH="$(uname -m)"
case "$ARCH" in
    aarch64|arm64) ASSET="tailwindcss-linux-arm64" ;;
    x86_64) ASSET="tailwindcss-linux-x64" ;;
    *) echo "Unsupported arch: $ARCH" >&2; exit 1 ;;
esac

# The binary is downloaded and then run, so it must be the one Tailwind
# published: its SHA-256 is checked against the value pinned here (taken from
# the release's sha256sums.txt), not against anything fetched next to it. A
# tampered or truncated file is refused. Another TAILWIND_VERSION needs its
# own TAILWIND_SHA256 (from that release's sha256sums.txt).
if [ -n "${TAILWIND_SHA256:-}" ]; then
    SHA_TERCATAT="$TAILWIND_SHA256"
else
    case "${VERSION}/${ASSET}" in
        v4.3.3/tailwindcss-linux-x64) SHA_TERCATAT="dc61b3ac6b8c9ca874c0cc4c57b2409791a64c5540404ca5f5367360babc313a" ;;
        v4.3.3/tailwindcss-linux-arm64) SHA_TERCATAT="55fd0b241214eff3de1e8ee4f22796662f2d2e7a49bcfca7477cfd0bac398195" ;;
        *)
            echo "Tidak ada checksum tercatat untuk Tailwind ${VERSION} (${ASSET})." >&2
            echo "Isi TAILWIND_SHA256 dengan nilainya dari sha256sums.txt rilis itu." >&2
            exit 1 ;;
    esac
fi

sha256() {
    if command -v sha256sum >/dev/null 2>&1; then
        sha256sum "$1" | cut -d' ' -f1
    else
        shasum -a 256 "$1" | cut -d' ' -f1
    fi
}

# The binary is there, is the published one and runs. A download cut short
# (a dropped connection, Ctrl+C) used to stay behind as a broken file without
# the executable bit, and every later run then failed on it ("Permission
# denied") instead of fetching it again.
bisa_jalan() {
    [ -x "$1" ] && "$1" --help >/dev/null 2>&1
}
asli() {
    [ -f "$1" ] && [ "$(sha256 "$1")" = "$SHA_TERCATAT" ]
}

if ! asli "$BIN" || ! bisa_jalan "$BIN"; then
    mkdir -p bin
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
    if ! asli "$SEMENTARA"; then
        echo "Tailwind yang diunduh tidak sama dengan yang dirilis (SHA-256 berbeda): tidak dipakai." >&2
        echo "  diharapkan: ${SHA_TERCATAT}" >&2
        echo "  didapat:    $(sha256 "$SEMENTARA")" >&2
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
