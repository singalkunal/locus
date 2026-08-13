import Foundation
import OSLog

/// OSSignposter markers for shortcut-to-first-paint and ink work.
/// Intervals are instrumentation only — no performance claims are asserted from these markers.
public enum SpatialSignpost {
    public static let subsystem = "local.locus.SpatialLoop"
    public static let category = "Interaction"

    public static let logger = Logger(subsystem: subsystem, category: category)
    public static let signposter = OSSignposter(logger: logger)

    public static func beginShortcutToFirstPaint() -> OSSignpostIntervalState {
        signposter.beginInterval("shortcut_to_first_paint", id: signposter.makeSignpostID())
    }

    public static func endShortcutToFirstPaint(_ state: OSSignpostIntervalState) {
        signposter.endInterval("shortcut_to_first_paint", state)
    }

    public static func beginInkWork() -> OSSignpostIntervalState {
        signposter.beginInterval("ink_work", id: signposter.makeSignpostID())
    }

    public static func endInkWork(_ state: OSSignpostIntervalState) {
        signposter.endInterval("ink_work", state)
    }
}
