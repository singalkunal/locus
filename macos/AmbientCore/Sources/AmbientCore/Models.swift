import CryptoKit
import Foundation

public enum AmbientCoreError: Error, Equatable, Sendable {
    case invalidTimestamp
    case invalidSourceIdentity
    case payloadUnavailable
    case payloadIntegrityMismatch
    case noEligibleCaptureSources
    case noDisplayAvailable
    case liveCaptureUnavailable
}

public enum AmbientHash {
    public static func sha256(_ data: Data) -> String {
        "sha256:" + SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
    }

    public static func stableToken(_ value: String, length: Int = 24) -> String {
        let digest = SHA256.hash(data: Data(value.utf8))
            .map { String(format: "%02x", $0) }
            .joined()
        return String(digest.prefix(max(1, length)))
    }
}

public struct CaptureInstant: Codable, Equatable, Comparable, Sendable {
    public let wallTime: Date
    public let monotonicNanoseconds: UInt64
    public let sequence: UInt64

    public init(wallTime: Date, monotonicNanoseconds: UInt64, sequence: UInt64) {
        self.wallTime = wallTime
        self.monotonicNanoseconds = monotonicNanoseconds
        self.sequence = sequence
    }

    public static func < (lhs: CaptureInstant, rhs: CaptureInstant) -> Bool {
        if lhs.monotonicNanoseconds == rhs.monotonicNanoseconds {
            return lhs.sequence < rhs.sequence
        }
        return lhs.monotonicNanoseconds < rhs.monotonicNanoseconds
    }

    public var iso8601: String {
        wallTime.formatted(
            .iso8601
                .year().month().day()
                .time(includingFractionalSeconds: true)
                .timeZone(separator: .colon)
        )
    }
}

public enum SourceSurface: String, Codable, Equatable, Sendable {
    case ordinary
    case lockScreen
    case loginScreen
    case unknown
}

public struct ApplicationIdentity: Codable, Equatable, Hashable, Sendable {
    public let bundleIdentifier: String
    public let processIdentifier: Int32

    public init(bundleIdentifier: String, processIdentifier: Int32) {
        self.bundleIdentifier = bundleIdentifier
        self.processIdentifier = processIdentifier
    }
}

public struct WindowIdentity: Codable, Equatable, Hashable, Sendable {
    public let windowIdentifier: UInt32
    public let ownerProcessIdentifier: Int32

    public init(windowIdentifier: UInt32, ownerProcessIdentifier: Int32) {
        self.windowIdentifier = windowIdentifier
        self.ownerProcessIdentifier = ownerProcessIdentifier
    }
}

public struct DocumentIdentity: Codable, Equatable, Hashable, Sendable {
    /// An owned opaque reference. Callers must not put a title, path, or URL in metrics.
    public let stableReference: String

    public init(stableReference: String) {
        self.stableReference = stableReference
    }
}

public struct SourceIdentity: Codable, Equatable, Hashable, Sendable {
    public let application: ApplicationIdentity?
    public let window: WindowIdentity?
    public let document: DocumentIdentity?
    public let displayIdentifier: UInt32?
    public let surface: SourceSurface

    public init(
        application: ApplicationIdentity?,
        window: WindowIdentity?,
        document: DocumentIdentity? = nil,
        displayIdentifier: UInt32? = nil,
        surface: SourceSurface
    ) {
        self.application = application
        self.window = window
        self.document = document
        self.displayIdentifier = displayIdentifier
        self.surface = surface
    }

    public static func unknown(displayIdentifier: UInt32? = nil) -> SourceIdentity {
        SourceIdentity(
            application: nil,
            window: nil,
            displayIdentifier: displayIdentifier,
            surface: .unknown
        )
    }

    /// A frame identity is complete only when an ordinary app and one of its windows are known.
    public var isCompleteFrameIdentity: Bool {
        guard surface == .ordinary,
              let application,
              let window,
              !application.bundleIdentifier.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              application.processIdentifier > 0,
              window.windowIdentifier > 0,
              window.ownerProcessIdentifier == application.processIdentifier
        else {
            return false
        }
        return true
    }

    public var sourceReference: String {
        guard let application else {
            return "locus:source:unknown"
        }
        let canonical = [
            application.bundleIdentifier.lowercased(),
            String(application.processIdentifier),
            window.map { String($0.windowIdentifier) } ?? "window-unknown",
            document?.stableReference ?? "document-unknown",
            displayIdentifier.map(String.init) ?? "display-unknown",
            surface.rawValue,
        ].joined(separator: "|")
        return "locus:source:\(AmbientHash.stableToken(canonical))"
    }
}

public enum CaptureEligibility: String, Codable, Equatable, Sendable {
    case neverCapture
    case temporaryRecall
    case durableEligible
}

public enum CaptureVerdict: String, Codable, Equatable, Sendable {
    case admitted
    case redacted
    case excluded
}

/// Field-for-field DTO for contracts/v1/capture_policy_decision.schema.json.
public struct CapturePolicyDecisionV1: Codable, Equatable, Sendable {
    public let decisionID: String
    public let policyRevision: Int
    public let sourceRef: String
    public let verdict: CaptureVerdict
    public let ruleID: String
    public let releasedDataClasses: [String]

    public init(
        decisionID: String,
        policyRevision: Int,
        sourceRef: String,
        verdict: CaptureVerdict,
        ruleID: String,
        releasedDataClasses: [String]
    ) {
        self.decisionID = decisionID
        self.policyRevision = policyRevision
        self.sourceRef = sourceRef
        self.verdict = verdict
        self.ruleID = ruleID
        self.releasedDataClasses = releasedDataClasses
    }

    enum CodingKeys: String, CodingKey {
        case decisionID = "decision_id"
        case policyRevision = "policy_revision"
        case sourceRef = "source_ref"
        case verdict
        case ruleID = "rule_id"
        case releasedDataClasses = "released_data_classes"
    }
}

public struct EvaluatedCapturePolicy: Equatable, Sendable {
    public let decision: CapturePolicyDecisionV1
    public let eligibility: CaptureEligibility

    public var isAdmitted: Bool {
        decision.verdict == .admitted && eligibility != .neverCapture
    }
}

public enum WorkspaceTransitionKind: String, Codable, Equatable, Sendable {
    case applicationActivated
    case windowChanged
    case documentChanged
    case focusChanged
    case screenLocked
    case screenUnlocked
}

public struct WorkspaceTransition: Codable, Equatable, Sendable {
    public let transitionID: String
    public let kind: WorkspaceTransitionKind
    public let previousSource: SourceIdentity?
    public let source: SourceIdentity
    public let instant: CaptureInstant

    public init(
        transitionID: String,
        kind: WorkspaceTransitionKind,
        previousSource: SourceIdentity?,
        source: SourceIdentity,
        instant: CaptureInstant
    ) {
        self.transitionID = transitionID
        self.kind = kind
        self.previousSource = previousSource
        self.source = source
        self.instant = instant
    }
}

public struct FrameFingerprint: Codable, Equatable, Sendable {
    public let exactDigest: String
    public let luminanceSamples: [UInt8]

    public init(exactDigest: String, luminanceSamples: [UInt8]) {
        self.exactDigest = exactDigest
        self.luminanceSamples = luminanceSamples
    }

    public static func synthetic(content: Data, sampleCount: Int = 64) -> FrameFingerprint {
        guard !content.isEmpty else {
            return FrameFingerprint(exactDigest: AmbientHash.sha256(content), luminanceSamples: [0])
        }
        let count = max(1, min(sampleCount, content.count))
        let stride = max(1, content.count / count)
        var samples: [UInt8] = []
        samples.reserveCapacity(count)
        var index = 0
        while samples.count < count, index < content.count {
            samples.append(content[index])
            index += stride
        }
        return FrameFingerprint(exactDigest: AmbientHash.sha256(content), luminanceSamples: samples)
    }

    public func normalizedDistance(to other: FrameFingerprint) -> Double? {
        guard !luminanceSamples.isEmpty,
              luminanceSamples.count == other.luminanceSamples.count
        else {
            return nil
        }
        let total = zip(luminanceSamples, other.luminanceSamples).reduce(0.0) { partial, values in
            partial + Double(abs(Int(values.0) - Int(values.1)))
        }
        return total / (Double(luminanceSamples.count) * 255.0)
    }
}

public enum MechanicalNoiseHint: String, Codable, Equatable, Sendable {
    case none
    case cursorOnly
    case animation
    case scrollIntermediate
    case scrollSettled
    case loadingState

    public var isCoalescible: Bool {
        switch self {
        case .cursorOnly, .animation, .scrollIntermediate, .loadingState:
            return true
        case .none, .scrollSettled:
            return false
        }
    }
}

public enum FrameMimeType: String, Codable, Equatable, Sendable {
    case imagePNG = "image/png"
    case textPlain = "text/plain"
}

public struct FramePayload: @unchecked Sendable {
    public let declaredByteCount: Int
    public let mimeType: FrameMimeType
    public let expectedContentHash: String?
    private let materializer: @Sendable () throws -> Data

    public init(
        declaredByteCount: Int,
        mimeType: FrameMimeType = .imagePNG,
        expectedContentHash: String? = nil,
        materializer: @escaping @Sendable () throws -> Data
    ) {
        self.declaredByteCount = max(0, declaredByteCount)
        self.mimeType = mimeType
        self.expectedContentHash = expectedContentHash
        self.materializer = materializer
    }

    public init(data: Data, mimeType: FrameMimeType = .imagePNG) {
        self.init(
            declaredByteCount: data.count,
            mimeType: mimeType,
            expectedContentHash: AmbientHash.sha256(data)
        ) { data }
    }

    public func materialize() throws -> Data {
        try materializer()
    }
}

public struct FrameCandidate: Sendable {
    public let candidateID: String
    public let source: SourceIdentity
    public let instant: CaptureInstant
    public let workspaceTransition: WorkspaceTransition?
    public let fingerprint: FrameFingerprint
    public let noiseHint: MechanicalNoiseHint
    public let payload: FramePayload
    public let interactionID: String

    public init(
        candidateID: String,
        source: SourceIdentity,
        instant: CaptureInstant,
        workspaceTransition: WorkspaceTransition? = nil,
        fingerprint: FrameFingerprint,
        noiseHint: MechanicalNoiseHint = .none,
        payload: FramePayload,
        interactionID: String = "locus:interaction:ambient"
    ) {
        self.candidateID = candidateID
        self.source = source
        self.instant = instant
        self.workspaceTransition = workspaceTransition
        self.fingerprint = fingerprint
        self.noiseHint = noiseHint
        self.payload = payload
        self.interactionID = interactionID
    }
}

/// Field-for-field DTO for the SourceLocator embedded in v1 workspace/checkpoint contracts.
public struct SourceLocatorV1: Codable, Equatable, Sendable {
    public let sourceRef: String
    public let application: String
    public let document: String
    public let locator: String
    public let occurredAt: String

    enum CodingKeys: String, CodingKey {
        case sourceRef = "source_ref"
        case application
        case document
        case locator
        case occurredAt = "occurred_at"
    }
}

/// Field-for-field DTO for contracts/v1/visual_checkpoint.schema.json.
public struct VisualCheckpointV1: Codable, Equatable, Sendable {
    public let checkpointID: String
    public let interactionID: String
    public let source: SourceLocatorV1
    public let content: String
    public let mimeType: FrameMimeType
    public let contentHash: String

    enum CodingKeys: String, CodingKey {
        case checkpointID = "checkpoint_id"
        case interactionID = "interaction_id"
        case source
        case content
        case mimeType = "mime_type"
        case contentHash = "content_hash"
    }
}

public enum AcceptedChangeReason: String, Codable, Equatable, Sendable {
    case initial
    case sourceBoundary
    case visualChange
    case boundedRepresentative
    case scrollSettled
}

public struct ContentFreeFrameMetadata: Codable, Equatable, Sendable {
    public let candidateID: String
    public let checkpointID: String
    public let sourceRef: String
    public let instant: CaptureInstant
    public let changeReason: AcceptedChangeReason
    public let policyDecisionID: String

    public init(
        candidateID: String,
        checkpointID: String,
        sourceRef: String,
        instant: CaptureInstant,
        changeReason: AcceptedChangeReason,
        policyDecisionID: String
    ) {
        self.candidateID = candidateID
        self.checkpointID = checkpointID
        self.sourceRef = sourceRef
        self.instant = instant
        self.changeReason = changeReason
        self.policyDecisionID = policyDecisionID
    }
}

public struct FrameEmission: Sendable {
    public let metadata: ContentFreeFrameMetadata
    public let checkpoint: VisualCheckpointV1?

    public init(metadata: ContentFreeFrameMetadata, checkpoint: VisualCheckpointV1?) {
        self.metadata = metadata
        self.checkpoint = checkpoint
    }
}
