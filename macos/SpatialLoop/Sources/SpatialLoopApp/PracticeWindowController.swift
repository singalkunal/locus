import AppKit
import SpatialLoopCore
import SpatialLoopUI
import SwiftUI

/// First-run onboarding only — not the product surface.
/// After completion, SpatialLoop is a menu-bar utility; ⌃⇧Space enters the spatial flow.
final class PracticeWindowController: NSObject {
    static let onboardingDefaultsKey = "spatialloop.didCompleteOnboarding"

    private let session: SpatialSessionController
    private let overlays: OverlayManager
    private let window: NSPanel
    private let hosting: NSHostingController<OnboardingSheetView>
    private var model: OnboardingModel
    private var permissionsWindow: NSWindow?

    var onStartPractice: (() -> Void)?

    init(session: SpatialSessionController, overlays: OverlayManager) {
        self.session = session
        self.overlays = overlays
        self.model = OnboardingModel(
            accessibilityTrusted: AXIsProcessTrusted(),
            developerMode: session.developerMode
        )
        hosting = NSHostingController(rootView: OnboardingSheetView(model: model, actions: .placeholder))
        let panel = NSPanel(
            contentRect: NSRect(x: 0, y: 0, width: SpatialChrome.onboardingWidth, height: SpatialChrome.onboardingHeight),
            styleMask: [.titled, .closable, .fullSizeContentView],
            backing: .buffered,
            defer: false
        )
        panel.title = "Welcome to SpatialLoop"
        panel.titleVisibility = .visible
        panel.isReleasedWhenClosed = false
        panel.isFloatingPanel = true
        panel.becomesKeyOnlyIfNeeded = false
        panel.level = .floating
        panel.contentViewController = hosting
        panel.setContentSize(NSSize(width: SpatialChrome.onboardingWidth, height: SpatialChrome.onboardingHeight))
        panel.center()
        self.window = panel
        super.init()
        bindActions()
        refreshStatus()
    }

    var hasCompletedOnboarding: Bool {
        UserDefaults.standard.bool(forKey: Self.onboardingDefaultsKey)
    }

    func showOnboardingIfNeeded(force: Bool = false) {
        refreshStatus()
        guard force || !hasCompletedOnboarding || session.developerMode else { return }
        // Accessory apps need an explicit activation or NSPanel stays invisible.
        NSApp.activate(ignoringOtherApps: true)
        window.collectionBehavior = [.moveToActiveSpace, .fullScreenAuxiliary]
        window.center()
        window.orderFrontRegardless()
        window.makeKeyAndOrderFront(nil)
    }

    /// Menu-bar / developer entry — same compact sheet, never a large debug window.
    func show() {
        showOnboardingIfNeeded(force: true)
    }

    func hideForActiveLoop() {
        window.orderOut(nil)
    }

    func updateAccessibilityStatus(trusted: Bool) {
        model.accessibilityTrusted = trusted
        push()
    }

    func refreshStatus() {
        model.developerMode = session.developerMode
        model.accessibilityTrusted = AXIsProcessTrusted()
        push()
        if session.presentation().showPracticeWindow == false, session.phase != .idle, session.phase != .dismissed {
            hideForActiveLoop()
        }
    }

    func markOnboardingComplete() {
        UserDefaults.standard.set(true, forKey: Self.onboardingDefaultsKey)
    }

    func runDeterministicDemo() {
        markOnboardingComplete()
        session.reset()
        session.preferWriteDemo = UserDefaults.standard.object(forKey: "spatialloop.demoWritePreview") as? Bool ?? false
        session.defaultAgentKind = SyntheticFixtures.optionalDefaultKind() ?? .codex
        session.developerMode = UserDefaults.standard.bool(forKey: "spatialloop.developerMode")
        hideForActiveLoop()
        overlays.armOverlays(capturePriorFocus: true)
        session.beginShortcut()
        let mark = SyntheticFixtures.sampleMark(
            id: "demo-mark",
            displayID: overlays.displayDescriptors().first?.id ?? 1,
            scaleFactor: overlays.displayDescriptors().first?.scaleFactor ?? 2
        )
        session.addMark(mark)
        session.latchDrawTypeForDemo()
        session.prepareForComposer()
        if session.selectedDestination == nil {
            session.selectDestination(.codex)
        }
        session.instructionText = "Explain this rate-limit box"
        _ = session.requestSend()
        _ = session.confirmShareAndSend()
        overlays.refreshFromSession()
        refreshStatus()
    }

    private func beginSpatialFlow() {
        markOnboardingComplete()
        onStartPractice?()
        session.beginShortcut()
        overlays.armOverlays(capturePriorFocus: true)
        hideForActiveLoop()
        refreshStatus()
    }

    private func bindActions() {
        let actions = OnboardingActions(
            getStarted: { [weak self] in self?.beginSpatialFlow() },
            dismissOnly: { [weak self] in
                self?.markOnboardingComplete()
                self?.hideForActiveLoop()
            },
            openPermissions: { [weak self] in self?.showPermissionsSheet() },
            openSettings: {
                NotificationCenter.default.post(name: .spatialLoopOpenSettings, object: nil)
            },
            runDemo: { [weak self] in self?.runDeterministicDemo() }
        )
        hosting.rootView = OnboardingSheetView(model: model, actions: actions)
    }

    private func push() {
        hosting.rootView = OnboardingSheetView(model: model, actions: hosting.rootView.actions)
    }

    private func showPermissionsSheet() {
        if permissionsWindow == nil {
            permissionsWindow = HostedSwiftUIWindow.make(
                title: "Permissions",
                size: NSSize(width: 400, height: 320)
            ) {
                PermissionsExplainerView(accessibilityTrusted: model.accessibilityTrusted)
            }
        }
        permissionsWindow?.makeKeyAndOrderFront(nil)
    }
}

struct OnboardingModel {
    var accessibilityTrusted: Bool
    var developerMode: Bool
}

struct OnboardingActions {
    var getStarted: () -> Void
    var dismissOnly: () -> Void
    var openPermissions: () -> Void
    var openSettings: () -> Void
    var runDemo: () -> Void

    static let placeholder = OnboardingActions(
        getStarted: {},
        dismissOnly: {},
        openPermissions: {},
        openSettings: {},
        runDemo: {}
    )
}

struct OnboardingSheetView: View {
    var model: OnboardingModel
    var actions: OnboardingActions
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        VStack(alignment: .leading, spacing: SpatialChrome.space3) {
            HStack(spacing: SpatialChrome.space2) {
                Image(systemName: "circle.dashed")
                    .font(.title2)
                    .foregroundStyle(SpatialChrome.palette(for: colorScheme).accent)
                    .accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 2) {
                    Text(GuidedCopy.headline)
                        .font(.title3.weight(.semibold))
                        .accessibilityAddTraits(.isHeader)
                    Text(GuidedCopy.explanation)
                        .font(.callout)
                        .foregroundStyle(SpatialChrome.palette(for: colorScheme).inkSecondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }

            Button(action: actions.getStarted) {
                Text(GuidedCopy.primaryAction)
                    .frame(maxWidth: .infinity)
            }
            .buttonStyle(.borderedProminent)
            .controlSize(.large)
            .accessibilityHint("Arms SpatialLoop so you can mark something, ask, and send.")

            HStack(spacing: SpatialChrome.space2) {
                Text(GuidedCopy.shortcutHint)
                    .font(.caption)
                    .foregroundStyle(SpatialChrome.palette(for: colorScheme).inkSecondary)
                Spacer()
                Label(
                    model.accessibilityTrusted ? "Accessibility on" : "Accessibility optional",
                    systemImage: model.accessibilityTrusted ? "checkmark.circle.fill" : "circle"
                )
                .font(.caption)
                .foregroundStyle(model.accessibilityTrusted
                    ? Color(nsColor: .systemGreen)
                    : SpatialChrome.palette(for: colorScheme).inkTertiary)
            }
            .accessibilityElement(children: .combine)

            Text(GuidedCopy.onboardingFooter)
                .font(.caption2)
                .foregroundStyle(SpatialChrome.palette(for: colorScheme).inkTertiary)

            HStack(spacing: SpatialChrome.space3) {
                Button("Permissions…", action: actions.openPermissions)
                Button("Settings…", action: actions.openSettings)
                Spacer()
                if model.developerMode {
                    Button("Demo", action: actions.runDemo)
                }
                Button("Done", action: actions.dismissOnly)
                    .keyboardShortcut(.cancelAction)
            }
            .buttonStyle(.link)
            .font(.caption)
        }
        .padding(SpatialChrome.space5)
        .frame(width: SpatialChrome.onboardingWidth, height: SpatialChrome.onboardingHeight, alignment: .topLeading)
        .background(.regularMaterial)
    }
}

struct PermissionsExplainerView: View {
    var accessibilityTrusted: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: SpatialChrome.space4) {
            permissionBlock(
                symbol: "accessibility",
                title: "Accessibility",
                detail: accessibilityTrusted
                    ? "Granted — global shortcut monitoring is available."
                    : "Optional for practice. Enables global ⌃⇧Space; the menu-bar app works with a local fallback."
            )
            permissionBlock(
                symbol: "rectangle.dashed.badge.record",
                title: "Screen Recording",
                detail: "Not requested. This package has no live capture."
            )
            permissionBlock(
                symbol: "mic.slash",
                title: "Microphone",
                detail: "Hold mode uses a silent mock indicator only. No audio is recorded."
            )
            Spacer(minLength: 0)
        }
        .padding(SpatialChrome.space5)
        .frame(minWidth: 380, minHeight: 280, alignment: .topLeading)
        .background(.regularMaterial)
    }

    private func permissionBlock(symbol: String, title: String, detail: String) -> some View {
        HStack(alignment: .top, spacing: SpatialChrome.space3) {
            Image(systemName: symbol)
                .font(.body)
                .frame(width: 22)
                .foregroundStyle(.secondary)
            VStack(alignment: .leading, spacing: 4) {
                Text(title).font(.body.weight(.semibold))
                Text(detail)
                    .font(.callout)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .accessibilityElement(children: .combine)
    }
}

extension Notification.Name {
    static let spatialLoopOpenSettings = Notification.Name("spatialloop.openSettings")
}
