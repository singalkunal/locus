import AppKit
import OSLog
import SpatialLoopCore
import SpatialLoopUI
import SwiftUI

/// Per-display borderless transparent overlay windows.
final class OverlayManager {
    private let session: SpatialSessionController
    private var controllers: [UInt32: OverlayWindowController] = [:]
    private var paintSignpost: OSSignpostIntervalState?
    private(set) var isActive = false
    var onActiveChanged: ((Bool) -> Void)?

    init(session: SpatialSessionController) {
        self.session = session
        NotificationCenter.default.addObserver(
            self,
            selector: #selector(screensChanged),
            name: NSApplication.didChangeScreenParametersNotification,
            object: nil
        )
    }

    deinit {
        NotificationCenter.default.removeObserver(self)
    }

    func rebuildDisplays() {
        let screens = NSScreen.screens
        var seen = Set<UInt32>()
        for (index, screen) in screens.enumerated() {
            let displayID = UInt32(index + 1)
            seen.insert(displayID)
            if let existing = controllers[displayID] {
                existing.updateFrame(screen.frame, scale: screen.backingScaleFactor)
            } else {
                let controller = OverlayWindowController(
                    displayID: displayID,
                    screen: screen,
                    session: session,
                    onEscape: { [weak self] in self?.dismiss(returnFocus: true) },
                    onMarkCommitted: { [weak self] mark in
                        self?.session.addMark(mark)
                        self?.refreshFromSession()
                    },
                    onMutate: { [weak self] in
                        self?.refreshFromSession()
                    }
                )
                controllers[displayID] = controller
            }
        }
        for id in controllers.keys where !seen.contains(id) {
            controllers[id]?.tearDown()
            controllers[id] = nil
        }
    }

    func armOverlays(capturePriorFocus: Bool) {
        if capturePriorFocus {
            let front = NSWorkspace.shared.frontmostApplication
            session.notePriorFocus(bundleID: front?.bundleIdentifier, pid: front?.processIdentifier)
        }
        paintSignpost = SpatialSignpost.beginShortcutToFirstPaint()
        isActive = true
        onActiveChanged?(true)
        for controller in controllers.values {
            controller.clearInkLayers()
            controller.showArmed()
        }
        if let paintSignpost {
            SpatialSignpost.endShortcutToFirstPaint(paintSignpost)
            self.paintSignpost = nil
        }
        refreshFromSession()
    }

    func refreshFromSession() {
        for controller in controllers.values {
            controller.render(session: session)
        }
    }

    func dismiss(returnFocus: Bool) {
        session.handleEscape()
        isActive = false
        onActiveChanged?(false)
        for controller in controllers.values {
            controller.clearInkLayers()
            controller.hide()
        }
        if returnFocus {
            restoreFocus()
        }
    }

    func tearDown() {
        for controller in controllers.values {
            controller.clearInkLayers()
            controller.tearDown()
        }
        controllers.removeAll()
    }

    func displayDescriptors() -> [DisplayDescriptor] {
        NSScreen.screens.enumerated().map { index, screen in
            DisplayDescriptor(
                id: UInt32(index + 1),
                frameGlobalPoints: screen.frame,
                scaleFactor: screen.backingScaleFactor,
                name: screen.localizedName
            )
        }
    }

    private func restoreFocus() {
        let focus = session.consumeFocusReturn()
        if let pid = focus.previousPID,
           let app = NSRunningApplication(processIdentifier: pid) {
            app.activate(options: [.activateIgnoringOtherApps])
        }
    }

    @objc private func screensChanged() {
        rebuildDisplays()
        if isActive {
            armOverlays(capturePriorFocus: false)
        }
    }
}

/// Borderless overlays refuse key status by default; subclass so TextField / Send work.
private final class KeyableOverlayWindow: NSWindow {
    override var canBecomeKey: Bool { true }
    override var canBecomeMain: Bool { false }
}

final class OverlayWindowController: NSObject {
    let displayID: UInt32
    private let session: SpatialSessionController
    private let window: KeyableOverlayWindow
    private let canvas: OverlayCanvasView
    private var panelHost: NSHostingView<OverlayPanelRoot>?
    private var panelLeading: NSLayoutConstraint?
    private var panelBottom: NSLayoutConstraint?
    private var panelWidth: NSLayoutConstraint?
    private var panelHeight: NSLayoutConstraint?
    private var scaleFactor: CGFloat
    private let onMutate: () -> Void
    private let onEscape: () -> Void

    init(
        displayID: UInt32,
        screen: NSScreen,
        session: SpatialSessionController,
        onEscape: @escaping () -> Void,
        onMarkCommitted: @escaping (InkMark) -> Void,
        onMutate: @escaping () -> Void
    ) {
        self.displayID = displayID
        self.session = session
        self.onMutate = onMutate
        self.onEscape = onEscape
        self.scaleFactor = screen.backingScaleFactor

        let content = OverlayCanvasView(
            displayID: displayID,
            scaleFactor: screen.backingScaleFactor,
            onMarkCommitted: onMarkCommitted,
            onEscape: onEscape,
            onTab: {
                let count = session.graph?.referents.first?.candidates.count ?? 0
                guard count > 0 else { return }
                let next = (session.snapshot.selectedCandidateIndex + 1) % count
                session.selectCandidate(index: next)
                onMutate()
            },
            onReturn: {
                session.handleReturn()
                onMutate()
            }
        )
        self.canvas = content

        let window = KeyableOverlayWindow(
            contentRect: screen.frame,
            styleMask: [.borderless, .fullSizeContentView],
            backing: .buffered,
            defer: false,
            screen: screen
        )
        window.isOpaque = false
        window.backgroundColor = .clear
        window.hasShadow = false
        window.level = .floating
        window.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary]
        window.ignoresMouseEvents = true
        window.acceptsMouseMovedEvents = true
        window.isReleasedWhenClosed = false
        window.hidesOnDeactivate = false
        window.animationBehavior = .utilityWindow
        window.contentView = content
        self.window = window

        super.init()

        let root = makeRoot(model: OverlayPanelModel())
        let host = NSHostingView(rootView: root)
        host.translatesAutoresizingMaskIntoConstraints = false
        host.setContentHuggingPriority(.required, for: .horizontal)
        host.setContentHuggingPriority(.required, for: .vertical)
        host.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        host.setContentCompressionResistancePriority(.defaultLow, for: .vertical)
        content.addSubview(host)
        let leading = host.leadingAnchor.constraint(equalTo: content.leadingAnchor, constant: 24)
        let bottom = host.bottomAnchor.constraint(equalTo: content.bottomAnchor, constant: -24)
        let width = host.widthAnchor.constraint(equalToConstant: SpatialChrome.composerIdealWidth)
        let height = host.heightAnchor.constraint(lessThanOrEqualToConstant: ConfirmShareLayoutContract.expandedHostHeight)
        width.priority = .required
        height.priority = .required
        NSLayoutConstraint.activate([
            leading,
            bottom,
            width,
            height
        ])
        panelLeading = leading
        panelBottom = bottom
        panelWidth = width
        panelHeight = height
        panelHost = host
        updatePanel(session: session)
    }

    func updateFrame(_ frame: NSRect, scale: CGFloat) {
        scaleFactor = scale
        canvas.scaleFactor = scale
        window.setFrame(frame, display: true)
    }

    func clearInkLayers() {
        canvas.resetTransientInk()
    }

    func showArmed() {
        window.ignoresMouseEvents = false
        window.orderFrontRegardless()
        canvas.becomeFirstResponderProxy()
    }

    func activateKeyFocus() {
        // Temporary key activation so SwiftUI TextField / Send are interactive.
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        canvas.window?.makeFirstResponder(panelHost)
    }

    func hide() {
        window.ignoresMouseEvents = true
        window.orderOut(nil)
        canvas.resetTransientInk()
    }

    func tearDown() {
        canvas.resetTransientInk()
        window.orderOut(nil)
    }

    func render(session: SpatialSessionController) {
        let windowBounds = CGRect(origin: .zero, size: window.frame.size)
        let safeBounds = visibleBoundsInWindow()
        let presentation = session.presentation(displayWidth: safeBounds.width)
        let marks = session.ink.marks.filter { $0.displayID == displayID }
        canvas.render(
            marks: marks,
            graph: session.graph,
            selectedIndex: session.snapshot.selectedCandidateIndex,
            isStale: session.snapshot.isStale,
            phase: session.phase,
            inkOpacity: presentation.inkOpacity,
            showRawInkStroke: presentation.showRawInkStroke,
            showReferentHighlight: presentation.showReferentHighlight,
            showAmbiguityOutlines: presentation.showAmbiguityOutlines
        )
        let hostSize = ComposerPlacement.hostSize(for: presentation)
        repositionPanel(
            markBounds: session.graph?.referents.first?.outline ?? marks.last?.bounds,
            presentation: presentation,
            hostSize: hostSize,
            displayBounds: windowBounds,
            safeBounds: safeBounds
        )
        updatePanel(session: session)
        let interactivePhases: Set<InteractionPhase> = [.armed, .attending, .resolving, .ready, .dispatched]
        window.ignoresMouseEvents = !interactivePhases.contains(session.phase)
        if presentation.needsKeyFocus {
            activateKeyFocus()
        }
    }

    /// screen.visibleFrame converted into this overlay window's AppKit coordinates.
    private func visibleBoundsInWindow() -> CGRect {
        guard let screen = window.screen else {
            return CGRect(origin: .zero, size: window.frame.size)
        }
        let visible = screen.visibleFrame
        let frame = window.frame
        return CGRect(
            x: visible.minX - frame.minX,
            y: visible.minY - frame.minY,
            width: visible.width,
            height: visible.height
        )
    }

    private func repositionPanel(
        markBounds: CGRect?,
        presentation: ComposerPresentation,
        hostSize: CGSize,
        displayBounds: CGRect,
        safeBounds: CGRect
    ) {
        let origin = ComposerPlacement.origin(
            markBounds: markBounds,
            cardSize: hostSize,
            displayBounds: displayBounds,
            safeBounds: safeBounds
        )
        panelWidth?.constant = hostSize.width
        panelHeight?.constant = hostSize.height
        panelLeading?.constant = origin.x
        let bottomInset = displayBounds.height - origin.y - hostSize.height
        panelBottom?.constant = -max(16, bottomInset)
    }

    private func updatePanel(session: SpatialSessionController) {
        let displayWidth = window.frame.width
        let presentation = session.presentation(displayWidth: displayWidth)
        let model = OverlayPanelModel(
            presentation: presentation,
            instruction: session.instructionText,
            destinations: session.availableDestinations,
            selectedDestination: session.selectedDestination,
            candidates: session.graph?.referents.first?.candidates ?? [],
            selectedIndex: session.snapshot.selectedCandidateIndex,
            receipt: session.receipt,
            writePreview: session.awaitingWriteConfirm ? session.actionPreview : nil,
            stream: session.streamChunks,
            referentLabel: session.graph?.referents.first?.locator,
            isStale: session.snapshot.isStale,
            debugPhase: "\(session.phase.rawValue) · next=\(presentation.nextAction.rawValue)"
        )
        panelHost?.rootView = makeRoot(model: model)
    }

    private func makeRoot(model: OverlayPanelModel) -> OverlayPanelRoot {
        OverlayPanelRoot(
            model: model,
            onInstructionChange: { [weak self] text in
                self?.session.setTextEntry(text)
            },
            onSelectDestination: { [weak self] kind in
                self?.session.selectDestination(kind)
                self?.onMutate()
            },
            onSelectCandidate: { [weak self] index in
                self?.session.selectCandidate(index: index)
                self?.onMutate()
            },
            onSend: { [weak self] in
                _ = self?.session.requestSend()
                self?.onMutate()
            },
            onConfirmShare: { [weak self] in
                _ = self?.session.confirmShareAndSend()
                self?.onMutate()
            },
            onCancelShare: { [weak self] in
                self?.session.cancelShareConfirm()
                self?.onMutate()
            },
            onConfirmWrite: { [weak self] in
                _ = self?.session.confirmWriteAndSend()
                self?.onMutate()
            },
            onCancelWrite: { [weak self] in
                self?.session.denyPreview()
                self?.onMutate()
            },
            onStop: { [weak self] in
                self?.onEscape()
            },
            onRequestKeyFocus: { [weak self] in
                self?.activateKeyFocus()
            }
        )
    }
}
