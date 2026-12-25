#!/bin/bash
# Build dist/Burro.pkg (Apple silicon and Intel). Needs the Xcode command line tools.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd); root=$(dirname "$here"); build=$root/build
rm -rf "$build"; app=$build/root/Applications/Burro.app
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources" "$root/dist"
for arch in arm64 x86_64; do
  swiftc -O -swift-version 5 -target $arch-apple-macos13.0 "$here"/*.swift -o "$build/Burro-$arch" &
  pids+=($!)
done
for pid in "${pids[@]}"; do wait "$pid"; done
lipo -create "$build"/Burro-* -output "$app/Contents/MacOS/Burro"
cp "$here/Info.plist" "$app/Contents/"
icons=$build/Burro.iconset; mkdir "$icons"
for s in 16 32 128 256 512; do
  sips -z $s $s "$root/assets/burro.png" --out "$icons/icon_${s}x$s.png" >/dev/null
  sips -z $((s*2)) $((s*2)) "$root/assets/burro.png" --out "$icons/icon_${s}x$s@2x.png" >/dev/null
done
iconutil -c icns "$icons" -o "$app/Contents/Resources/Burro.icns"
codesign --force --sign - "$app" # ad-hoc: runs, but is not tied to an Apple developer account
pkgbuild --analyze --root "$build/root" "$build/parts.plist"
plutil -replace 0.BundleIsRelocatable -bool NO "$build/parts.plist" # always install to /Applications
pkgbuild --root "$build/root" --component-plist "$build/parts.plist" --identifier io.github.franticcoding.Burro \
  --version 1.0.0 --install-location / "$build/Burro-app.pkg"
cat > "$build/distribution.xml" <<XML
<?xml version="1.0" encoding="utf-8"?>
<installer-gui-script minSpecVersion="2">
  <title>Burro</title>
  <options customize="never" require-scripts="false" hostArchitectures="arm64,x86_64"/>
  <volume-check><allowed-os-versions><os-version min="13.0"/></allowed-os-versions></volume-check>
  <choices-outline><line choice="burro"/></choices-outline>
  <choice id="burro" title="Burro"><pkg-ref id="io.github.franticcoding.Burro"/></choice>
  <pkg-ref id="io.github.franticcoding.Burro" version="1.0.0">Burro-app.pkg</pkg-ref>
</installer-gui-script>
XML
productbuild --distribution "$build/distribution.xml" --package-path "$build" "$root/dist/Burro.pkg"
