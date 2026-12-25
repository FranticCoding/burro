# Burro

A small tabbed web browser with built-in ad and tracker blocking. Downloads are on the
[releases page](https://github.com/FranticCoding/burro/releases/latest).

Each version uses the web engine that suits its system:

| System | Code | Engine |
| --- | --- | --- |
| Linux | `burro.py`, `core.py`, `adblock.py` | WebKitGTK 6 with libadwaita (Python) |
| Windows | `windows/` | WebView2 (C#, WPF) |
| macOS | `macos/` | WebKit (Swift, AppKit) |

## Building

- Linux: run `./burro.py [address ...]` directly, or `packaging/flatpak/build.sh` for `dist/Burro.flatpak`
- Windows: `dotnet publish windows/Burro.csproj -c Release -o dist` (also works from Linux)
- macOS: `macos/build.sh` for `dist/Burro.pkg`

`.github/workflows/build.yml` builds and tests all three on every push. Pushing a tag such as `v1.0.1` publishes a release;
update the version in `windows/Burro.csproj`, `macos/Info.plist`, `macos/build.sh` and the Flatpak metainfo first.

## Tests

- `tests/test_core.py`, `tests/test_adblock.py`, `windows/tests`: logic
- `tests/smoke.py`: end-to-end on Linux (opens windows, uses a temporary profile)
- `--selftest <site> <output folder>` in the Windows and Mac apps, against `tests/testsite.py`

## Notes

The search engine is DuckDuckGo: `SEARCH_URL` in `core.py`, `SearchUrl` in `windows/Core.cs`, `search` in `macos/Core.swift`.
Ad blocking uses [EasyList and EasyPrivacy](https://easylist.to), downloaded on first start and refreshed every 4 days.

Linux and Windows shortcuts: Ctrl+T/W new/close tab, Ctrl+Shift+T reopen, Ctrl+L address, Ctrl+D bookmark, Ctrl+H history,
Ctrl+F find, Ctrl+Shift+B allow/block ads on this site, Ctrl+Shift+P private window, Ctrl +/-/0 zoom, F11 full screen,
F12 inspector. The Mac app lists its shortcuts in the menu bar.
