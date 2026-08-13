import AppKit
import SpatialLoopCore
import SpatialLoopUI
import SwiftUI

final class AppDelegate: NSObject, NSApplicationDelegate {
    private var menuBar: MenuBarController?
    private var session: SpatialSessionController!
    private var overlays: OverlayManager!
    private var practice: PracticeWindowController!
    private var shortcutMonitor: ShortcutMonitor!
    private var settingsWindow: NSWindow?
    private var historyWindow: NSWindow?

    func applicationDidFinishLaunching(_ notification: Notification) {
        let args = ProcessInfo.processInfo.arguments
        let launchDeveloper = args.contains("--developer") || UserDefaults.standard.bool(forKey: "spatialloop.developerMode")
        let preferWrite = UserDefaults.standard.object(forKey: "spatialloop.demoWritePreview") as? Bool ?? false
        session = SpatialSessionController(
            preferWriteDemo: preferWrite,
            developerMode: launchDeveloper
        )
        overlays = OverlayManager(session: session)
        practice = PracticeWindowController(session: session, overlays: overlays)
        practice.onStartPractice = { [weak self] in
            self?.overlays.rebuildDisplays()
        }
        // Product default: menu-bar utility. Do not reopen a large window when a loop ends.
        overlays.onActiveChanged = { [weak self] active in
            guard let self else { return }
            if active {
                self.practice.hideForActiveLoop()
            } else if self.session.developerMode {
                self.practice.showOnboardingIfNeeded(force: true)
            }
        }
        shortcutMonitor = ShortcutMonitor(session: session, overlays: overlays, practice: practice)
        menuBar = MenuBarController(
            onMarkAsk: { [weak self] in self?.armFromMenu() },
            onWelcome: { [weak self] in self?.practice.showOnboardingIfNeeded(force: true) },
            onSettings: { [weak self] in self?.showSettings() },
            onHistory: { [weak self] in self?.showHistory() },
            onDemo: { [weak self] in self?.runDeterministicDemo() },
            onToggleDeveloper: { [weak self] enabled in
                self?.session.developerMode = enabled
                self?.menuBar?.setDeveloperMode(enabled)
                self?.practice.refreshStatus()
                self?.overlays.refreshFromSession()
            },
            onQuit: { NSApp.terminate(nil) }
        )
        menuBar?.setDeveloperMode(launchDeveloper)
        NotificationCenter.default.addObserver(
            forName: .spatialLoopOpenSettings,
            object: nil,
            queue: .main
        ) { [weak self] _ in
            self?.showSettings()
        }
        overlays.rebuildDisplays()
        // Always present the compact welcome sheet on cold launch so the process is visibly open.
        // (Accessory + completed onboarding previously left only a menu-bar icon with no window.)
        practice.showOnboardingIfNeeded(force: true)
        NSApp.activate(ignoringOtherApps: true)
        SpatialSignpost.logger.info("SpatialLoop ready — welcome sheet + menu bar (synthetic fixtures only)")
        fputs("SpatialLoop running: welcome sheet should be visible; menu bar icon is dashed circle.\n", stderr)
    }

    func applicationWillTerminate(_ notification: Notification) {
        shortcutMonitor?.stop()
        overlays?.tearDown()
    }

    private func armFromMenu() {
        practice.markOnboardingComplete()
        practice.hideForActiveLoop()
        session.beginShortcut()
        overlays.armOverlays(capturePriorFocus: true)
        practice.refreshStatus()
    }

    private func showSettings() {
        if settingsWindow == nil {
            settingsWindow = HostedSwiftUIWindow.make(
                title: "SpatialLoop Settings",
                size: NSSize(width: 420, height: 440)
            ) { [weak self] in
                SettingsView(onClose: { self?.settingsWindow?.orderOut(nil) })
            }
        }
        settingsWindow?.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    private func showHistory() {
        if historyWindow == nil {
            historyWindow = HostedSwiftUIWindow.make(
                title: "History",
                size: NSSize(width: 360, height: 300)
            ) {
                HistoryView(entries: SyntheticFixtures.history)
            }
        }
        historyWindow?.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    private func runDeterministicDemo() {
        practice.runDeterministicDemo()
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.accessory)
app.run()
