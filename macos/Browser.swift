import AppKit
import WebKit

/// The application: windows, saved data, downloads and built-in pages.
final class Browser: NSObject, NSApplicationDelegate, WKURLSchemeHandler, WKDownloadDelegate {
    let store: Store
    private(set) var blocker: Blocker!
    private let test: SelfTest?
    private(set) var windows: [BrowserWindow] = []
    var adsAllowedPrivate = Set<String>() // choices made in private windows are never saved
    private var closedTabs: [String] = []
    private var saveQueued = false
    private var downloads: [WKDownload: URL] = [:]
    private(set) var finishedDownloads: [URL] = []
    private var launched = false
    private var waitingLinks: [URL] = []
    let downloadFolder: URL

    init(folder: URL, lists: String, test: SelfTest?) {
        store = Store(folder: folder)
        self.test = test
        downloadFolder = test == nil ? FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask)[0]
            : folder.appendingPathComponent("downloads")
        super.init()
        if test != nil { try? FileManager.default.createDirectory(at: downloadFolder, withIntermediateDirectories: true) }
        blocker = Blocker(folder: folder.appendingPathComponent("adblock"), base: lists) { [unowned self] in
            windows.forEach { $0.applyFilters() }
        }
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.mainMenu = makeMenu()
        blocker.start()
        launched = true
        if let test {
            NSApp.activate(ignoringOtherApps: true)
            test.run(self)
            return
        }
        restore()
        waitingLinks.forEach { open($0.absoluteString, in: windows.first, select: true) }
        if windows.isEmpty { open(Pages.home, in: nil, select: true) }
        NSApp.activate(ignoringOtherApps: true)
    }

    func application(_ application: NSApplication, open urls: [URL]) {
        if !launched { waitingLinks += urls; return }
        for url in urls { open(url.absoluteString, in: windows.last { !$0.isPrivate }, select: true) }
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows: Bool) -> Bool {
        if !hasVisibleWindows && windows.isEmpty { open(Pages.home, in: nil, select: true) }
        return true
    }

    func applicationWillTerminate(_ notification: Notification) { save() }
    func applicationSupportsSecureRestorableState(_ app: NSApplication) -> Bool { true }

    // MARK: windows and tabs. Each tab is a window; macOS groups them into tabs.
    @discardableResult
    func open(_ uri: String?, in parent: BrowserWindow?, select: Bool, configuration: WKWebViewConfiguration? = nil,
              isPrivate: Bool = false, lazyTitle: String? = nil) -> BrowserWindow {
        let window = BrowserWindow(browser: self, parent: parent, isPrivate: parent?.isPrivate ?? isPrivate, configuration: configuration)
        windows.append(window)
        if let parent {
            (parent.tabbedWindows?.last ?? parent).addTabbedWindow(window, ordered: .above)
            if select { window.makeKeyAndOrderFront(nil) }
        } else {
            window.tabbingMode = .disallowed // a new window, not another tab
            window.center()
            window.makeKeyAndOrderFront(nil)
            window.tabbingMode = .preferred
        }
        if let lazyTitle { window.pending = uri; window.title = lazyTitle }
        else if let uri { window.load(uri) }
        return window
    }

    func restore() {
        for tab in store.data.session where Address.isWeb(tab.url) {
            open(tab.url, in: windows.last, select: false, lazyTitle: tab.title)
        }
        windows.first?.loadPending()
    }

    func closed(_ window: BrowserWindow) {
        if windows.count == 1 { save() }
        if Address.isWeb(window.uri) && !window.isPrivate { closedTabs.append(window.uri) }
        windows.removeAll { $0 === window }
        queueSave()
    }

    @objc func newWindow(_ sender: Any?) { open(Pages.home, in: nil, select: true) }
    @objc func newPrivateWindow(_ sender: Any?) { open("burro:private", in: nil, select: true, isPrivate: true) }
    @objc func newTab(_ sender: Any?) {
        open(Pages.home, in: NSApp.keyWindow as? BrowserWindow, select: true).focusAddress(nil)
    }
    @objc func reopenTab(_ sender: Any?) {
        if let uri = closedTabs.popLast() { open(uri, in: windows.last { !$0.isPrivate }, select: true) }
    }
    @objc func showHistory(_ sender: Any?) { open("burro:history", in: windows.last { !$0.isPrivate }, select: true) }
    @objc func showDownloads(_ sender: Any?) { NSWorkspace.shared.open(downloadFolder) }

    @objc func clearData(_ sender: Any?) {
        let alert = NSAlert()
        alert.messageText = "Clear browsing data?"
        alert.informativeText = "This deletes your history, cookies, cache and site data, and signs you out of websites. "
            + "Bookmarks and downloaded files are kept."
        alert.addButton(withTitle: "Clear Data")
        alert.addButton(withTitle: "Cancel")
        guard alert.runModal() == .alertFirstButtonReturn else { return }
        store.data.history = [:]
        save()
        WKWebsiteDataStore.default().removeData(ofTypes: WKWebsiteDataStore.allWebsiteDataTypes(), modifiedSince: .distantPast) {}
    }

    // MARK: saving
    func queueSave() {
        if saveQueued { return }
        saveQueued = true
        DispatchQueue.main.asyncAfter(deadline: .now() + 3) { self.save() }
    }

    func save() {
        saveQueued = false
        let normal = windows.filter { !$0.isPrivate }
        if !normal.isEmpty {
            store.data.session = normal.filter { Address.isWeb($0.uri) }.map { Bookmark(url: $0.uri, title: $0.title) }
        }
        store.save()
    }

    // MARK: ad blocking
    func blocksAds(_ host: String, isPrivate: Bool) -> Bool {
        !store.data.adsAllowed.contains(host) && !(isPrivate && adsAllowedPrivate.contains(host))
    }

    // MARK: built-in pages
    func webView(_ webView: WKWebView, start task: WKURLSchemeTask) {
        let url = task.request.url!
        let html = Pages.render(String(url.absoluteString.dropFirst(6)), store, isPrivate: !webView.configuration.websiteDataStore.isPersistent)
        let data = Data(html.utf8)
        task.didReceive(URLResponse(url: url, mimeType: "text/html", expectedContentLength: data.count, textEncodingName: "utf-8"))
        task.didReceive(data)
        task.didFinish()
    }
    func webView(_ webView: WKWebView, stop task: WKURLSchemeTask) {}

    // MARK: downloads
    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse, suggestedFilename: String,
                  completionHandler: @escaping (URL?) -> Void) {
        var name = (suggestedFilename as NSString).lastPathComponent
        while name.hasPrefix(".") { name.removeFirst() }
        if name.isEmpty || name == "/" { name = "download" }
        let base = (name as NSString).deletingPathExtension, ext = (name as NSString).pathExtension
        var target = downloadFolder.appendingPathComponent(name), n = 1
        while FileManager.default.fileExists(atPath: target.path) {
            target = downloadFolder.appendingPathComponent(ext.isEmpty ? "\(base) (\(n))" : "\(base) (\(n)).\(ext)")
            n += 1
        }
        downloads[download] = target
        completionHandler(target)
    }

    func downloadDidFinish(_ download: WKDownload) {
        guard let file = downloads.removeValue(forKey: download) else { return }
        finishedDownloads.append(file)
        // Makes the Downloads folder in the Dock bounce, as Safari does.
        DistributedNotificationCenter.default().post(name: .init("com.apple.DownloadFileFinished"), object: file.path)
    }

    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        let name = downloads.removeValue(forKey: download)?.lastPathComponent ?? "file"
        if (error as NSError).code == NSURLErrorCancelled { return }
        let alert = NSAlert()
        alert.messageText = "Could not download \(name)"
        alert.informativeText = error.localizedDescription
        alert.runModal()
    }

    // MARK: menu bar
    private func makeMenu() -> NSMenu {
        let bar = NSMenu()
        func menu(_ title: String, _ items: [(String, Selector?, String, NSEvent.ModifierFlags)?]) -> NSMenu {
            let menu = NSMenu(title: title)
            for item in items {
                guard let (name, action, key, flags) = item else { menu.addItem(.separator()); continue }
                let entry = menu.addItem(withTitle: name, action: action, keyEquivalent: key)
                entry.keyEquivalentModifierMask = flags
                if let action, responds(to: action) { entry.target = self }
            }
            let holder = NSMenuItem()
            holder.submenu = menu
            bar.addItem(holder)
            return menu
        }
        typealias W = BrowserWindow
        _ = menu("Burro", [
            ("About Burro", #selector(NSApplication.orderFrontStandardAboutPanel(_:)), "", []), nil,
            ("Clear Browsing Data…", #selector(clearData(_:)), "", []), nil,
            ("Hide Burro", #selector(NSApplication.hide(_:)), "h", .command),
            ("Quit Burro", #selector(NSApplication.terminate(_:)), "q", .command)])
        _ = menu("File", [
            ("New Tab", #selector(newTab(_:)), "t", .command), ("New Window", #selector(newWindow(_:)), "n", .command),
            ("New Private Window", #selector(newPrivateWindow(_:)), "n", [.command, .shift]),
            ("Reopen Closed Tab", #selector(reopenTab(_:)), "t", [.command, .shift]),
            ("Open Address…", #selector(W.focusAddress(_:)), "l", .command), nil,
            ("Close Tab", #selector(NSWindow.performClose(_:)), "w", .command), nil,
            ("Downloads", #selector(showDownloads(_:)), "j", [.command, .shift]),
            ("Print…", #selector(W.printPage(_:)), "p", .command)])
        _ = menu("Edit", [
            ("Undo", Selector(("undo:")), "z", .command), ("Redo", Selector(("redo:")), "z", [.command, .shift]), nil,
            ("Cut", #selector(NSText.cut(_:)), "x", .command), ("Copy", #selector(NSText.copy(_:)), "c", .command),
            ("Paste", #selector(NSText.paste(_:)), "v", .command), ("Select All", #selector(NSText.selectAll(_:)), "a", .command), nil,
            ("Find in Page…", #selector(W.showFind(_:)), "f", .command), ("Find Next", #selector(W.findNext(_:)), "g", .command),
            ("Find Previous", #selector(W.findPrevious(_:)), "g", [.command, .shift])])
        _ = menu("View", [
            ("Reload", #selector(W.reloadPage(_:)), "r", .command), ("Allow or Block Ads on This Site", #selector(W.toggleAds(_:)), "b", [.command, .shift]), nil,
            ("Zoom In", #selector(W.zoomIn(_:)), "+", .command), ("Zoom Out", #selector(W.zoomOut(_:)), "-", .command),
            ("Actual Size", #selector(W.zoomReset(_:)), "0", .command), nil,
            ("Enter Full Screen", #selector(NSWindow.toggleFullScreen(_:)), "f", [.command, .control])])
        _ = menu("History", [
            ("Back", #selector(W.goBack(_:)), "[", .command), ("Forward", #selector(W.goForward(_:)), "]", .command), nil,
            ("Show History", #selector(showHistory(_:)), "y", .command), ("Bookmark This Page", #selector(W.toggleBookmark(_:)), "d", .command)])
        NSApp.windowsMenu = menu("Window", [("Minimize", #selector(NSWindow.performMiniaturize(_:)), "m", .command)])
        return bar
    }
}
