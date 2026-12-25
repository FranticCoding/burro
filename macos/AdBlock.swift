// Converts Adblock Plus filter lists to WebKit content rules. A port of ../adblock.py; the build checks that both
// produce identical rules from the real lists.
import Foundation
import WebKit

enum FilterLists {
    static let names = ["easylist", "easyprivacy"]
    static let maxRules = 150_000
    typealias JSON = [String: Any]
    typealias Domains = (include: [String], exclude: [String])

    private static let types = ["script": "script", "image": "image", "stylesheet": "style-sheet", "font": "font", "media": "media",
                                "xmlhttprequest": "fetch", "websocket": "websocket", "ping": "ping", "other": "other"]
    private static let allTypes = types.values.sorted()
    private static let ignore: JSON = ["type": "ignore-previous-rules"]
    private static let options = try! NSRegularExpression(pattern: #"\$(~?[a-z][\w-]*(?:=[^,]*)?(?:,~?[a-z][\w-]*(?:=[^,]*)?)*)$"#)
    private static let unsupported = try! NSRegularExpression(pattern: #"#@?[?$%]@?\$?#"#)
    private static let cosmetic = try! NSRegularExpression(pattern: "#(@?)#")
    private static let hostBytes = Set("abcdefghijklmnopqrstuvwxyz0123456789.-".utf8)

    private static func first(_ regex: NSRegularExpression, _ s: String) -> NSTextCheckingResult? {
        regex.firstMatch(in: s, range: NSRange(s.startIndex..., in: s))
    }

    private static func isHost(_ s: String) -> Bool { !s.isEmpty && s.utf8.allSatisfy(hostBytes.contains) }

    private static func domains(_ items: String, _ separator: Character) -> Domains? {
        var out: Domains = ([], [])
        var dropped = false
        for item in items.lowercased().split(separator: separator) {
            let isExclude = item.hasPrefix("~")
            var host = String(item.drop { $0 == "~" })
            if !host.utf8.allSatisfy({ $0 < 128 }) {
                var parts = URLComponents()
                parts.host = host
                host = parts.encodedHost ?? "*"
            }
            if !isHost(host) { dropped = dropped || !isExclude; continue }
            if isExclude { out.exclude.append("*" + host) } else { out.include.append("*" + host) }
        }
        return dropped && out.include.isEmpty ? nil : out
    }

    private static func scope(_ trigger: inout JSON, _ d: Domains) {
        if !d.include.isEmpty { trigger["if-domain"] = d.include }
        else if !d.exclude.isEmpty { trigger["unless-domain"] = d.exclude }
    }

    private static func isAlnum(_ c: UInt8) -> Bool { (48...57).contains(c) || (65...90).contains(c) || (97...122).contains(c) }

    private static func regex(_ source: String) -> String? {
        var p = Array(source.utf8)[...]
        var start = "", end = ""
        let star = UInt8(ascii: "*"), bar = UInt8(ascii: "|"), caret = UInt8(ascii: "^")
        if p.starts(with: [bar, bar]) { start = #"^[^:]+://+([^:/]+\.)?"#; p = p.dropFirst(2) }
        else if p.first == bar { start = "^"; p = p.dropFirst() }
        if p.last == bar { end = "$"; p = p.dropLast() }
        if end.isEmpty { while p.last == star { p = p.dropLast() } }
        if start.isEmpty { while p.first == star { p = p.dropFirst() } }
        if !p.allSatisfy({ $0 < 128 }) || !p.contains(where: isAlnum) { return nil }
        if p.last == caret && end.isEmpty {
            p = p.dropLast()
            let bare = start.hasSuffix("?") && p.allSatisfy { isAlnum($0) || $0 == 95 || $0 == 46 || $0 == 45 }
            end = bare ? "[:/]" : #"([^a-zA-Z0-9_.%-].*)?$"#
        }
        let literal = Set("_-/:%&=,;~!@#<>'\" ".utf8)
        var body = ""
        for c in p {
            if c == star { body += ".*" }
            else if c == caret { body += "[^a-zA-Z0-9_.%-]" }
            else {
                if !isAlnum(c) && !literal.contains(c) { body += "\\" }
                body.unicodeScalars.append(Unicode.Scalar(c))
            }
        }
        return start + body + end
    }

    private static func network(_ source: String) -> (String, JSON)? {
        let allow = source.hasPrefix("@@")
        let line = allow ? String(source.dropFirst(2)) : source
        var pattern = line, opts = ""
        if line.contains("$"), let m = first(options, line) {
            pattern = String(line[..<Range(m.range, in: line)!.lowerBound])
            opts = String(line[Range(m.range(at: 1), in: line)!])
        }
        if pattern.count > 1 && pattern.hasPrefix("/") && pattern.hasSuffix("/") { return nil }
        guard let regex = regex(pattern) else { return nil }
        var trigger: JSON = ["url-filter": regex]
        var kinds = Set<String>(), excluded = Set<String>(), pageLevel = Set<String>()
        var important = false, child = false, skipped = false
        for part in opts.split(separator: ",") {
            let opt = String(part)
            if let type = types[String(opt.drop { $0 == "~" })] {
                if opt.hasPrefix("~") { excluded.insert(type) } else { kinds.insert(type) }
                continue
            }
            switch opt {
            case "third-party", "3p": trigger["load-type"] = ["third-party"]
            case "~third-party", "1p", "first-party": trigger["load-type"] = ["first-party"]
            case "match-case": trigger["url-filter-is-case-sensitive"] = true
            case "important": important = true
            case "subdocument": child = true
            case "document" where allow, "elemhide" where allow, "generichide" where allow: pageLevel.insert(opt)
            case "popup", "object", "document": skipped = true
            case "~subdocument", "~object", "~document", "~popup": break
            default:
                guard opt.hasPrefix("domain="), let d = domains(String(opt.dropFirst(7)), "|") else { return nil }
                scope(&trigger, d)
            }
        }
        if !pageLevel.isEmpty {
            var host = pattern.lowercased()
            guard host.hasPrefix("||") else { return nil }
            host.removeFirst(2)
            if host.hasSuffix("^") { host.removeLast() }
            guard isHost(host) else { return nil }
            let phase = pageLevel.contains("document") ? "allow-page" : pageLevel.contains("elemhide") ? "allow-hiding" : "allow-generic"
            return (phase, ["trigger": ["url-filter": ".*", "if-domain": ["*" + host]], "action": ignore])
        }
        if !kinds.isEmpty { trigger["resource-type"] = kinds.sorted() }
        else if child { trigger["resource-type"] = ["document"]; trigger["load-context"] = ["child-frame"] }
        else if skipped { return nil }
        else { trigger["resource-type"] = allTypes.filter { !excluded.contains($0) } }
        return (allow ? "allow" : important ? "important" : "block", ["trigger": trigger, "action": allow ? ignore : ["type": "block"]])
    }

    static func convert(_ texts: [(name: String, text: String)]) -> [String: [JSON]] {
        let phases = ["hide-generic", "allow-generic", "hide", "allow-hiding", "block", "allow", "important", "allow-page"]
        var out: [String: [String: [JSON]]] = [:]
        var shared: [String: [JSON]] = [:]
        var unhide: [String: [String]] = [:]
        var generic: [(String, String, [String])] = []
        var specific: [(String, String, Domains)] = []
        for (name, text) in texts {
            out[name] = [:]
            for raw in text.split(whereSeparator: \.isNewline) {
                let line = raw.trimmingCharacters(in: .whitespaces)
                if line.isEmpty || line.hasPrefix("!") || line.hasPrefix("[") { continue }
                if line.contains("#") {
                    if first(unsupported, line) != nil { continue }
                    if let m = first(cosmetic, line) {
                        let range = Range(m.range, in: line)!
                        let selector = String(line[range.upperBound...])
                        guard let d = domains(String(line[..<range.lowerBound]), ","), !selector.contains(":-abp-"),
                              !selector.contains("+js(") else { continue }
                        if m.range(at: 1).length > 0 { unhide[selector, default: []] += d.include }
                        else if d.include.isEmpty { generic.append((name, selector, d.exclude)) }
                        else { specific.append((name, selector, d)) }
                        continue
                    }
                }
                guard let (phase, rule) = network(line) else { continue }
                if phase.hasPrefix("allow") { shared[phase, default: []].append(rule) }
                else { out[name]![phase, default: []].append(rule) }
            }
        }
        func hide(_ selector: String, _ d: Domains) -> JSON {
            var trigger: JSON = ["url-filter": ".*"]
            scope(&trigger, d)
            return ["trigger": trigger, "action": ["type": "css-display-none", "selector": selector]]
        }
        for (name, selector, exclude) in generic {
            out[name]!["hide-generic", default: []].append(hide(selector, ([], exclude + (unhide[selector] ?? []))))
        }
        for (name, selector, d) in specific {
            let off = unhide[selector] ?? []
            let include = d.include.filter { !off.contains($0) }
            if !include.isEmpty { out[name]!["hide", default: []].append(hide(selector, (include, d.exclude))) }
        }
        return out.mapValues { rules in
            Array(phases.flatMap { rules[$0] ?? shared[$0] ?? [] }.prefix(maxRules))
        }
    }
}

/// A content controller that remembers which filters it has.
final class FilterController: WKUserContentController {
    private var active: [WKContentRuleList] = []

    func use(_ wanted: [WKContentRuleList]) {
        if wanted.count == active.count && zip(wanted, active).allSatisfy({ $0 === $1 }) { return }
        removeAllContentRuleLists()
        wanted.forEach(add)
        active = wanted
    }
}

/// Downloads and compiles the filter lists in the background, and refreshes them every 4 days.
final class Blocker {
    private static let version = 1
    private let store: WKContentRuleListStore
    private let stamp: URL
    private let base: String
    private let onReady: () -> Void
    private var compiled: [String: WKContentRuleList] = [:]
    private(set) var busy = false
    var filters: [WKContentRuleList] { FilterLists.names.compactMap { compiled[$0] } }

    init(folder: URL, base: String, onReady: @escaping () -> Void) {
        let lists = folder.appendingPathComponent("compiled")
        try? FileManager.default.createDirectory(at: lists, withIntermediateDirectories: true)
        store = WKContentRuleListStore(url: lists)
        stamp = folder.appendingPathComponent("updated-\(Self.version)")
        (self.base, self.onReady) = (base, onReady)
    }

    func start() {
        for name in FilterLists.names {
            store.lookUpContentRuleList(forIdentifier: name) { list, _ in
                if let list, self.compiled[name] == nil { self.compiled[name] = list; self.onReady() }
            }
        }
        refresh()
        Timer.scheduledTimer(withTimeInterval: 3600, repeats: true) { _ in self.refresh() }
    }

    private func refresh() {
        let date = (try? FileManager.default.attributesOfItem(atPath: stamp.path))?[.modificationDate] as? Date
        if busy || date.map({ (0..<4 * 86400).contains(Date().timeIntervalSince($0)) }) == true { return }
        busy = true
        DispatchQueue.global(qos: .utility).async {
            do {
                let texts = try FilterLists.names.map { name -> (name: String, text: String) in
                    let text = String(decoding: try Data(contentsOf: URL(string: self.base + name + ".txt")!), as: UTF8.self)
                    if !text.hasPrefix("[Adblock") { throw URLError(.cannotParseResponse) }
                    return (name, text)
                }
                let json = try FilterLists.convert(texts).mapValues {
                    String(decoding: try JSONSerialization.data(withJSONObject: $0), as: UTF8.self)
                }
                DispatchQueue.main.async { self.compile(FilterLists.names, json) }
            } catch { // offline or bad data: keep the lists we have and retry within the hour
                NSLog("Ad blocker: could not update filter lists: \(error)")
                DispatchQueue.main.async { self.busy = false }
            }
        }
    }

    private func compile(_ names: [String], _ json: [String: String]) {
        guard let name = names.first else {
            try? Data().write(to: stamp)
            busy = false
            return
        }
        store.compileContentRuleList(forIdentifier: name, encodedContentRuleList: json[name]) { list, error in
            guard let list else {
                NSLog("Ad blocker: could not compile \(name): \(String(describing: error))")
                self.busy = false
                return
            }
            self.compiled[name] = list
            self.onReady()
            self.compile(Array(names.dropFirst()), json)
        }
    }
}
