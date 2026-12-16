// AgentsOneQ.app: Herdr in a window of its own.
//
// The window runs Herdr's client in a terminal view (SwiftTerm). Herdr's server, and with it every agent, runs on
// by itself: closing the window only detaches. The Dock icon carries the number of agents that need you, which
// agentsoneq's heartbeat writes to app.json in its state folder, together with what the window needs to start:
// Herdr's path and the Terminal profile whose font and colors to use.
import AppKit
import SwiftTerm

let home = FileManager.default.homeDirectoryForCurrentUser.path
let stateDir: String = {
    let env = ProcessInfo.processInfo.environment
    if let s = env["XDG_STATE_HOME"], !s.isEmpty { return s + "/agentsoneq" }
    return home + "/.local/state/agentsoneq"
}()
let stale: TimeInterval = 60   // a count older than this: the heartbeat stopped, show no number

func readState() -> [String: Any] {
    guard let data = FileManager.default.contents(atPath: stateDir + "/app.json"),
          let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return [:] }
    return obj
}

func shellQuote(_ s: String) -> String { "'" + s.replacingOccurrences(of: "'", with: "'\\''") + "'" }

/// Font, colors and Option key of one of Terminal's profiles; nil values where the profile has none.
struct Profile {
    var font: NSFont?
    var text: NSColor?
    var background: NSColor?
    var cursor: NSColor?
    var selection: NSColor?
    var ansi: [NSColor] = []
    var optionAsMeta = false

    init(named name: String?) {
        guard let name, !name.isEmpty,
              let all = UserDefaults(suiteName: "com.apple.Terminal")?.dictionary(forKey: "Window Settings"),
              let p = all[name] as? [String: Any] else { return }
        func object<T: NSObject & NSCoding>(_ key: String, _ type: T.Type) -> T? {
            guard let data = p[key] as? Data else { return nil }
            return try? NSKeyedUnarchiver.unarchivedObject(ofClass: type, from: data)
        }
        font = object("Font", NSFont.self)
        text = object("TextColor", NSColor.self)
        background = object("BackgroundColor", NSColor.self)
        cursor = object("CursorColor", NSColor.self)
        selection = object("SelectionColor", NSColor.self)
        let names = ["Black", "Red", "Green", "Yellow", "Blue", "Magenta", "Cyan", "White"]
        let colors = (names.map { "ANSI\($0)Color" } + names.map { "ANSIBright\($0)Color" }).compactMap { object($0, NSColor.self) }
        if colors.count == 16 { ansi = colors }
        optionAsMeta = (p["useOptionAsMetaKey"] as? Bool) ?? false
    }
}

func termColor(_ c: NSColor) -> SwiftTerm.Color {
    let s = c.usingColorSpace(.sRGB) ?? c
    return SwiftTerm.Color(red: UInt16(s.redComponent * 65535), green: UInt16(s.greenComponent * 65535),
                           blue: UInt16(s.blueComponent * 65535))
}

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate, LocalProcessTerminalViewDelegate {
    var window: NSWindow!
    var term: LocalProcessTerminalView!
    var timer: Timer?

    func applicationDidFinishLaunching(_ notification: Notification) {
        buildMenu()
        let state = readState()
        let profile = Profile(named: state["profile"] as? String)
        // Terminal may use a proportional font (the system font) and space it on a grid; the view needs a fixed-pitch
        // one: the system's monospaced font in the same size.
        let size = profile.font?.pointSize ?? 13
        let font = profile.font.flatMap { $0.isFixedPitch ? $0 : nil } ?? NSFont.monospacedSystemFont(ofSize: size, weight: .regular)
        term = LocalProcessTerminalView(frame: NSRect(x: 0, y: 0, width: 1280, height: 800))
        term.font = font
        term.processDelegate = self
        term.optionAsMetaKey = profile.optionAsMeta   // off, as in Terminal: Option types @, [ and ] on many layouts
        if profile.ansi.count == 16 { term.installColors(profile.ansi.map(termColor)) }
        if let c = profile.text { term.nativeForegroundColor = c }
        if let c = profile.cursor { term.caretColor = c }
        if let c = profile.selection { term.selectedTextBackgroundColor = c }

        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1280, height: 800),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        window.title = "AgentsOneQ"
        window.delegate = self
        window.tabbingMode = .disallowed
        if let bg = profile.background {
            term.nativeBackgroundColor = bg.withAlphaComponent(1)
            if bg.alphaComponent < 1 {   // a see-through profile such as Clear Dark
                term.backgroundOpacity = bg.alphaComponent
                window.isOpaque = false
                window.backgroundColor = .clear
            }
        }
        window.contentView = term
        if !window.setFrameUsingName("AgentsOneQ") { window.center() }
        window.setFrameAutosaveName("AgentsOneQ")
        window.makeKeyAndOrderFront(nil)
        window.makeFirstResponder(term)
        start(state)
        badge()
        timer = Timer.scheduledTimer(withTimeInterval: 2, repeats: true) { [weak self] _ in MainActor.assumeIsolated { self?.badge() } }
        NSApp.activate(ignoringOtherApps: true)
    }

    /// Herdr's client, through a login shell so it gets the PATH and locale of the user's shell.
    func start(_ state: [String: Any]) {
        let env = ProcessInfo.processInfo.environment
        let shell = env["SHELL"] ?? "/bin/zsh"
        let herdr = (state["herdr"] as? String) ?? "herdr"
        // The client starts in the home folder: a start in Documents would make macOS ask this app for access to it
        // (again after every build, as the app is signed for this machine only). The agents run in Herdr's server.
        let dir = home
        // Nothing of a terminal or a Herdr pane it may have been started from: Herdr would take itself for nested.
        var vars = env.filter { !["TERM", "TERM_PROGRAM", "TERM_PROGRAM_VERSION", "TERM_SESSION_ID", "COLORTERM", "TMUX"].contains($0.key) && !$0.key.hasPrefix("HERDR_") }
        vars["TERM"] = "xterm-256color"
        vars["COLORTERM"] = "truecolor"
        vars["TERM_PROGRAM"] = "AgentsOneQ"
        if vars["LANG"] == nil { vars["LANG"] = "en_US.UTF-8" }
        term.startProcess(executable: shell, args: ["-l", "-c", "exec " + shellQuote(herdr)],
                          environment: vars.map { "\($0.key)=\($0.value)" }, execName: "-" + (shell as NSString).lastPathComponent,
                          currentDirectory: dir)
    }

    /// The number of agents that need you, on the Dock icon; nothing while the heartbeat is silent.
    func badge() {
        let s = readState()
        let count = (s["count"] as? Int) ?? 0
        let fresh = Date().timeIntervalSince1970 - ((s["at"] as? Double) ?? 0) < stale
        let label = fresh && count > 0 ? String(count) : nil
        if NSApp.dockTile.badgeLabel != label { NSApp.dockTile.badgeLabel = label }
    }

    func buildMenu() {
        let main = NSMenu()
        func item(_ title: String, _ action: Selector?, _ key: String, _ mods: NSEvent.ModifierFlags = .command) -> NSMenuItem {
            let i = NSMenuItem(title: title, action: action, keyEquivalent: key)
            i.keyEquivalentModifierMask = mods
            return i
        }
        func submenu(_ title: String, _ items: [NSMenuItem]) {
            let m = NSMenu(title: title)
            items.forEach { m.addItem($0) }
            let top = NSMenuItem(title: title, action: nil, keyEquivalent: "")
            top.submenu = m
            main.addItem(top)
        }
        submenu("AgentsOneQ", [item("Hide AgentsOneQ", #selector(NSApplication.hide(_:)), "h"),
                               item("Hide Others", #selector(NSApplication.hideOtherApplications(_:)), "h", [.command, .option]),
                               .separator(),
                               item("Quit AgentsOneQ (agents keep running)", #selector(NSApplication.terminate(_:)), "q")])
        submenu("Edit", [item("Copy", #selector(NSText.copy(_:)), "c"), item("Paste", #selector(NSText.paste(_:)), "v"),
                         item("Select All", #selector(NSText.selectAll(_:)), "a")])
        submenu("Window", [item("Minimize", #selector(NSWindow.miniaturize(_:)), "m"),
                           item("Close", #selector(NSWindow.performClose(_:)), "w")])
        NSApp.mainMenu = main
    }

    // A click on the Dock icon brings the window back.
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        window?.makeKeyAndOrderFront(nil)
        return true
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    func applicationWillTerminate(_ notification: Notification) {
        term?.terminate()   // only the client: Herdr's server and the agents run on
    }

    // LocalProcessTerminalViewDelegate
    func sizeChanged(source: LocalProcessTerminalView, newCols: Int, newRows: Int) {}
    func setTerminalTitle(source: LocalProcessTerminalView, title: String) {
        window.title = title.isEmpty ? "AgentsOneQ" : "AgentsOneQ · " + title
    }
    func hostCurrentDirectoryUpdate(source: TerminalView, directory: String?) {}
    func processTerminated(source: TerminalView, exitCode: Int32?) {
        DispatchQueue.main.async { NSApp.terminate(nil) }   // Herdr detached or quit: so does the window
    }
}

MainActor.assumeIsolated {
    let app = NSApplication.shared
    let delegate = AppDelegate()
    app.delegate = delegate
    app.setActivationPolicy(.regular)
    app.run()
}
