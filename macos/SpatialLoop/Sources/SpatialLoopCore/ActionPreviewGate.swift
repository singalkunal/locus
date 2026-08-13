import Foundation

/// Gates write/destructive synthetic actions behind an explicit visible preview.
/// No action ever executes in this package; approval only unlocks a mock "would dispatch" flag.
public struct ActionPreviewGate: Sendable {
    public init() {}

    public struct Decision: Equatable, Sendable {
        public var mayProceed: Bool
        public var reason: String

        public init(mayProceed: Bool, reason: String) {
            self.mayProceed = mayProceed
            self.reason = reason
        }
    }

    public func evaluate(preview: ActionPreview?, approved: Bool) -> Decision {
        guard let preview else {
            return Decision(mayProceed: false, reason: "No action preview available.")
        }
        if preview.isWrite {
            if approved {
                return Decision(
                    mayProceed: true,
                    reason: "Write preview approved; execution remains disabled in SpatialLoop demo."
                )
            }
            return Decision(
                mayProceed: false,
                reason: "Write/destructive actions require visible target/action preview approval."
            )
        }
        return Decision(mayProceed: true, reason: "Read-only request; preview is informational.")
    }
}
