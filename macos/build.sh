#!/bin/sh
# Build AgentsOneQ.app and install it: ./build.sh [folder]   (default: ~/Applications)
# Needs Xcode or its command line tools. The app is signed for this machine only (ad hoc).
set -eu
cd "$(dirname "$0")"
DEST="${1:-$HOME/Applications}"
swift build -c release --product AgentsOneQ
BIN="$(swift build -c release --show-bin-path)/AgentsOneQ"
WORK="$(mktemp -d)"
APP="$WORK/AgentsOneQ.app"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources" "$WORK/AppIcon.iconset"
cp "$BIN" "$APP/Contents/MacOS/AgentsOneQ"
cp Info.plist "$APP/Contents/Info.plist"
for n in 16 32 128 256 512; do
  sips -z $n $n ../assets/icon.png --out "$WORK/AppIcon.iconset/icon_${n}x${n}.png" >/dev/null
  sips -z $((n * 2)) $((n * 2)) ../assets/icon.png --out "$WORK/AppIcon.iconset/icon_${n}x${n}@2x.png" >/dev/null
done
iconutil -c icns "$WORK/AppIcon.iconset" -o "$APP/Contents/Resources/AppIcon.icns"
codesign --force --sign - "$APP"
mkdir -p "$DEST"
if [ -e "$DEST/AgentsOneQ.app" ]; then mv "$DEST/AgentsOneQ.app" "$WORK/AgentsOneQ.old.app"; fi
mv "$APP" "$DEST/AgentsOneQ.app"
echo "$DEST/AgentsOneQ.app"
