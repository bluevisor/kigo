#!/bin/sh
# Builds Kigo.app for macOS into mac/dist, signed with the Developer ID.
#   mac/build.sh             build mac/dist/Kigo.app
#   mac/build.sh --install   and replace /Applications/Kigo.app, then start it
#   mac/build.sh --release   and notarize it into the release's Mac files:
#                              kigo-<version>-macos-arm64.dmg      Apple silicon
#                              kigo-<version>-macos-x86_64.dmg     Intel
#                              kigo-<version>-macos-universal.dmg  either
#                              kigo-<version>-macos-universal.zip  what Kigo's
#                                                                  updater downloads
#                            (KIGO_NOTARY_PROFILE names the notarytool keychain
#                            profile)
set -e
cd "$(dirname "$0")"
VERSION=$(tr -d ' \n' < ../VERSION)
APP=dist/Kigo.app

swift build -c release --arch arm64 --arch x86_64
BIN=$(swift build -c release --arch arm64 --arch x86_64 --show-bin-path)/Kigo

rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$BIN" "$APP/Contents/MacOS/Kigo"

# The icon: the ginkgo leaf from the Haiku package, on a macOS tile.
ICONSET=.build/Kigo.iconset
if [ ! -f .build/Kigo.icns ] || [ ../haiku/kigo.svg -nt .build/Kigo.icns ]; then
	rm -rf "$ICONSET" && mkdir -p "$ICONSET"
	swift scripts/mkicon.swift ../haiku/kigo.svg .build/icon-1024.png
	for s in 16 32 128 256 512; do
		sips -z $s $s .build/icon-1024.png --out "$ICONSET/icon_${s}x${s}.png" >/dev/null
		d=$((s * 2))
		sips -z $d $d .build/icon-1024.png --out "$ICONSET/icon_${s}x${s}@2x.png" >/dev/null
	done
	iconutil -c icns "$ICONSET" -o .build/Kigo.icns
fi
cp .build/Kigo.icns "$APP/Contents/Resources/Kigo.icns"
cp ../haiku/kigo.svg "$APP/Contents/Resources/kigo-leaf.svg"

cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>CFBundleExecutable</key><string>Kigo</string>
	<key>CFBundleIdentifier</key><string>com.bluevisor.kigo</string>
	<key>CFBundleName</key><string>Kigo</string>
	<key>CFBundleDisplayName</key><string>Kigo</string>
	<key>CFBundlePackageType</key><string>APPL</string>
	<key>CFBundleShortVersionString</key><string>$VERSION</string>
	<key>CFBundleVersion</key><string>$VERSION</string>
	<key>CFBundleIconFile</key><string>Kigo</string>
	<key>LSMinimumSystemVersion</key><string>14.0</string>
	<key>LSUIElement</key><true/>
	<key>LSApplicationCategoryType</key><string>public.app-category.productivity</string>
	<key>NSAppleEventsUsageDescription</key><string>Kigo runs shell commands in Terminal and asks Finder and System Events to empty the Trash, restart, shut down, log out or switch dark mode when you pick those commands.</string>
	<key>NSHumanReadableCopyright</key><string>© 2026 John Zheng</string>
</dict>
</plist>
PLIST

IDENTITY=${KIGO_SIGN_IDENTITY:-$(security find-identity -v -p codesigning | sed -n 's/.*"\(Developer ID Application[^"]*\)".*/\1/p' | head -1)}
# Notarization needs a secure timestamp; local builds skip the round trip.
TIMESTAMP=--timestamp=none
[ "$1" = "--release" ] && TIMESTAMP=--timestamp
if [ -n "$IDENTITY" ]; then
	codesign --force --options runtime $TIMESTAMP --sign "$IDENTITY" "$APP"
else
	codesign --force --sign - "$APP"
fi
echo "built $APP ($VERSION, signed by ${IDENTITY:-ad hoc})"

if [ "$1" = "--install" ]; then
	pkill -x Kigo 2>/dev/null && sleep 0.5 || true
	rm -rf /Applications/Kigo.app
	cp -R "$APP" /Applications/Kigo.app
	open /Applications/Kigo.app
	echo "installed /Applications/Kigo.app"
fi

# Sends $1 (a zip or a disk image) to Apple's notary and waits for its answer.
notarize() {
	xcrun notarytool submit "$1" --keychain-profile "${KIGO_NOTARY_PROFILE:-terminal-cam-notary}" \
		--wait > "$1.log" 2>&1 || { cat "$1.log"; return 1; }
	grep -q "status: Accepted" "$1.log" || { cat "$1.log"; return 1; }
	rm -f "$1.log"
}

# Releases app $1 as disk image $2, the download: the app is notarized and
# stapled first, so the copy dragged out of the image carries its own ticket,
# then the image (the app beside an Applications shortcut) is signed,
# notarized and stapled too. With a $3, the stapled app is also zipped there.
release() {
	stage="${2%.dmg}.stage"
	rm -rf "$2" "$2.zip" "$stage" && mkdir -p "$stage" || return 1
	ditto -c -k --keepParent "$1" "$2.zip" && notarize "$2.zip" || return 1
	rm -f "$2.zip"
	xcrun stapler staple "$1" > /dev/null || return 1
	if [ -n "$3" ]; then
		rm -f "$3"
		ditto -c -k --keepParent "$1" "$3" || return 1
		echo "released $3"
	fi
	cp -R "$1" "$stage/Kigo.app" && ln -s /Applications "$stage/Applications" || return 1
	hdiutil create -quiet -ov -volname Kigo -srcfolder "$stage" -format UDZO "$2" || return 1
	rm -rf "$stage"
	codesign --force --timestamp --sign "$IDENTITY" "$2" || return 1
	notarize "$2" && xcrun stapler staple "$2" > /dev/null || return 1
	echo "released $2"
}

if [ "$1" = "--release" ]; then
	# One-architecture copies: the universal binary thinned, then signed again.
	for arch in arm64 x86_64; do
		rm -rf "dist/$arch" && mkdir -p "dist/$arch"
		cp -R "$APP" "dist/$arch/Kigo.app"
		lipo "$APP/Contents/MacOS/Kigo" -thin $arch -output "dist/$arch/Kigo.app/Contents/MacOS/Kigo"
		codesign --force --options runtime --timestamp --sign "$IDENTITY" "dist/$arch/Kigo.app"
	done
	# The three go to the notary at once (two round trips of a few minutes each).
	release "$APP" "dist/kigo-$VERSION-macos-universal.dmg" "dist/kigo-$VERSION-macos-universal.zip" & universal=$!
	release dist/arm64/Kigo.app "dist/kigo-$VERSION-macos-arm64.dmg" & arm=$!
	release dist/x86_64/Kigo.app "dist/kigo-$VERSION-macos-x86_64.dmg" & intel=$!
	failed=0
	for job in $universal $arm $intel; do wait $job || failed=1; done
	[ $failed = 0 ] || { echo "notarization failed" >&2; exit 1; }
fi
