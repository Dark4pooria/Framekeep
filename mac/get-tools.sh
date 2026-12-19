#!/bin/bash
# Downloads yt-dlp, FFmpeg and Deno for Macs with an Apple chip into bin.
# yt-dlp and Deno come from their makers, and FFmpeg from Martin Riedl's builds, as FFmpeg itself offers none.
# Each download must match the checksum published for it.
set -euo pipefail
cd "$(dirname "$0")/.."
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

get() { curl --fail --silent --show-error --location --proto '=https' --retry 5 --retry-all-errors --max-time 600 "$@"; }

get_checked() { # address, address of the checksums, name in the list of checksums
    get "$1" --output "$work/$3"
    local expected actual
    expected=$(get "$2" | awk -v name="$3" '$2 == name { print $1 }')
    actual=$(shasum -a 256 "$work/$3" | cut -d' ' -f1)
    if [[ ! $expected =~ ^[0-9a-f]{64}$ || $expected != "$actual" ]]; then
        echo "$1 doesn't match its checksum, so it wasn't used." >&2
        exit 1
    fi
}

mkdir -p bin

ytdlp=https://github.com/yt-dlp/yt-dlp/releases/latest/download
get_checked $ytdlp/yt-dlp_macos $ytdlp/SHA2-256SUMS yt-dlp_macos
cp "$work/yt-dlp_macos" bin/yt-dlp

deno=https://github.com/denoland/deno/releases/latest/download/deno-aarch64-apple-darwin.zip
get_checked $deno $deno.sha256sum deno-aarch64-apple-darwin.zip
unzip -qo "$work/deno-aarch64-apple-darwin.zip" deno -d bin

# The address of the latest release leads to a numbered one, which has the checksum next to it.
ffmpeg=$(get --range 0-0 --output /dev/null --write-out '%{url_effective}' https://ffmpeg.martin-riedl.de/redirect/latest/macos/arm64/release/ffmpeg.zip)
get_checked "$ffmpeg" "$ffmpeg.sha256" ffmpeg.zip
unzip -qo "$work/ffmpeg.zip" ffmpeg -d bin
# That checksum is from the same place as the file, so also check that he signed it and Apple looked at it.
codesign --verify --strict -R='anchor apple generic and certificate leaf[subject.OU] = "KU3N25YGLU"' bin/ffmpeg
codesign --verify -R=notarized --check-notarization bin/ffmpeg

chmod 755 bin/yt-dlp bin/deno bin/ffmpeg
ls -lh bin
