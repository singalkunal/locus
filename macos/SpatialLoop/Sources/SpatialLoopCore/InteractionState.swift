import Foundation

/// Explicit Attention Session interaction states for the spatial shell (A1/A3/A4).
/// Maps to architecture.md: ARMED → ATTENDING → RESOLVING → READY → DISPATCHED,
/// plus Escape → dismissed and recoverable error.
public enum InteractionPhase: String, Codable, Sendable, CaseIterable, Equatable {
    case idle
    case armed
    case attending
    case resolving
    case ready
    case dispatched
    case dismissed
    case error
}

public enum InteractionMode: String, Codable, Sendable, Equatable {
    /// Hold-to-talk style; release dispatches. Microphone is a visible silent mock only.
    case holdToTalk
    /// Tap latches draw/type; Return dispatches.
    case latchedDrawType
}

public enum InteractionEvent: Equatable, Sendable {
    case shortcutDown(at: Date)
    case shortcutUp(at: Date)
    case firstMark
    case instructionReady
    case resolveStarted
    case resolveFinished(ambiguous: Bool)
    case selectCandidate(index: Int)
    case markStale
    case returnKey
    case escape
    case dispatchStarted
    case dispatchFinished
    case previewDenied
    case failure(message: String)
    case reset
}

public struct InteractionSnapshot: Equatable, Sendable {
    public var phase: InteractionPhase
    public var mode: InteractionMode?
    public var selectedCandidateIndex: Int
    public var isStale: Bool
    public var lastError: String?
    public var markCount: Int
    public var actionPreviewVisible: Bool
    public var actionApproved: Bool
    public var disclosureConfirmed: Bool

    public static let initial = InteractionSnapshot(
        phase: .idle,
        mode: nil,
        selectedCandidateIndex: 0,
        isStale: false,
        lastError: nil,
        markCount: 0,
        actionPreviewVisible: false,
        actionApproved: false,
        disclosureConfirmed: false
    )
}

/// Pure state machine for the spatial Attention Session shell.
public struct InteractionStateMachine: Sendable {
    public private(set) var snapshot: InteractionSnapshot

    public init(snapshot: InteractionSnapshot = .initial) {
        self.snapshot = snapshot
    }

    @discardableResult
    public mutating func send(_ event: InteractionEvent) -> InteractionSnapshot {
        switch event {
        case .shortcutDown:
            guard snapshot.phase == .idle || snapshot.phase == .dismissed || snapshot.phase == .dispatched else {
                return snapshot
            }
            snapshot = InteractionSnapshot(
                phase: .armed,
                mode: nil,
                selectedCandidateIndex: 0,
                isStale: false,
                lastError: nil,
                markCount: 0,
                actionPreviewVisible: false,
                actionApproved: false,
                disclosureConfirmed: false
            )

        case .shortcutUp(let at):
            _ = at
            if snapshot.phase == .armed, snapshot.mode == nil {
                // Classifier decides tap vs hold externally before/alongside this event.
                // If still armed with no mode, treat as aborted arming.
                snapshot.phase = .dismissed
                snapshot.mode = nil
            }
            // Hold/tap release no longer auto-dispatches; session enforces destination + disclosure.

        case .firstMark:
            if snapshot.phase == .armed || snapshot.phase == .attending {
                snapshot.phase = .attending
                snapshot.markCount += 1
            }

        case .instructionReady:
            if snapshot.phase == .attending || snapshot.phase == .armed {
                snapshot.phase = .attending
            }

        case .resolveStarted:
            if snapshot.phase == .attending {
                snapshot.phase = .resolving
            }

        case .resolveFinished(let ambiguous):
            if snapshot.phase == .resolving || snapshot.phase == .attending {
                snapshot.phase = .ready
                if !ambiguous {
                    snapshot.selectedCandidateIndex = 0
                }
            }

        case .selectCandidate(let index):
            guard snapshot.phase == .ready || snapshot.phase == .resolving else { break }
            snapshot.selectedCandidateIndex = max(0, index)
            snapshot.isStale = false

        case .markStale:
            if snapshot.phase == .ready || snapshot.phase == .resolving || snapshot.phase == .attending {
                snapshot.isStale = true
            }

        case .returnKey:
            // Return requests dispatch; session controller enforces destination/disclosure gates.
            if snapshot.mode == .latchedDrawType,
               snapshot.phase == .attending || snapshot.phase == .ready || snapshot.phase == .resolving {
                // Leave phase decision to controller after gate evaluation.
                break
            }

        case .escape:
            if snapshot.phase != .idle {
                snapshot.phase = .dismissed
                snapshot.mode = nil
                snapshot.actionPreviewVisible = false
                snapshot.actionApproved = false
                snapshot.disclosureConfirmed = false
            }

        case .dispatchStarted:
            beginDispatch()

        case .dispatchFinished:
            if snapshot.phase == .dispatched || snapshot.actionPreviewVisible {
                snapshot.phase = .dispatched
                snapshot.actionPreviewVisible = false
            }

        case .previewDenied:
            snapshot.actionApproved = false
            snapshot.actionPreviewVisible = false
            snapshot.disclosureConfirmed = false
            if snapshot.phase == .dispatched || snapshot.phase == .ready {
                snapshot.phase = .ready
            }

        case .failure(let message):
            snapshot.phase = .error
            snapshot.lastError = message
            snapshot.actionPreviewVisible = false
            snapshot.actionApproved = false
            snapshot.disclosureConfirmed = false

        case .reset:
            snapshot = .initial
        }
        return snapshot
    }

    public mutating func applyClassifiedMode(_ mode: InteractionMode) {
        guard snapshot.phase == .armed || snapshot.phase == .attending else { return }
        snapshot.mode = mode
        if mode == .latchedDrawType, snapshot.phase == .armed {
            // Latch stays armed until first mark / typing, then attending.
            snapshot.phase = .armed
        } else if mode == .holdToTalk {
            snapshot.phase = .attending
        }
    }

    public mutating func presentActionPreview() {
        guard snapshot.phase == .ready || snapshot.phase == .dispatched else { return }
        snapshot.actionPreviewVisible = true
        snapshot.actionApproved = false
    }

    public mutating func approveActionPreview() {
        guard snapshot.actionPreviewVisible else { return }
        snapshot.actionApproved = true
    }

    public mutating func setDisclosureConfirmed(_ confirmed: Bool) {
        snapshot.disclosureConfirmed = confirmed
    }

    private mutating func beginDispatch() {
        snapshot.phase = .dispatched
    }
}
