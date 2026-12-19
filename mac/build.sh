#!/bin/bash
# Builds Framekeep.app for Macs with an Apple chip, and Framekeep.dmg to share it.
set -euo pipefail
cd "$(dirname "$0")/.."
python=$PWD/.venv/bin/python
version=$(sed -n 's/^VERSION = "\(.*\)"$/\1/p' engine/__init__.py)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

"$python" make_icon.py "$work/icon.icns"
"$python" -m PyInstaller app.py --noconfirm --clean --onedir --windowed --name Framekeep --icon "$work/icon.icns" \
    --target-arch arm64 --osx-bundle-identifier io.github.dark4pooria.framekeep \
    --add-data "$PWD/ui:ui" --exclude-module tkinter --exclude-module unittest \
    --distpath "$work/dist" --workpath "$work/work" --specpath "$work" --log-level WARN
app=$work/dist/Framekeep.app

mkdir "$app/Contents/Helpers"
cp bin/yt-dlp bin/ffmpeg bin/deno "$app/Contents/Helpers"
cp installer/licences.txt "$app/Contents/Resources"
set_info() { plutil -replace "$1" "-$2" "$3" "$app/Contents/Info.plist"; }
set_info CFBundleShortVersionString string "$version"
set_info CFBundleVersion string "$version"
set_info LSMinimumSystemVersion string 13.0
set_info LSArchitecturePriority json '["arm64"]'
set_info LSApplicationCategoryType string public.app-category.video

# Macs with an Apple chip only run signed programs. This signature names no one: Apple's certificate costs money.
for tool in "$app"/Contents/Helpers/*; do
    codesign --verify --strict "$tool" 2>/dev/null || codesign --force --sign - "$tool"
done
codesign --force --sign - "$app"
codesign --verify --deep --strict "$app"
if [[ $(lipo -archs "$app/Contents/MacOS/Framekeep") != arm64 ]]; then
    echo "Framekeep should be for Apple chips only." >&2
    exit 1
fi

"$python" mac/background.py "$work"
tiffutil -cathidpicheck "$work/background.png" "$work/background@2x.png" -out "$work/background.tiff" >/dev/null
rm -f Framekeep.dmg
"$python" -m dmgbuild -s mac/dmg.py -D app="$app" -D background="$work/background.tiff" -D icon="$work/icon.icns" Framekeep Framekeep.dmg
hdiutil verify -quiet Framekeep.dmg
# A disk image can add something to the app that breaks its signature, and a Mac would then call it damaged.
hdiutil attach -quiet -readonly -nobrowse -mountpoint "$work/image" Framekeep.dmg
codesign --verify --deep --strict "$work/image/Framekeep.app" && sound=yes || sound=no
hdiutil detach -quiet "$work/image"
if [[ $sound != yes ]]; then
    echo "The app in the disk image has a broken signature." >&2
    exit 1
fi
ls -lh Framekeep.dmg
