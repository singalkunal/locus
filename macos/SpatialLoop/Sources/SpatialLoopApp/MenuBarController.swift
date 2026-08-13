import AppKit
import ObjectiveC

final class MenuBarController {
    private let statusItem: NSStatusItem
    private var developerItem: NSMenuItem?

    init(
        onMarkAsk: @escaping () -> Void,
        onWelcome: @escaping () -> Void,
        onSettings: @escaping () -> Void,
        onHistory: @escaping () -> Void,
        onDemo: @escaping () -> Void,
        onToggleDeveloper: @escaping (Bool) -> Void,
        onQuit: @escaping () -> Void
    ) {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        if let button = statusItem.button {
            let image = NSImage(
                systemSymbolName: "circle.dashed",
                accessibilityDescription: "SpatialLoop"
            )
            image?.isTemplate = true
            button.image = image
            button.title = " Spatial"
            button.imagePosition = .imageLeading
            button.toolTip = "SpatialLoop — Mark & Ask or ⌃⇧Space"
        }

        let menu = NSMenu()
        menu.addItem(makeItem(GuidedCopyTitle.markAsk, key: "", action: onMarkAsk))
        menu.addItem(makeItem("Welcome…", key: "", action: onWelcome))
        menu.addItem(NSMenuItem.separator())
        menu.addItem(makeItem("History…", key: "h", action: onHistory))
        menu.addItem(makeItem("Settings…", key: ",", action: onSettings))
        menu.addItem(NSMenuItem.separator())
        let developer = NSMenuItem(
            title: "Developer Mode",
            action: #selector(Handler.invoke),
            keyEquivalent: ""
        )
        let enabled = UserDefaults.standard.bool(forKey: "spatialloop.developerMode")
        developer.state = enabled ? .on : .off
        let developerHandler = Handler {
            let next = !UserDefaults.standard.bool(forKey: "spatialloop.developerMode")
            UserDefaults.standard.set(next, forKey: "spatialloop.developerMode")
            onToggleDeveloper(next)
        }
        developer.target = developerHandler
        objc_setAssociatedObject(developer, &Handler.assocKey, developerHandler, .OBJC_ASSOCIATION_RETAIN)
        developerItem = developer
        menu.addItem(developer)
        menu.addItem(makeItem("Run Guided Demo", key: "d", action: onDemo))
        menu.addItem(NSMenuItem.separator())
        menu.addItem(makeItem("Quit SpatialLoop", key: "q", action: onQuit))
        statusItem.menu = menu
    }

    func setDeveloperMode(_ enabled: Bool) {
        developerItem?.state = enabled ? .on : .off
    }

    private func makeItem(_ title: String, key: String, action: @escaping () -> Void) -> NSMenuItem {
        let item = NSMenuItem(title: title, action: #selector(Handler.invoke), keyEquivalent: key)
        let handler = Handler(action)
        item.target = handler
        objc_setAssociatedObject(item, &Handler.assocKey, handler, .OBJC_ASSOCIATION_RETAIN)
        return item
    }

    private final class Handler: NSObject {
        static var assocKey: UInt8 = 0
        let block: () -> Void
        init(_ block: @escaping () -> Void) { self.block = block }
        @objc func invoke() { block() }
    }
}

/// Avoid importing SpatialLoopCore into this file for a single string — keep menu titles local.
private enum GuidedCopyTitle {
    static let markAsk = "Mark & Ask"
}
