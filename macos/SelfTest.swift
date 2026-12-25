// "Burro --selftest <test site> <output folder>" drives the real app against ../tests/testsite.py. Used by the build.
import AppKit
import WebKit

final class SelfTest {
    private let site: String, output: URL
    private var log: [String] = [], failed = 0

    init(site: String, output: String) { (self.site, self.output) = (site, URL(fileURLWithPath: output)) }

    func run(_ browser: Browser) {
        try? FileManager.default.createDirectory(at: output, withIntermediateDirectories: true)
        Task { @MainActor in
            await steps(browser)
            log.append(failed == 0 ? "all passed" : "\(failed) failed")
            try? log.joined(separator: "\n").appending("\n").write(to: output.appendingPathComponent("result.txt"), atomically: true, encoding: .utf8)
            exit(Int32(failed))
        }
    }

    private func check(_ name: String, _ ok: Bool, _ info: Any = "") {
        log.append((ok ? "PASS " : "FAIL ") + name + (ok ? "" : " [\(info)]"))
        print(log.last!)
        if !ok { failed += 1 }
    }

    @MainActor private func until(_ seconds: Double = 10, _ condition: () -> Bool) async -> Bool {
        let end = Date().addingTimeInterval(seconds)
        while Date() < end {
            if condition() { return true }
            try? await Task.sleep(nanoseconds: 50_000_000)
        }
        return false
    }
    @MainActor private func pause(_ seconds: Double) async { try? await Task.sleep(nanoseconds: UInt64(seconds * 1e9)) }
    @MainActor private func loaded(_ w: BrowserWindow, _ title: String) async -> Bool { await until { w.title == title && !w.web.isLoading } }
    @MainActor private func js(_ w: BrowserWindow, _ code: String) async -> String {
        await withCheckedContinuation { done in
            w.web.evaluateJavaScript(code) { value, error in done.resume(returning: value.map { "\($0)" } ?? "error: \(String(describing: error))") }
        }
    }

    @MainActor private func steps(_ browser: Browser) async {
        var w = browser.open(Pages.home, in: nil, select: true)
        check("start page", await loaded(w, "New Tab"), w.title)
        w.load(site + "/")
        let opened = await loaded(w, "Page One")
        await pause(0.4)
        check("open page", opened && w.address.stringValue == site + "/", w.address.stringValue)
        check("history", browser.store.suggest("Page One").count == 1)
        _ = await js(w, "document.querySelector('a').click()")
        check("link", await loaded(w, "Page Two"), w.title)
        w.goBack(nil)
        check("back", await loaded(w, "Page One"), w.title)
        w.toggleBookmark(nil)
        check("bookmark", browser.store.isBookmarked(site + "/"))

        let first = w
        w.makeKeyAndOrderFront(nil)
        w = browser.open(site + "/two", in: first, select: true)
        check("new tab", await loaded(w, "Page Two") && first.tabbedWindows?.count == 2, first.tabbedWindows?.count ?? 0)
        w.performClose(nil)
        check("close tab", await until { browser.windows.count == 1 }, browser.windows.count)
        browser.reopenTab(nil)
        w = browser.windows.last!
        check("reopen tab", await loaded(w, "Page Two"), w.title)

        check("filters compiled", await until(20) { browser.blocker.filters.count == 2 }, browser.blocker.filters.count)
        let probe = "[!!window.adLoaded, getComputedStyle(p).display, getComputedStyle(q).display].join()"
        w.load(site + "/ads")
        _ = await loaded(w, "Ads"); await pause(0.4)
        var got = await js(w, probe)
        check("ads blocked and hidden", got == "false,none,block", got)
        w.toggleAds(nil); await pause(1.5)
        got = await js(w, probe)
        check("ads allowed per site", got == "true,block,block", got)
        w = browser.open(Pages.home, in: w, select: true)
        _ = await loaded(w, "New Tab")
        w.load(site + "/ads"); _ = await loaded(w, "Ads"); await pause(0.4)
        got = await js(w, probe)
        check("still allowed in a new tab", got == "true,block,block", got)
        w.toggleAds(nil); await pause(1.5)
        got = await js(w, probe)
        check("blocking back on", got == "false,none,block", got)

        w.load(site + "/file")
        check("download", await until { browser.finishedDownloads.count == 1 }, browser.finishedDownloads)
        let size = (try? Data(contentsOf: browser.finishedDownloads.first ?? output))?.count ?? 0
        check("download complete and inside Downloads", size == 50000 && browser.finishedDownloads[0].lastPathComponent == "test.bin", size)

        w.load(site + "/frame"); _ = await loaded(w, "Frame"); await pause(0.5)
        got = await js(w, "(()=>{try{return document.getElementById('f').contentDocument.body.innerText}catch(e){return ''}})()")
        check("sites cannot read built-in pages", !got.contains("History"), got)
        w.load("http://127.0.0.1:1/")
        check("error page", await loaded(w, "This page could not be loaded"), w.title)
        check("failed page not in history", browser.store.suggest("127.0.0.1:1/").isEmpty)

        let visits = browser.store.data.history.values.reduce(0) { $0 + $1.visits }
        _ = await js(first, "document.cookie='a=b; max-age=9999'")
        let secret = browser.open("burro:private", in: nil, select: true, isPrivate: true)
        check("private window", await loaded(secret, "Private window"), secret.title)
        secret.load(site + "/cookie"); _ = await loaded(secret, "Cookie")
        got = await js(secret, "'[' + document.cookie + ']'")
        check("private cookies are separate", got == "[]", got)
        check("private pages not in history", browser.store.data.history.values.reduce(0) { $0 + $1.visits } == visits)

        browser.save()
        let saved = browser.store.data.session
        check("session saved", !saved.isEmpty && !saved.contains { $0.url.hasSuffix("/cookie") }, saved)
        let before = browser.windows.count
        browser.restore()
        check("session restored lazily", browser.windows.count == before + saved.count && browser.windows.last!.pending != nil, browser.windows.count)
    }
}
