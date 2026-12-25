import AppKit
import WebKit

let arguments = CommandLine.arguments
if arguments.count == 4 && arguments[1] == "--convert" { // --convert <folder with lists> <output folder>, for the build's checks
    let texts = FilterLists.names.map { name in
        (name: name, text: try! String(contentsOf: URL(fileURLWithPath: "\(arguments[2])/\(name).txt"), encoding: .utf8))
    }
    for (name, rules) in FilterLists.convert(texts) {
        try! JSONSerialization.data(withJSONObject: rules).write(to: URL(fileURLWithPath: "\(arguments[3])/\(name).json"))
    }
    exit(0)
}

let app = NSApplication.shared
let testing = arguments.count == 4 && arguments[1] == "--selftest" // --selftest <test site> <output folder>
let browser: Browser
if testing {
    let folder = FileManager.default.temporaryDirectory.appendingPathComponent("burro-test-\(UUID().uuidString)")
    browser = Browser(folder: folder, lists: arguments[2] + "/lists/", test: SelfTest(site: arguments[2], output: arguments[3]))
} else {
    let support = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
    browser = Browser(folder: support.appendingPathComponent("Burro"), lists: "https://easylist.to/easylist/", test: nil)
}
app.delegate = browser
app.setActivationPolicy(.regular)
app.run()
