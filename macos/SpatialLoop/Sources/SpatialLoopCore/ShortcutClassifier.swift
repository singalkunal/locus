import Foundation

/// Distinguishes tap (latch draw/type) from hold (push-to-talk) without recording key contents.
public struct ShortcutClassifier: Sendable {
    public var holdThreshold: TimeInterval
    public var movementSlopPoints: Double

    public init(holdThreshold: TimeInterval = 0.22, movementSlopPoints: Double = 4) {
        self.holdThreshold = holdThreshold
        self.movementSlopPoints = movementSlopPoints
    }

    public enum Outcome: Equatable, Sendable {
        case tap
        case hold
        case cancelled
    }

    public func classify(
        downAt: Date,
        upAt: Date,
        pointerTravelPoints: Double,
        cancelled: Bool = false
    ) -> Outcome {
        if cancelled { return .cancelled }
        let duration = upAt.timeIntervalSince(downAt)
        if duration >= holdThreshold || pointerTravelPoints > movementSlopPoints {
            return .hold
        }
        return .tap
    }

    /// While the key is still down, decide whether hold mode has already engaged.
    public func shouldEngageHold(downAt: Date, now: Date, pointerTravelPoints: Double) -> Bool {
        now.timeIntervalSince(downAt) >= holdThreshold || pointerTravelPoints > movementSlopPoints
    }
}
