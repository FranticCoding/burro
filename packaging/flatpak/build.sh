#!/bin/bash
# Build dist/Burro.flatpak. Needs flatpak and the org.gnome.Platform runtime (no SDK: Burro is plain Python).
set -euo pipefail
ID=io.github.franticcoding.Burro RUNTIME_VERSION=51
here=$(cd "$(dirname "$0")" && pwd); root=$(cd "$here/../.." && pwd)
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
flatpak build-init "$work/app" $ID org.gnome.Platform org.gnome.Platform $RUNTIME_VERSION
f=$work/app/files
install -Dm644 -t "$f/share/burro" "$root"/{burro,core,adblock}.py
install -d "$f/bin"
printf '#!/bin/sh\nexec python3 /app/share/burro/burro.py "$@"\n' > "$f/bin/burro"
chmod 755 "$f/bin/burro"
install -Dm644 -t "$f/share/applications" "$here/$ID.desktop"
install -Dm644 -t "$f/share/metainfo" "$here/$ID.metainfo.xml"
install -Dm644 "$root/assets/burro.svg" "$f/share/icons/hicolor/scalable/apps/$ID.svg"
flatpak build-finish "$work/app" --command=burro --share=network --share=ipc --socket=wayland \
  --socket=fallback-x11 --socket=pulseaudio --device=dri --filesystem=xdg-download
flatpak build-export "$work/repo" "$work/app" stable
mkdir -p "$root/dist"
flatpak build-bundle "$work/repo" "$root/dist/Burro.flatpak" $ID stable \
  --runtime-repo=https://dl.flathub.org/repo/flathub.flatpakrepo
