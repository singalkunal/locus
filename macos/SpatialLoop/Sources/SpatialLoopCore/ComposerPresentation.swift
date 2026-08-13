import CoreGraphics
import Foundation

/// Next obvious control the primary UI must expose — never an invisible prerequisite.
public enum ComposerNextAction: String, Codable, Sendable, Equatable {
    case none
    case mark
    case chooseAgent
    case send
    case confirmShare
    case confirmWrite
    case stop

    public var buttonTitle: String {
        switch self {
        case .none: return ""
        case .mark: return "Mark something"
        case .chooseAgent: return "Choose agent"
        case .send: return GuidedCopy.sendLabel
        case .confirmShare: return "Confirm & send"
        case .confirmWrite: return "Confirm write & send"
        case .stop: return GuidedCopy.stopLabel
        }
    }
}

/// Hard layout contract for the confirm-share surface (manual + Verify).
public enum ConfirmShareLayoutContract {
    public static let minWidth: CGFloat = 360
    public static let maxWidth: CGFloat = 440
    /// Default collapsed confirm must fit without scrolling (title + summary + row + footer).
    public static let collapsedHeight: CGFloat = 168
    /// Host ceiling when details expand — scroll lives inside; footer stays pinned.
    public static let expandedHostHeight: CGFloat = 320
    /// Bounded scroll region for expanded “What is shared” body only.
    public static let detailsScrollMaxHeight: CGFloat = 132
    public static let disclosuresDefaultExpanded = false
    public static let showRawInkStroke = false
    public static let showAmbiguityOutlines = false
    public static let showTechnicalDetailsByDefault = false

    /// Legacy alias used by older assertions — means collapsed default card height.
    public static let maxHeight: CGFloat = collapsedHeight

    public static func assertInvariants(_ ui: ComposerPresentation) -> [String] {
        var failures: [String] = []
        guard ui.showShareConfirmation else { return failures }
        if ui.preferredCardWidth < minWidth || ui.preferredCardWidth > maxWidth {
            failures.append("confirm width \(ui.preferredCardWidth) outside \(minWidth)–\(maxWidth)")
        }
        if ui.maxCardHeight < collapsedHeight || ui.maxCardHeight > expandedHostHeight {
            failures.append("confirm host height \(ui.maxCardHeight) outside \(collapsedHeight)–\(expandedHostHeight)")
        }
        if ui.showRawInkStroke {
            failures.append("confirm must not show raw ink")
        }
        if ui.showAmbiguityOutlines {
            failures.append("confirm must hide ambiguity outlines")
        }
        if ui.showAlternativeChips {
            failures.append("confirm must hide alternative chips")
        }
        if ui.whatIsSharedExpandedByDefault || ui.technicalDetailsExpandedByDefault {
            failures.append("confirm disclosures must start collapsed")
        }
        if ui.sharingSummary?.text.hasPrefix("Shared:") != true {
            failures.append("confirm must show Shared: one-liner")
        }
        return failures
    }

    public static func hostHeight(detailsExpanded: Bool) -> CGFloat {
        detailsExpanded ? expandedHostHeight : collapsedHeight
    }
}

public struct ComposerPresentation: Equatable, Sendable {
    public var stage: ComposerStage
    public var nextAction: ComposerNextAction
    public var showPracticeWindow: Bool
    public var showAnchoredComposer: Bool
    public var showListeningIndicator: Bool
    public var showAgentChip: Bool
    public var showSharingSummary: Bool
    public var showShareConfirmation: Bool
    public var showSendButton: Bool
    public var showWriteConfirmation: Bool
    public var showStreamCard: Bool
    public var showAlternativeChips: Bool
    public var showDebugInspector: Bool
    public var inkOpacity: Double
    public var showRawInkStroke: Bool
    public var showReferentHighlight: Bool
    public var showAmbiguityOutlines: Bool
    public var whatIsSharedExpandedByDefault: Bool
    public var technicalDetailsExpandedByDefault: Bool
    public var sharingSummary: SharingSummaryLine?
    public var preferredCardWidth: CGFloat
    public var maxCardHeight: CGFloat
    public var needsKeyFocus: Bool

    public static let compactWidth: CGFloat = 400
    public static let compactMaxHeight: CGFloat = 260
    public static let smallDisplayWidth: CGFloat = 1280
    public static let standardDisplayWidth: CGFloat = 1440

    public static func forSession(
        phase: InteractionPhase,
        silentListening: Bool,
        didMockDispatch: Bool,
        isAmbiguous: Bool,
        isWrite: Bool,
        awaitingWriteConfirm: Bool,
        awaitingShareConfirm: Bool,
        hasDestination: Bool,
        selectedAgentName: String?,
        referentLabel: String?,
        memoryCount: Int,
        developerMode: Bool,
        displayWidth: CGFloat = standardDisplayWidth
    ) -> ComposerPresentation {
        let active: Set<InteractionPhase> = [.armed, .attending, .resolving, .ready, .dispatched]
        let isActive = active.contains(phase)
        let streaming = didMockDispatch && phase == .dispatched
        let composing = isActive && !streaming && phase != .armed
        let confirming = awaitingShareConfirm || awaitingWriteConfirm

        var stage: ComposerStage = .idle
        if phase == .dismissed || phase == .idle { stage = phase == .dismissed ? .dismissed : .idle }
        else if streaming { stage = .streaming }
        else if awaitingWriteConfirm { stage = .confirmWrite }
        else if awaitingShareConfirm { stage = .composing }
        else if composing || silentListening || phase == .ready { stage = .composing }
        else if isActive { stage = .marking }

        let baseWidth: CGFloat = {
            if displayWidth < 1360 { return 360 }
            if displayWidth < 1500 { return 400 }
            return 420
        }()
        let width = min(ConfirmShareLayoutContract.maxWidth, max(ConfirmShareLayoutContract.minWidth, baseWidth))

        // Confirm host is tall enough for expanded details+scroll; collapsed content is shorter.
        let height: CGFloat = {
            if awaitingShareConfirm { return ConfirmShareLayoutContract.expandedHostHeight }
            if awaitingWriteConfirm { return 220 }
            return displayWidth < 1360 ? 240 : compactMaxHeight
        }()

        let next: ComposerNextAction = {
            if streaming { return .stop }
            if awaitingWriteConfirm { return .confirmWrite }
            if awaitingShareConfirm { return .confirmShare }
            if phase == .armed { return .mark }
            if !hasDestination && (phase == .ready || composing) { return .chooseAgent }
            if phase == .ready || composing { return .send }
            if phase == .attending { return .mark }
            return .none
        }()

        let summary: SharingSummaryLine? = {
            if !hasDestination && (phase == .ready || composing || awaitingShareConfirm) {
                return SharingSummaryLine(
                    text: "Choose an agent to continue",
                    isLink: false,
                    memoryCount: 0
                )
            }
            guard hasDestination else { return nil }
            let memories = max(memoryCount, 0)
            return SharingSummaryLine(
                text: GuidedCopy.sharedLink(selectionLabel: "selection", memoryCount: memories),
                isLink: true,
                memoryCount: memories
            )
        }()

        // Raw freehand only while actively marking — never during resolve/confirm/stream.
        let showRawInk = (phase == .armed || phase == .attending) && !confirming && !streaming
        let resolvedHighlightPhases: Set<InteractionPhase> = [.resolving, .ready, .dispatched]
        let showHighlight = resolvedHighlightPhases.contains(phase) && isActive
        let showAlts = isAmbiguous
            && (phase == .ready || phase == .resolving)
            && !confirming
            && !streaming

        return ComposerPresentation(
            stage: stage,
            nextAction: next,
            showPracticeWindow: developerMode && isActive,
            showAnchoredComposer: isActive && (composing || streaming || silentListening || phase == .ready || confirming),
            showListeningIndicator: silentListening,
            showAgentChip: (composing || phase == .ready) && !streaming && !confirming,
            showSharingSummary: (composing || phase == .ready) && !streaming && summary != nil && !confirming,
            showShareConfirmation: awaitingShareConfirm && !awaitingWriteConfirm,
            showSendButton: next == .send,
            showWriteConfirmation: awaitingWriteConfirm && isWrite,
            showStreamCard: streaming,
            showAlternativeChips: showAlts,
            showDebugInspector: developerMode && isActive,
            inkOpacity: {
                switch phase {
                case .armed, .attending: return showRawInk ? 0.85 : 0
                case .resolving: return 0.5
                case .ready: return confirming ? 0.35 : 0.4
                case .dispatched: return 0.22
                default: return 0
                }
            }(),
            showRawInkStroke: showRawInk,
            showReferentHighlight: showHighlight,
            showAmbiguityOutlines: showAlts,
            whatIsSharedExpandedByDefault: false,
            technicalDetailsExpandedByDefault: false,
            sharingSummary: summary,
            preferredCardWidth: width,
            maxCardHeight: height,
            needsKeyFocus: (composing || phase == .ready || confirming || streaming) && isActive
        )
    }
}

public enum ComposerStage: String, Codable, Sendable, Equatable {
    case idle
    case marking
    case composing
    case confirmWrite
    case streaming
    case dismissed
}

public struct SharingSummaryLine: Equatable, Sendable {
    public var text: String
    public var isLink: Bool
    public var memoryCount: Int

    public init(text: String, isLink: Bool = false, memoryCount: Int = 0) {
        self.text = text
        self.isLink = isLink
        self.memoryCount = memoryCount
    }
}

/// Deterministic card origin in display points (AppKit bottom-left).
public enum ComposerPlacement {
    /// Hosted panel frame must fit preferred card metrics inside the safe/visible display rect.
    public static func hostSize(for presentation: ComposerPresentation) -> CGSize {
        let height: CGFloat = presentation.showShareConfirmation
            ? ConfirmShareLayoutContract.expandedHostHeight
            : presentation.maxCardHeight
        return CGSize(
            width: min(ConfirmShareLayoutContract.maxWidth, presentation.preferredCardWidth),
            height: height
        )
    }

    /// Clamp origin so the full card stays inside `safeBounds` (typically screen.visibleFrame in window space).
    public static func origin(
        markBounds: CGRect?,
        cardSize: CGSize,
        displayBounds: CGRect,
        margin: CGFloat = 16
    ) -> CGPoint {
        origin(
            markBounds: markBounds,
            cardSize: cardSize,
            displayBounds: displayBounds,
            safeBounds: displayBounds,
            margin: margin
        )
    }

    public static func origin(
        markBounds: CGRect?,
        cardSize: CGSize,
        displayBounds: CGRect,
        safeBounds: CGRect,
        margin: CGFloat = 16
    ) -> CGPoint {
        let clip = safeBounds.intersection(displayBounds).integral
        let bounds = clip.isNull || clip.isEmpty ? displayBounds : clip
        let size = CGSize(
            width: min(cardSize.width, max(120, bounds.width - margin * 2)),
            height: min(cardSize.height, max(80, bounds.height - margin * 2))
        )
        let anchor = markBounds ?? CGRect(
            x: bounds.midX - 40,
            y: bounds.midY - 40,
            width: 80,
            height: 80
        )

        var x = anchor.maxX + 12
        var y = anchor.midY - size.height / 2

        if x + size.width + margin > bounds.maxX {
            x = anchor.minX - 12 - size.width
        }
        if x < bounds.minX + margin {
            x = bounds.minX + margin
        }
        if x + size.width + margin > bounds.maxX {
            x = bounds.maxX - margin - size.width
        }

        if y < bounds.minY + margin {
            y = bounds.minY + margin
        }
        if y + size.height + margin > bounds.maxY {
            y = bounds.maxY - margin - size.height
        }

        let card = CGRect(origin: CGPoint(x: x, y: y), size: size)
        if let markBounds, card.intersects(markBounds.insetBy(dx: -4, dy: -4)) {
            y = max(bounds.minY + margin, min(anchor.minY - 12 - size.height, bounds.maxY - margin - size.height))
        }

        return CGPoint(x: x, y: y)
    }
}

public enum GuidedCopy {
    public static let headline = "Mark anything. Ask. Send."
    public static let explanation = "Circle something on screen, type a question, choose an agent, then send."
    public static let primaryAction = "Get started"
    public static let shortcutHint = "⌃⇧Space anytime"
    public static let sendLabel = "Send"
    public static let stopLabel = "Stop"
    public static let whatIsShared = "What is shared"
    public static let confirmShareTitle = "Confirm what will be shared"
    public static let menuMarkAsk = "Mark & Ask"
    public static let onboardingFooter = "After this, SpatialLoop stays in the menu bar."

    public static func sharedLink(selectionLabel: String, memoryCount: Int) -> String {
        let memories = max(memoryCount, 0)
        let noun = memories == 1 ? "memory" : "memories"
        return "Shared: \(selectionLabel) + \(memories) \(noun)"
    }
}
