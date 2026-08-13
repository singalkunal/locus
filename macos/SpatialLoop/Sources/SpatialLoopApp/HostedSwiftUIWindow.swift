import AppKit
import SwiftUI

enum HostedSwiftUIWindow {
    static func make<Content: View>(
        title: String,
        size: NSSize,
        @ViewBuilder content: () -> Content
    ) -> NSWindow {
        let root = NSHostingController(rootView: content())
        let window = NSWindow(contentViewController: root)
        window.title = title
        window.styleMask = [.titled, .closable, .miniaturizable, .resizable]
        window.setContentSize(size)
        window.isReleasedWhenClosed = false
        window.center()
        return window
    }
}
