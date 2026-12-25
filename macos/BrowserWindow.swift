import AppKit
import WebKit

/// One tab: a window holding a toolbar and a web page.
final class BrowserWindow: NSWindow, NSWindowDelegate, NSTextFieldDelegate, WKNavigationDelegate, WKUIDelegate {
    unowned let browser: Browser
    let isPrivate: Bool
    let web: WKWebView
    var pending: String? // address of a restored tab that has not been loaded yet
    let address = NSTextField()
    private let back = NSButton(), forward = NSButton(), reload = NSButton(), shield = NSButton(), star = NSButton()
    private let progress = NSProgressIndicator()
    private let find = NSSearchField()
    private let suggestions = NSStackView()
    private let suggestionBox = NSVisualEffectView()
    private var suggested: [Bookmark] = []
    private var picked = -1
    private var showingError = false
    private var observers: [NSKeyValueObservation] = []

    init(browser: Browser, parent: BrowserWindow?, isPrivate: Bool, configuration: WKWebViewConfiguration?) {
        (self.browser, self.isPrivate) = (browser, isPrivate)
        let config = configuration ?? WKWebViewConfiguration()
        if configuration == nil { // pages opened by another page must keep the configuration WebKit gives them
            config.websiteDataStore = isPrivate ? parent?.web.configuration.websiteDataStore ?? .nonPersistent() : .default()
            config.userContentController = FilterController()
            config.setURLSchemeHandler(browser, forURLScheme: "burro")
            config.applicationNameForUserAgent = "Version/18.0 Safari/605.1.15"
            config.preferences.isElementFullscreenEnabled = true
        }
        web = WKWebView(frame: .zero, configuration: config)
        super.init(contentRect: NSRect(x: 0, y: 0, width: 1200, height: 800),
                   styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        isReleasedWhenClosed = false
        isRestorable = false
        title = "New Tab"
        minSize = NSSize(width: 420, height: 300)
        tabbingMode = .preferred
        tabbingIdentifier = parent?.tabbingIdentifier ?? (isPrivate ? "private-\(UUID().uuidString)" : "burro")
        delegate = self
        web.navigationDelegate = self
        web.uiDelegate = self
        web.allowsBackForwardNavigationGestures = true
        web.allowsMagnification = true
        if #available(macOS 13.3, *) { web.isInspectable = true }
        buildLayout()
        observers = [
            web.observe(\.title) { [unowned self] _, _ in titleChanged() },
            web.observe(\.url) { [unowned self] _, _ in refresh() },
            web.observe(\.isLoading) { [unowned self] _, _ in refresh() },
            web.observe(\.canGoBack) { [unowned self] _, _ in refresh() },
            web.observe(\.canGoForward) { [unowned self] _, _ in refresh() },
            web.observe(\.estimatedProgress) { [unowned self] _, _ in progress.doubleValue = web.estimatedProgress },
        ]
        applyFilters()
        refresh()
    }

    private func buildLayout() {
        func setUp(_ button: NSButton, _ symbol: String, _ tip: String, _ action: Selector) {
            button.image = NSImage(systemSymbolName: symbol, accessibilityDescription: tip)
            (button.toolTip, button.bezelStyle, button.isBordered) = (tip, .texturedRounded, false)
            (button.target, button.action) = (self, action)
            button.widthAnchor.constraint(equalToConstant: 28).isActive = true
        }
        setUp(back, "chevron.left", "Back", #selector(goBack(_:)))
        setUp(forward, "chevron.right", "Forward", #selector(goForward(_:)))
        setUp(reload, "arrow.clockwise", "Reload", #selector(reloadPage(_:)))
        setUp(shield, "shield.lefthalf.filled", "Ad blocking", #selector(toggleAds(_:)))
        setUp(star, "star", "Bookmark this page", #selector(toggleBookmark(_:)))
        let add = NSButton()
        setUp(add, "plus", "New tab", #selector(Browser.newTab(_:)))
        add.target = browser

        address.placeholderString = "Search or enter address"
        address.bezelStyle = .roundedBezel
        address.usesSingleLineMode = true
        address.cell?.isScrollable = true
        address.delegate = self
        address.setContentHuggingPriority(.defaultLow, for: .horizontal)
        address.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        var items: [NSView] = [back, forward, reload, address, shield, star, add]
        if isPrivate {
            let label = NSTextField(labelWithString: "Private")
            label.font = .boldSystemFont(ofSize: NSFont.systemFontSize)
            label.textColor = .systemPurple
            items.insert(label, at: 3)
        }
        let bar = NSStackView(views: items)
        bar.edgeInsets = NSEdgeInsets(top: 6, left: 10, bottom: 6, right: 10)
        bar.spacing = 6

        find.placeholderString = "Find in page"
        find.isHidden = true
        find.delegate = self
        find.target = self
        find.action = #selector(findNext(_:))
        find.sendsWholeSearchString = true

        progress.style = .bar
        progress.isIndeterminate = false
        (progress.minValue, progress.maxValue) = (0, 1)
        progress.controlSize = .small

        let column = NSStackView(views: [bar, find, web])
        column.orientation = .vertical
        column.spacing = 0
        column.detachesHiddenViews = true
        let root = NSView()
        contentView = root
        suggestions.orientation = .vertical
        suggestions.alignment = .leading
        suggestions.spacing = 2
        suggestions.edgeInsets = NSEdgeInsets(top: 6, left: 6, bottom: 6, right: 6)
        suggestionBox.material = .menu
        suggestionBox.isHidden = true
        suggestionBox.wantsLayer = true
        suggestionBox.layer?.cornerRadius = 8
        suggestionBox.addSubview(suggestions)
        for view in [column, progress, suggestionBox, suggestions] { view.translatesAutoresizingMaskIntoConstraints = false }
        for view in [column, progress, suggestionBox] { root.addSubview(view) }
        NSLayoutConstraint.activate([
            column.topAnchor.constraint(equalTo: root.topAnchor), column.bottomAnchor.constraint(equalTo: root.bottomAnchor),
            column.leadingAnchor.constraint(equalTo: root.leadingAnchor), column.trailingAnchor.constraint(equalTo: root.trailingAnchor),
            bar.widthAnchor.constraint(equalTo: column.widthAnchor), web.widthAnchor.constraint(equalTo: column.widthAnchor),
            progress.topAnchor.constraint(equalTo: bar.bottomAnchor, constant: -4), progress.heightAnchor.constraint(equalToConstant: 4),
            progress.leadingAnchor.constraint(equalTo: root.leadingAnchor), progress.trailingAnchor.constraint(equalTo: root.trailingAnchor),
            suggestionBox.topAnchor.constraint(equalTo: address.bottomAnchor, constant: 4),
            suggestionBox.leadingAnchor.constraint(equalTo: address.leadingAnchor), suggestionBox.trailingAnchor.constraint(equalTo: address.trailingAnchor),
            suggestions.topAnchor.constraint(equalTo: suggestionBox.topAnchor), suggestions.bottomAnchor.constraint(equalTo: suggestionBox.bottomAnchor),
            suggestions.leadingAnchor.constraint(equalTo: suggestionBox.leadingAnchor), suggestions.trailingAnchor.constraint(equalTo: suggestionBox.trailingAnchor),
        ])
    }

    // MARK: state
    var uri: String { pending ?? web.url?.absoluteString ?? "" }

    func load(_ uri: String) {
        suggestionBox.isHidden = true
        guard let url = Address.url(uri) else { return }
        applyFilters(for: uri)
        if url.isFileURL { web.loadFileURL(url, allowingReadAccessTo: url) } else { web.load(URLRequest(url: url)) }
        makeFirstResponder(web)
    }

    func loadPending() {
        if let uri = pending { pending = nil; load(uri) }
    }

    func applyFilters(for target: String? = nil) {
        let on = browser.blocksAds(Address.host(target ?? uri), isPrivate: isPrivate)
        (web.configuration.userContentController as? FilterController)?.use(on ? browser.blocker?.filters ?? [] : [])
    }

    private func titleChanged() {
        if let text = web.title, !text.isEmpty {
            title = text
            if !isPrivate && !showingError { browser.store.setTitle(uri, text) }
        } else if pending == nil { title = Address.isWeb(uri) ? Address.host(uri) : "New Tab" }
    }

    private func refresh() {
        let isWeb = Address.isWeb(uri)
        (back.isEnabled, forward.isEnabled) = (web.canGoBack, web.canGoForward)
        (star.isEnabled, shield.isEnabled) = (isWeb, isWeb)
        reload.image = NSImage(systemSymbolName: web.isLoading ? "xmark" : "arrow.clockwise", accessibilityDescription: web.isLoading ? "Stop" : "Reload")
        star.image = NSImage(systemSymbolName: browser.store.isBookmarked(uri) ? "star.fill" : "star", accessibilityDescription: "Bookmark this page")
        let blocking = browser.blocksAds(Address.host(uri), isPrivate: isPrivate)
        shield.image = NSImage(systemSymbolName: blocking ? "shield.lefthalf.filled" : "shield.slash", accessibilityDescription: "Ad blocking")
        shield.toolTip = blocking ? "Ads and trackers are blocked. Click to allow them on this site" : "Ads are allowed on this site. Click to block them"
        progress.isHidden = !web.isLoading
        if address.currentEditor() == nil { address.stringValue = isWeb || uri.hasPrefix("file:") ? uri : "" }
    }

    func windowDidBecomeKey(_ notification: Notification) {
        loadPending()
        applyFilters()
        refresh()
    }
    func windowWillClose(_ notification: Notification) {
        browser.closed(self)
        web.stopLoading()
    }
    override func newWindowForTab(_ sender: Any?) { browser.newTab(sender) }

    // MARK: actions
    @objc func goBack(_ sender: Any?) { web.goBack() }
    @objc func goForward(_ sender: Any?) { web.goForward() }
    @objc func reloadPage(_ sender: Any?) { if web.isLoading { web.stopLoading() } else { web.reload() } }
    @objc func focusAddress(_ sender: Any?) { makeFirstResponder(address); address.selectText(nil) }
    @objc func zoomIn(_ sender: Any?) { web.pageZoom = min(web.pageZoom + 0.1, 5) }
    @objc func zoomOut(_ sender: Any?) { web.pageZoom = max(web.pageZoom - 0.1, 0.3) }
    @objc func zoomReset(_ sender: Any?) { web.pageZoom = 1 }
    @objc func printPage(_ sender: Any?) {
        let job = web.printOperation(with: .shared)
        job.view?.frame = web.bounds // WebKit prints blank pages without a size
        job.runModal(for: self, delegate: nil, didRun: nil, contextInfo: nil)
    }
    @objc func toggleBookmark(_ sender: Any?) {
        guard Address.isWeb(uri) else { return }
        browser.store.toggleBookmark(uri, title)
        browser.queueSave()
        refresh()
    }
    @objc func toggleAds(_ sender: Any?) {
        guard Address.isWeb(uri) else { return }
        let host = Address.host(uri), allow = browser.blocksAds(host, isPrivate: isPrivate)
        if isPrivate { if allow { browser.adsAllowedPrivate.insert(host) } else { browser.adsAllowedPrivate.remove(host) } }
        if !isPrivate && allow { browser.store.data.adsAllowed.insert(host) }
        if !allow { browser.store.data.adsAllowed.remove(host) }
        browser.queueSave()
        applyFilters()
        refresh()
        web.reload()
    }

    // MARK: find
    @objc func showFind(_ sender: Any?) { find.isHidden = false; makeFirstResponder(find) }
    @objc func findNext(_ sender: Any?) { search(backwards: false) }
    @objc func findPrevious(_ sender: Any?) { search(backwards: true) }
    private func search(backwards: Bool) {
        if find.stringValue.isEmpty { return }
        let options = WKFindConfiguration()
        options.backwards = backwards
        web.find(find.stringValue, configuration: options) { if !$0.matchFound { NSSound.beep() } }
    }

    // MARK: address bar
    func controlTextDidChange(_ note: Notification) {
        guard note.object as? NSTextField === address else { return }
        suggested = browser.store.suggest(address.stringValue)
        picked = -1
        suggestions.arrangedSubviews.forEach { $0.removeFromSuperview() }
        for (i, item) in suggested.enumerated() {
            let button = NSButton(title: item.title.isEmpty ? item.url : "\(item.title)  —  \(item.url)", target: self, action: #selector(pick(_:)))
            (button.isBordered, button.alignment, button.tag) = (false, .left, i)
            button.lineBreakMode = .byTruncatingTail
            button.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
            suggestions.addArrangedSubview(button)
        }
        suggestionBox.isHidden = suggested.isEmpty
    }

    func controlTextDidEndEditing(_ note: Notification) {
        // Delay so that a click on a suggestion lands before the list disappears.
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.2) { [weak self] in
            guard let self, address.currentEditor() == nil else { return }
            suggestionBox.isHidden = true
            refresh()
        }
    }

    @objc private func pick(_ sender: NSButton) { if suggested.indices.contains(sender.tag) { load(suggested[sender.tag].url) } }

    func control(_ control: NSControl, textView: NSTextView, doCommandBy command: Selector) -> Bool {
        if control === find {
            guard command == #selector(cancelOperation(_:)) else { return false }
            find.isHidden = true
            makeFirstResponder(web)
            return true
        }
        switch command {
        case #selector(insertNewline(_:)):
            let choice = !suggestionBox.isHidden && suggested.indices.contains(picked) ? suggested[picked].url : Address.toURI(address.stringValue)
            if let choice { load(choice) }
        case #selector(moveDown(_:)), #selector(moveUp(_:)):
            if suggestionBox.isHidden { return false }
            picked = max(-1, min(suggested.count - 1, picked + (command == #selector(moveDown(_:)) ? 1 : -1)))
            for (i, view) in suggestions.arrangedSubviews.enumerated() { (view as? NSButton)?.contentTintColor = i == picked ? .controlAccentColor : nil }
        case #selector(cancelOperation(_:)):
            if !suggestionBox.isHidden { suggestionBox.isHidden = true } else { makeFirstResponder(web); refresh() }
        default: return false
        }
        return true
    }

    // MARK: navigation
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        let target = action.request.url?.absoluteString ?? "", scheme = action.request.url?.scheme?.lowercased() ?? ""
        let mainFrame = action.targetFrame?.isMainFrame ?? false
        if scheme == "burro" && !mainFrame { return decisionHandler(.cancel) } // sites cannot embed Burro's own pages
        if action.shouldPerformDownload { return decisionHandler(.download) }
        if action.navigationType == .linkActivated {
            if ["mailto", "tel", "facetime"].contains(scheme) {
                NSWorkspace.shared.open(action.request.url!)
                return decisionHandler(.cancel)
            }
            if action.modifierFlags.contains(.command) && Address.isWeb(target) {
                browser.open(target, in: self, select: action.modifierFlags.contains(.shift))
                return decisionHandler(.cancel)
            }
        }
        if mainFrame && Address.isWeb(target) { applyFilters(for: target) }
        decisionHandler(.allow)
    }

    func webView(_ webView: WKWebView, decidePolicyFor response: WKNavigationResponse, decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        let disposition = (response.response as? HTTPURLResponse)?.value(forHTTPHeaderField: "Content-Disposition")?.lowercased() ?? ""
        decisionHandler(!response.canShowMIMEType || disposition.hasPrefix("attachment") ? .download : .allow)
    }
    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) { download.delegate = browser }
    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) { download.delegate = browser }

    func webView(_ webView: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
        if navigation !== errorNavigation { showingError = false }
    }
    func webView(_ webView: WKWebView, didCommit navigation: WKNavigation!) {
        if !isPrivate && !showingError { browser.store.visit(uri) }
        browser.queueSave()
        refresh()
    }
    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        let error = error as NSError
        if error.code == NSURLErrorCancelled || error.domain == "WebKitErrorDomain" && error.code == 102 { return } // stopped, or a download
        let failed = (error.userInfo[NSURLErrorFailingURLErrorKey] as? URL) ?? web.url
        let certificate = (-1206 ... -1201).contains(error.code)
        showError(certificate ? "This connection is not secure" : "This page could not be loaded",
                  certificate ? "The site's security certificate is not valid, so someone could be impersonating it. Burro did not open the page."
                      : error.localizedDescription, failed)
    }
    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        showError("This page stopped working", "The page's process crashed or ran out of memory.", web.url)
    }

    private var errorNavigation: WKNavigation?
    private func showError(_ heading: String, _ detail: String, _ url: URL?) {
        guard let url else { return }
        showingError = true
        errorNavigation = web.loadSimulatedRequest(URLRequest(url: url), responseHTML: Pages.error(heading, detail, url.absoluteString))
    }

    func webView(_ webView: WKWebView, didReceive challenge: URLAuthenticationChallenge,
                 completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
        let method = challenge.protectionSpace.authenticationMethod
        guard method == NSURLAuthenticationMethodHTTPBasic || method == NSURLAuthenticationMethodHTTPDigest, challenge.previousFailureCount < 3 else {
            return completionHandler(.performDefaultHandling, nil)
        }
        let user = NSTextField(frame: NSRect(x: 0, y: 30, width: 240, height: 24)), password = NSSecureTextField(frame: NSRect(x: 0, y: 0, width: 240, height: 24))
        (user.placeholderString, password.placeholderString) = ("User name", "Password")
        let fields = NSView(frame: NSRect(x: 0, y: 0, width: 240, height: 54))
        fields.addSubview(user)
        fields.addSubview(password)
        ask("Sign in to \(challenge.protectionSpace.host)", "", ["Sign In", "Cancel"], fields) {
            if $0 { completionHandler(.useCredential, URLCredential(user: user.stringValue, password: password.stringValue, persistence: .forSession)) }
            else { completionHandler(.cancelAuthenticationChallenge, nil) }
        }
    }

    // MARK: things pages ask for
    private func ask(_ heading: String, _ text: String, _ buttons: [String], _ accessory: NSView? = nil, _ done: @escaping (Bool) -> Void) {
        let alert = NSAlert()
        (alert.messageText, alert.informativeText, alert.accessoryView) = (heading, text, accessory)
        buttons.forEach { alert.addButton(withTitle: $0) }
        alert.beginSheetModal(for: self) { done($0 == .alertFirstButtonReturn) }
    }
    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration, for action: WKNavigationAction,
                 windowFeatures: WKWindowFeatures) -> WKWebView? {
        browser.open(nil, in: self, select: true, configuration: configuration).web
    }
    func webViewDidClose(_ webView: WKWebView) { close() }
    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        ask("\(frame.securityOrigin.host) says", message, ["OK"]) { _ in completionHandler() }
    }
    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        ask("\(frame.securityOrigin.host) asks", message, ["OK", "Cancel"], nil, completionHandler)
    }
    func webView(_ webView: WKWebView, runJavaScriptTextInputPanelWithPrompt prompt: String, defaultText: String?, initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping (String?) -> Void) {
        let field = NSTextField(frame: NSRect(x: 0, y: 0, width: 260, height: 24))
        field.stringValue = defaultText ?? ""
        ask("\(frame.securityOrigin.host) asks", prompt, ["OK", "Cancel"], field) { completionHandler($0 ? field.stringValue : nil) }
    }
    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.canChooseDirectories = parameters.allowsDirectories
        panel.beginSheetModal(for: self) { completionHandler($0 == .OK ? panel.urls : nil) }
    }
    func webView(_ webView: WKWebView, requestMediaCapturePermissionFor origin: WKSecurityOrigin, initiatedByFrame frame: WKFrameInfo, type: WKMediaCaptureType,
                 decisionHandler: @escaping (WKPermissionDecision) -> Void) { decisionHandler(.prompt) }
}
