import AppKit
import SpatialLoopCore

/// Global monitoring when Accessibility is granted; otherwise practice-window local fallback.
final class ShortcutMonitor {
    private let session: SpatialSessionController
    private let overlays: OverlayManager
    private weak var practice: PracticeWindowController?

    private var globalMonitor: Any?
    private var localMonitor: Any?
    private var holdPoller: Timer?
    private var downLocation: NSPoint?
    private var accessibilityTrusted = false

    /// Default practice chord: Control+Shift+Space (collision still needs real-world validation).
    private let requiredFlags: NSEvent.ModifierFlags = [.control, .shift]
    private let spaceKeyCode: UInt16 = 49

    init(session: SpatialSessionController, overlays: OverlayManager, practice: PracticeWindowController) {
        self.session = session
        self.overlays = overlays
        self.practice = practice
        start()
    }

    func stop() {
        if let globalMonitor { NSEvent.removeMonitor(globalMonitor) }
        if let localMonitor { NSEvent.removeMonitor(localMonitor) }
        holdPoller?.invalidate()
        globalMonitor = nil
        localMonitor = nil
        holdPoller = nil
    }

    private func start() {
        accessibilityTrusted = AXIsProcessTrusted()
        practice?.updateAccessibilityStatus(trusted: accessibilityTrusted)

        localMonitor = NSEvent.addLocalMonitorForEvents(matching: [.keyDown, .keyUp]) { [weak self] event in
            self?.handle(event)
            return event
        }

        if accessibilityTrusted {
            globalMonitor = NSEvent.addGlobalMonitorForEvents(matching: [.keyDown, .keyUp]) { [weak self] event in
                self?.handle(event)
            }
        }
    }

    private func handle(_ event: NSEvent) {
        let flags = event.modifierFlags.intersection(.deviceIndependentFlagsMask)
        let isChord = flags == requiredFlags && event.keyCode == spaceKeyCode
        let useFallback = UserDefaults.standard.object(forKey: "spatialloop.useLocalKeyFallback") as? Bool ?? true

        if event.keyCode == 53, overlays.isActive, event.type == .keyDown {
            overlays.dismiss(returnFocus: true)
            practice?.refreshStatus()
            return
        }

        guard isChord else { return }

        // If global monitoring is unavailable, only accept chord when practice window is key
        // or local fallback is enabled and event is local.
        if !accessibilityTrusted {
            guard useFallback else { return }
        }

        if event.type == .keyDown, !event.isARepeat {
            downLocation = NSEvent.mouseLocation
            session.beginShortcut()
            overlays.armOverlays(capturePriorFocus: true)
            startHoldPolling()
            practice?.refreshStatus()
        } else if event.type == .keyUp {
            holdPoller?.invalidate()
            holdPoller = nil
            let travel = pointerTravel()
            session.endShortcut(pointerTravel: travel)
            overlays.refreshFromSession()
            practice?.refreshStatus()
            downLocation = nil
        }
    }

    private func startHoldPolling() {
        holdPoller?.invalidate()
        holdPoller = Timer.scheduledTimer(withTimeInterval: 0.03, repeats: true) { [weak self] _ in
            guard let self else { return }
            self.session.pollHoldEngagement(pointerTravel: self.pointerTravel())
            if self.session.silentMockListening {
                self.overlays.refreshFromSession()
                self.practice?.refreshStatus()
            }
        }
    }

    private func pointerTravel() -> Double {
        guard let downLocation else { return 0 }
        let now = NSEvent.mouseLocation
        return hypot(now.x - downLocation.x, now.y - downLocation.y)
    }
}
