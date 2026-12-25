// Address parsing, saved data and built-in pages.
import Foundation

func matches(_ pattern: String, _ text: String) -> Bool {
    text.range(of: "^(?:" + pattern + ")$", options: .regularExpression) != nil
}

enum Address {
    static let search = "https://duckduckgo.com/?q="

    /// Turn address-bar text into an address to load, or nil if it is empty.
    static func toURI(_ raw: String) -> String? {
        let text = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        if text.isEmpty { return nil }
        if matches(#"(?i)(https?|file)://\S+|(burro|about):\S*"#, text) { return text }
        if text.hasPrefix("/") || text.hasPrefix("~/") {
            let path = (text as NSString).expandingTildeInPath
            if FileManager.default.fileExists(atPath: path) { return URL(fileURLWithPath: path).absoluteString }
        }
        if text.rangeOfCharacter(from: .whitespacesAndNewlines) == nil {
            let host = String(text.prefix { !"/?#".contains($0) })
            if matches(#"(localhost|\[[0-9a-fA-F:.]+\])(:\d+)?"#, host) { return "http://" + text }
            if matches(#"\d+\.\d+\.\d+\.\d+(:\d+)?"#, host) {
                let parts = host.split(separator: ":")[0].split(separator: ".")
                if parts.allSatisfy({ UInt8($0) != nil }) { return "http://" + text }
            } else if matches(#"([^\W_]([\w-]*[^\W_])?\.)+[^\W\d_][\w-]*\.?(:\d+)?"#, host) {
                return "https://" + text
            }
        }
        var allowed = CharacterSet.alphanumerics
        allowed.insert(charactersIn: "-._~")
        return search + (text.addingPercentEncoding(withAllowedCharacters: allowed) ?? "")
    }

    static func url(_ text: String) -> URL? {
        URL(string: text) ?? text.addingPercentEncoding(withAllowedCharacters: .urlFragmentAllowed).flatMap(URL.init(string:))
    }

    static func isWeb(_ uri: String) -> Bool { uri.hasPrefix("http://") || uri.hasPrefix("https://") }

    static func host(_ uri: String) -> String {
        if let host = URLComponents(string: uri)?.host, !host.isEmpty { return host.lowercased() }
        return uri
    }
}

struct Visit: Codable { var url: String; var title: String; var visits: Int; var last: Date }
struct Bookmark: Codable, Equatable { var url: String; var title: String }

/// History, bookmarks, settings and open tabs, kept in one JSON file.
final class Store {
    struct Saved: Codable {
        var history: [String: Visit] = [:]
        var bookmarks: [Bookmark] = []
        var adsAllowed: Set<String> = []
        var session: [Bookmark] = []
    }
    private let file: URL
    var data = Saved()

    init(folder: URL) {
        try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        file = folder.appendingPathComponent("burro.json")
        guard let bytes = try? Data(contentsOf: file) else { return }
        if let saved = try? JSONDecoder().decode(Saved.self, from: bytes) { data = saved }
        else { try? bytes.write(to: folder.appendingPathComponent("burro.json.damaged")) }
    }

    func save() {
        if data.history.count > 5000 {
            let keep = data.history.values.sorted { $0.last > $1.last }.prefix(5000)
            data.history = Dictionary(uniqueKeysWithValues: keep.map { ($0.url, $0) })
        }
        do { try JSONEncoder().encode(data).write(to: file, options: .atomic) }
        catch { NSLog("Burro could not save its data: \(error)") }
    }

    func visit(_ url: String) {
        guard Address.isWeb(url) else { return }
        let old = data.history[url]
        data.history[url] = Visit(url: url, title: old?.title ?? "", visits: (old?.visits ?? 0) + 1, last: Date())
    }

    func setTitle(_ url: String, _ title: String) { data.history[url]?.title = title }

    func isBookmarked(_ url: String) -> Bool { data.bookmarks.contains { $0.url == url } }

    func toggleBookmark(_ url: String, _ title: String) {
        if isBookmarked(url) { data.bookmarks.removeAll { $0.url == url } }
        else { data.bookmarks.append(Bookmark(url: url, title: title.isEmpty ? url : title)) }
    }

    /// Bookmarks, then history, matching every word typed.
    func suggest(_ text: String, limit: Int = 6) -> [Bookmark] {
        let words = text.split(whereSeparator: \.isWhitespace)
        if words.isEmpty { return [] }
        let hit = { (b: Bookmark) in
            words.allSatisfy { b.url.localizedCaseInsensitiveContains($0) || b.title.localizedCaseInsensitiveContains($0) }
        }
        let past = data.history.values.sorted { ($0.visits, $0.last) > ($1.visits, $1.last) }.map { Bookmark(url: $0.url, title: $0.title) }
        var seen = Set<String>()
        return Array((data.bookmarks + past).lazy.filter { hit($0) && seen.insert($0.url).inserted }.prefix(limit))
    }
}

enum Pages {
    static let home = "burro:start"
    private static let css = """
        :root { color-scheme: light dark; --bg: #f5f5f7; --fg: #222; --card: #fff; --dim: #666; }
        @media (prefers-color-scheme: dark) { :root { --bg: #1d1d20; --fg: #eee; --card: #2b2b30; --dim: #aaa; } }
        body { font: 16px/1.5 system-ui, sans-serif; max-width: 820px; margin: 9vh auto; padding: 0 24px; background: var(--bg); color: var(--fg); }
        h1 { font-size: 34px; margin: 0 0 6px; } p, small { color: var(--dim); }
        .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(170px, 1fr)); gap: 12px; margin-top: 28px; }
        a { color: inherit; text-decoration: none; overflow-wrap: anywhere; }
        .grid a { background: var(--card); border-radius: 12px; padding: 14px 16px; }
        a:hover, a:focus-visible { text-decoration: underline; }
        .grid b, .grid small { display: block; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
        li { margin: 10px 0; } ul { list-style: none; padding: 0; } li small { display: block; }
        """

    static func escape(_ s: String) -> String {
        var out = s
        for (a, b) in [("&", "&amp;"), ("<", "&lt;"), (">", "&gt;"), ("\"", "&quot;"), ("'", "&#39;")] {
            out = out.replacingOccurrences(of: a, with: b)
        }
        return out
    }

    private static func page(_ title: String, _ body: String) -> String {
        "<!DOCTYPE html><meta charset=utf-8><title>\(escape(title))</title><style>\(css)</style>\(body)"
    }

    static func render(_ name: String, _ store: Store, isPrivate: Bool) -> String {
        if isPrivate {
            return page("Private window", "<h1>Private window</h1><p>History, cookies and site data from this window are "
                + "forgotten when you close it. Downloads and bookmarks are kept.</p>")
        }
        if name == "history" {
            let format = DateFormatter()
            (format.dateStyle, format.timeStyle) = (.medium, .short)
            let rows = store.data.history.values.sorted { $0.last > $1.last }.prefix(500).map {
                "<li><a href=\"\(escape($0.url))\">\(escape($0.title.isEmpty ? $0.url : $0.title))</a>"
                    + "<small>\(format.string(from: $0.last)) · \(escape(Address.host($0.url)))</small></li>"
            }.joined()
            return page("History", "<h1>History</h1><ul>\(rows.isEmpty ? "<p>Nothing here yet.</p>" : rows)</ul>")
        }
        let tiles = store.data.bookmarks.map {
            "<a href=\"\(escape($0.url))\"><b>\(escape($0.title))</b><small>\(escape(Address.host($0.url)))</small></a>"
        }.joined()
        let hint = tiles.isEmpty ? "<p>Press ⌘D on any page to bookmark it, and it will show up here.</p>" : ""
        return page("New Tab", "<h1>Burro</h1><p>Type an address or search above.</p>\(hint)<div class=grid>\(tiles)</div>")
    }

    static func error(_ heading: String, _ detail: String, _ uri: String) -> String {
        let retry = Address.isWeb(uri) ? "<p><a href=\"\(escape(uri))\"><b>Try again</b></a></p>" : ""
        return page(heading, "<h1>\(escape(heading))</h1><p>\(escape(uri))</p><p>\(escape(detail))</p>\(retry)")
    }
}
