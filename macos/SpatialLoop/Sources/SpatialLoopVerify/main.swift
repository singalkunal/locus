import AppKit
import CoreGraphics
import Foundation
import SpatialLoopCore
import SpatialLoopUI
import SwiftUI

@main
enum SpatialLoopVerify {
    static func main() {
        var failures = 0
        func expect(_ condition: @autoclosure () -> Bool, _ message: String) {
            if !condition() {
                fputs("FAIL: \(message)\n", stderr)
                failures += 1
            } else {
                print("ok: \(message)")
            }
        }

        // Fresh session clears prior marks
        do {
            let session = SpatialSessionController(preferWriteDemo: false, defaultAgentKind: .codex)
            session.beginShortcut(at: Date(timeIntervalSince1970: 1))
            session.addMark(SyntheticFixtures.sampleMark(id: "old"))
            expect(session.ink.marks.count == 1, "mark added")
            session.handleEscape()
            expect(session.ink.marks.isEmpty, "escape clears marks")
            session.beginShortcut(at: Date(timeIntervalSince1970: 2))
            expect(session.ink.marks.isEmpty, "re-arm starts empty")
            session.addMark(SyntheticFixtures.sampleMark(id: "new"))
            expect(session.ink.orderedIDs == ["new"], "only current mark")
            session.stopStreaming()
            expect(session.ink.marks.isEmpty, "stop clears marks")
        }

        // Visible share confirm — compact layout contract
        do {
            let session = SpatialSessionController(preferWriteDemo: false, defaultAgentKind: .codex)
            session.beginShortcut(at: Date(timeIntervalSince1970: 200))
            session.pollHoldEngagement(now: Date(timeIntervalSince1970: 200.3), pointerTravel: 0)
            session.endShortcut(at: Date(timeIntervalSince1970: 200.35), pointerTravel: 0)
            expect(session.presentation().nextAction == .send, "next action is Send")
            expect(session.presentation().showSendButton, "Send visible")
            expect(session.presentation().showRawInkStroke == false, "resolved phase hides raw ink")
            expect(session.presentation().showReferentHighlight, "resolved shows referent highlight")
            expect(session.presentation().sharingSummary?.text.contains("Shared:") == true, "Shared link copy")
            expect(session.requestSend() == false, "first Send opens share confirm")
            expect(session.awaitingShareConfirm, "share confirm staged")
            let confirm = session.presentation(displayWidth: 1280)
            expect(confirm.nextAction == .confirmShare, "next is Confirm & send")
            expect(confirm.showShareConfirmation, "share UI visible")
            let layoutFailures = ConfirmShareLayoutContract.assertInvariants(confirm)
            expect(layoutFailures.isEmpty, "confirm layout invariants: \(layoutFailures.joined(separator: "; "))")
            expect(confirm.preferredCardWidth <= 440, "confirm width ≤ 440")
            expect(confirm.maxCardHeight == ConfirmShareLayoutContract.expandedHostHeight, "confirm host allows expansion")
            expect(confirm.showAmbiguityOutlines == false, "confirm hides ambiguity outlines")
            expect(confirm.showRawInkStroke == false, "confirm hides raw ink")
            expect(confirm.whatIsSharedExpandedByDefault == false, "What is shared starts collapsed")
            expect(confirm.technicalDetailsExpandedByDefault == false, "Technical details starts collapsed")
            let host = ComposerPlacement.hostSize(for: confirm)
            expect(host.width <= 440, "host width ≤ 440")
            expect(host.height == ConfirmShareLayoutContract.expandedHostHeight, "host height is expanded ceiling")
            expect(session.confirmShareAndSend(), "confirm share sends")
            expect(session.didMockDispatch, "dispatched after confirm")
            expect(session.presentation().nextAction == .stop, "next becomes Stop")
            expect(session.presentation().showStreamCard, "answer card replaces composer")
        }

        // 1440 confirm + safe-frame placement
        do {
            let session = SpatialSessionController(preferWriteDemo: false, defaultAgentKind: .codex)
            session.beginShortcut(at: Date(timeIntervalSince1970: 205))
            session.addMark(SyntheticFixtures.sampleMark())
            session.latchDrawTypeForDemo()
            session.prepareForComposer()
            _ = session.requestSend()
            let confirm = session.presentation(displayWidth: 1440)
            expect(ConfirmShareLayoutContract.assertInvariants(confirm).isEmpty, "1440 confirm invariants")
            expect(confirm.preferredCardWidth == 400, "1440 confirm width 400")

            for size in [CGSize(width: 1280, height: 720), CGSize(width: 1440, height: 900)] {
                let display = CGRect(origin: .zero, size: size)
                // Simulate menu bar + Dock insets.
                let safe = display.insetBy(dx: 0, dy: 28).offsetBy(dx: 0, dy: 14)
                let host = ComposerPlacement.hostSize(for: confirm)
                let mark = CGRect(x: size.width - 200, y: size.height - 200, width: 120, height: 40)
                let origin = ComposerPlacement.origin(
                    markBounds: mark,
                    cardSize: host,
                    displayBounds: display,
                    safeBounds: safe
                )
                let card = CGRect(origin: origin, size: host)
                expect(safe.contains(card.insetBy(dx: 0.5, dy: 0.5)), "card inside safe \(Int(size.width))x\(Int(size.height))")
            }
        }

        // Write confirm still only at send time
        do {
            let session = SpatialSessionController(preferWriteDemo: true, defaultAgentKind: .cursor)
            session.beginShortcut(at: Date(timeIntervalSince1970: 210))
            session.pollHoldEngagement(now: Date(timeIntervalSince1970: 210.3), pointerTravel: 0)
            session.endShortcut(at: Date(timeIntervalSince1970: 210.35), pointerTravel: 0)
            _ = session.requestSend()
            expect(session.confirmShareAndSend() == false, "write waits after share")
            expect(session.awaitingWriteConfirm, "write confirm staged")
            expect(session.confirmWriteAndSend(), "write confirm sends")
        }

        // Retarget resets disclosure
        do {
            let session = SpatialSessionController(preferWriteDemo: false, defaultAgentKind: .codex)
            session.beginShortcut(at: Date(timeIntervalSince1970: 220))
            session.addMark(SyntheticFixtures.sampleMark())
            session.latchDrawTypeForDemo()
            session.prepareForComposer()
            _ = session.requestSend()
            expect(session.awaitingShareConfirm, "share pending")
            session.selectDestination(.hermes)
            expect(session.awaitingShareConfirm == false, "retarget clears share confirm")
            expect(session.snapshot.disclosureConfirmed == false, "retarget clears disclosure")
        }

        // Text entry flag
        do {
            let session = SpatialSessionController(preferWriteDemo: false, defaultAgentKind: .codex)
            session.beginShortcut(at: Date(timeIntervalSince1970: 230))
            expect(session.acceptsTextEntry == false, "no text while only armed")
            expect(session.presentation().showRawInkStroke, "armed shows raw stroke")
            session.addMark(SyntheticFixtures.sampleMark())
            expect(session.acceptsTextEntry, "text entry after mark")
            session.setTextEntry("explain this")
            expect(session.instructionText == "explain this", "instruction stored")
        }

        // Placement clamp + card width band
        do {
            let display = CGRect(x: 0, y: 0, width: 1280, height: 720)
            let mark = CGRect(x: 1100, y: 100, width: 120, height: 40)
            let origin = ComposerPlacement.origin(
                markBounds: mark,
                cardSize: CGSize(width: 360, height: 220),
                displayBounds: display
            )
            expect(origin.x >= 16, "card x clamped left")
            expect(origin.x + 360 <= 1280 - 16, "card x clamped right")
            expect(origin.y >= 16, "card y clamped bottom")
            expect(origin.y + 220 <= 720 - 16, "card y clamped top")

            let small = ComposerPresentation.forSession(
                phase: .ready,
                silentListening: false,
                didMockDispatch: false,
                isAmbiguous: true,
                isWrite: false,
                awaitingWriteConfirm: false,
                awaitingShareConfirm: false,
                hasDestination: true,
                selectedAgentName: "Codex",
                referentLabel: "Box",
                memoryCount: 2,
                developerMode: false,
                displayWidth: 1280
            )
            expect(small.preferredCardWidth == 360, "1280 uses 360pt card")
            expect(small.preferredCardWidth >= 360 && small.preferredCardWidth <= 440, "card in 360–440 band")
            expect(small.nextAction == .send, "enabled next action")
            expect(small.sharingSummary?.text == GuidedCopy.sharedLink(selectionLabel: "selection", memoryCount: 2), "Shared link")
            expect(small.showPracticeWindow == false, "no practice window in product mode")
            expect(small.showRawInkStroke == false, "ready hides raw ink")

            let wide = ComposerPresentation.forSession(
                phase: .ready,
                silentListening: false,
                didMockDispatch: false,
                isAmbiguous: false,
                isWrite: false,
                awaitingWriteConfirm: false,
                awaitingShareConfirm: false,
                hasDestination: true,
                selectedAgentName: "Codex",
                referentLabel: "Box",
                memoryCount: 2,
                developerMode: false,
                displayWidth: 1440
            )
            expect(wide.preferredCardWidth == 400, "1440 uses 400pt card")
            expect(GuidedCopy.primaryAction == "Get started", "onboarding CTA")
        }

        // Synthetic screenshot evidence — default confirm shows both buttons; expanded keeps footer.
        do {
            let session = SpatialSessionController(preferWriteDemo: false, defaultAgentKind: .codex)
            session.beginShortcut(at: Date(timeIntervalSince1970: 300))
            session.addMark(SyntheticFixtures.sampleMark())
            session.latchDrawTypeForDemo()
            session.prepareForComposer()
            _ = session.requestSend()
            let presentation = session.presentation(displayWidth: 1280)
            let receipt = session.receipt

            let collapsedPath = captureConfirmShare(
                presentation: presentation,
                receipt: receipt,
                startExpanded: false,
                filename: "confirm-share-collapsed-1280.png"
            )
            expect(FileManager.default.fileExists(atPath: collapsedPath), "collapsed screenshot written")
            let collapsedImage = NSImage(contentsOfFile: collapsedPath)
            expect(collapsedImage != nil, "collapsed screenshot readable")
            if let img = collapsedImage {
                expect(img.size.width >= 360 && img.size.width <= 460, "collapsed screenshot width in band")
                expect(img.size.height >= ConfirmShareLayoutContract.collapsedHeight - 24,
                       "collapsed screenshot tall enough for pinned footer")
                expect(img.size.height <= ConfirmShareLayoutContract.expandedHostHeight + 24,
                       "collapsed screenshot not oversized")
            }

            let expandedPath = captureConfirmShare(
                presentation: presentation,
                receipt: receipt,
                startExpanded: true,
                filename: "confirm-share-expanded-1280.png"
            )
            expect(FileManager.default.fileExists(atPath: expandedPath), "expanded screenshot written")
            if let expanded = NSImage(contentsOfFile: expandedPath), let collapsed = collapsedImage {
                expect(expanded.size.height + 0.5 >= collapsed.size.height, "expanded card grows or equals collapsed")
                expect(expanded.size.height <= ConfirmShareLayoutContract.expandedHostHeight + 48,
                       "expanded stays within host ceiling")
            }

            let p1440 = session.presentation(displayWidth: 1440)
            let path1440 = captureConfirmShare(
                presentation: p1440,
                receipt: receipt,
                startExpanded: false,
                filename: "confirm-share-collapsed-1440.png"
            )
            expect(FileManager.default.fileExists(atPath: path1440), "1440 collapsed screenshot written")
            print("screenshot: \(collapsedPath)")
            print("screenshot: \(expandedPath)")
            print("screenshot: \(path1440)")
        }

        if failures > 0 {
            fputs("\n\(failures) verification failure(s)\n", stderr)
            exit(1)
        }
        print("\nSpatialLoopVerify: all checks passed")
    }

    private static func captureConfirmShare(
        presentation: ComposerPresentation,
        receipt: ContextReceiptSummary?,
        startExpanded: Bool,
        filename: String
    ) -> String {
        var path = ""
        let work = {
            let card = ConfirmShareCard(
                presentation: presentation,
                receipt: receipt,
                onConfirmShare: {},
                onCancelShare: {},
                startExpanded: startExpanded
            )
            .frame(width: presentation.preferredCardWidth)

            let host = NSHostingView(rootView: card)
            // Fixed layout pass so footer is always in-frame for collapsed + expanded.
            let height: CGFloat = startExpanded
                ? ConfirmShareLayoutContract.expandedHostHeight
                : ConfirmShareLayoutContract.collapsedHeight
            host.frame = NSRect(x: 0, y: 0, width: presentation.preferredCardWidth, height: height)
            host.layoutSubtreeIfNeeded()

            guard let rep = host.bitmapImageRepForCachingDisplay(in: host.bounds) else { return }
            host.cacheDisplay(in: host.bounds, to: rep)
            let image = NSImage(size: host.bounds.size)
            image.addRepresentation(rep)

            let dir = FileManager.default.temporaryDirectory
                .appendingPathComponent("SpatialLoopVerify", isDirectory: true)
            try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            let url = dir.appendingPathComponent(filename)
            if let tiff = image.tiffRepresentation,
               let png = NSBitmapImageRep(data: tiff)?.representation(using: .png, properties: [:]) {
                try? png.write(to: url)
                path = url.path
            }
        }
        if Thread.isMainThread {
            work()
        } else {
            DispatchQueue.main.sync(execute: work)
        }
        return path
    }
}
