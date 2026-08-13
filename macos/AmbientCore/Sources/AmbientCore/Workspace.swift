import AppKit
import ApplicationServices
import Foundation

public protocol CaptureClock: Sendable {
    func now() -> CaptureInstant
}

public final class SystemCaptureClock: CaptureClock, @unchecked Sendable {
    private let lock = NSLock()
    private var sequence: UInt64 = 0

    public init() {}

    public func now() -> CaptureInstant {
        lock.lock()
        defer { lock.unlock() }
        sequence &+= 1
        return CaptureInstant(
            wallTime: Date(),
            monotonicNanoseconds: DispatchTime.now().uptimeNanoseconds,
            sequence: sequence
        )
    }
}

public final class DeterministicCaptureClock: CaptureClock, @unchecked Sendable {
    private let lock = NSLock()
    private let startWallTime: Date
    private let startMonotonicNanoseconds: UInt64
    private let stepNanoseconds: UInt64
    private var nextSequence: UInt64 = 0

    public init(
        startWallTime: Date,
        startMonotonicNanoseconds: UInt64 = 1_000_000_000,
        stepNanoseconds: UInt64 = 500_000_000
    ) {
        self.startWallTime = startWallTime
        self.startMonotonicNanoseconds = startMonotonicNanoseconds
        self.stepNanoseconds = stepNanoseconds
    }

    public func now() -> CaptureInstant {
        lock.lock()
        defer { lock.unlock() }
        let sequence = nextSequence
        nextSequence &+= 1
        let offset = sequence &* stepNanoseconds
        return CaptureInstant(
            wallTime: startWallTime.addingTimeInterval(Double(offset) / 1_000_000_000.0),
            monotonicNanoseconds: startMonotonicNanoseconds &+ offset,
            sequence: sequence
        )
    }
}

public actor WorkspaceStateAligner {
    private let maximumTransitions: Int
    private var transitions: [WorkspaceTransition] = []

    public init(maximumTransitions: Int = 64) {
        self.maximumTransitions = max(1, maximumTransitions)
    }

    /// Returns false for a transition that would break monotonic/sequence ordering.
    @discardableResult
    public func record(_ transition: WorkspaceTransition) -> Bool {
        if let last = transitions.last, transition.instant <= last.instant {
            return false
        }
        transitions.append(transition)
        if transitions.count > maximumTransitions {
            transitions.removeFirst(transitions.count - maximumTransitions)
        }
        return true
    }

    public func source(alignedTo frameInstant: CaptureInstant) -> SourceIdentity? {
        transitions.last(where: { $0.instant <= frameInstant })?.source
    }

    public func transition(alignedTo frameInstant: CaptureInstant) -> WorkspaceTransition? {
        transitions.last(where: { $0.instant <= frameInstant })
    }

    public func orderedTransitions() -> [WorkspaceTransition] {
        transitions
    }
}

public enum AccessibilityCapability: String, Codable, Equatable, Sendable {
    case trusted
    case notTrusted
}

public protocol AccessibilityCapabilityProbing: Sendable {
    /// Ambient capture probes current capability without prompting. Onboarding owns permission UI.
    func capability() -> AccessibilityCapability
}

public struct SystemAccessibilityCapabilityProbe: AccessibilityCapabilityProbing, Sendable {
    public init() {}

    public func capability() -> AccessibilityCapability {
        let options = [kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: false] as CFDictionary
        return AXIsProcessTrustedWithOptions(options) ? .trusted : .notTrusted
    }
}

public protocol ActiveApplicationMetadataProviding: Sendable {
    func activeApplication() -> ApplicationIdentity?
}

public struct NSWorkspaceActiveApplicationProvider: ActiveApplicationMetadataProviding, Sendable {
    public init() {}

    public func activeApplication() -> ApplicationIdentity? {
        guard let application = NSWorkspace.shared.frontmostApplication,
              let bundleIdentifier = application.bundleIdentifier,
              !bundleIdentifier.isEmpty
        else {
            return nil
        }
        return ApplicationIdentity(
            bundleIdentifier: bundleIdentifier,
            processIdentifier: application.processIdentifier
        )
    }
}

public protocol ActiveWindowMetadataProviding: Sendable {
    func activeWindowIdentifier(for processIdentifier: Int32) -> UInt32?
}

/// Reads only content-free CoreGraphics window number/owner/layer metadata. It never reads titles.
public struct CoreGraphicsActiveWindowProvider: ActiveWindowMetadataProviding, Sendable {
    public init() {}

    public func activeWindowIdentifier(for processIdentifier: Int32) -> UInt32? {
        guard let entries = CGWindowListCopyWindowInfo(
            [.optionOnScreenOnly, .excludeDesktopElements],
            kCGNullWindowID
        ) as? [[String: Any]] else {
            return nil
        }
        for entry in entries {
            guard let ownerPID = entry[kCGWindowOwnerPID as String] as? NSNumber,
                  ownerPID.int32Value == processIdentifier,
                  let layer = entry[kCGWindowLayer as String] as? NSNumber,
                  layer.intValue == 0,
                  let windowID = entry[kCGWindowNumber as String] as? NSNumber
            else {
                continue
            }
            return windowID.uint32Value
        }
        return nil
    }
}
