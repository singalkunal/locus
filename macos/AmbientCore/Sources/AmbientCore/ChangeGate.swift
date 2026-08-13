import Foundation

public enum FrameDropReason: String, Codable, CaseIterable, Equatable, Hashable, Sendable {
    case unknownSource
    case policyExcluded
    case locusSelfExcluded
    case exactDuplicate
    case nearDuplicate
    case throttled
    case coalescedNoise
    case outOfOrder
    case backpressure
    case cancelled
    case notRunning
    case integrityMismatch
    case sinkFailure
    case incompleteFrame
}

public enum FrameChangeDecision: Equatable, Sendable {
    case accept(AcceptedChangeReason)
    case drop(FrameDropReason)
}

public struct ChangeGateConfiguration: Equatable, Sendable {
    public let minimumFrameIntervalNanoseconds: UInt64
    public let nearDuplicateThreshold: Double
    public let maximumNearDuplicateSuppressionNanoseconds: UInt64
    public let noiseDistanceThreshold: Double
    public let maximumNoiseSuppressionNanoseconds: UInt64
    public let maximumTrackedSources: Int

    public init(
        minimumFrameIntervalNanoseconds: UInt64 = 250_000_000,
        nearDuplicateThreshold: Double = 0.015,
        maximumNearDuplicateSuppressionNanoseconds: UInt64 = 2_000_000_000,
        noiseDistanceThreshold: Double = 0.08,
        maximumNoiseSuppressionNanoseconds: UInt64 = 500_000_000,
        maximumTrackedSources: Int = 64
    ) {
        self.minimumFrameIntervalNanoseconds = minimumFrameIntervalNanoseconds
        self.nearDuplicateThreshold = max(0, min(1, nearDuplicateThreshold))
        self.maximumNearDuplicateSuppressionNanoseconds = maximumNearDuplicateSuppressionNanoseconds
        self.noiseDistanceThreshold = max(0, min(1, noiseDistanceThreshold))
        self.maximumNoiseSuppressionNanoseconds = maximumNoiseSuppressionNanoseconds
        self.maximumTrackedSources = max(1, maximumTrackedSources)
    }
}

public struct FrameChangeGate: Sendable {
    private struct AcceptedState: Sendable {
        let instant: CaptureInstant
        let fingerprint: FrameFingerprint
    }

    public let configuration: ChangeGateConfiguration
    private var lastProcessedInstant: CaptureInstant?
    private var lastAcceptedSourceRef: String?
    private var acceptedBySource: [String: AcceptedState] = [:]
    private var acceptedSourceOrder: [String] = []

    public init(configuration: ChangeGateConfiguration = ChangeGateConfiguration()) {
        self.configuration = configuration
    }

    public mutating func evaluate(_ candidate: FrameCandidate) -> FrameChangeDecision {
        if let lastProcessedInstant, candidate.instant <= lastProcessedInstant {
            return .drop(.outOfOrder)
        }
        lastProcessedInstant = candidate.instant

        let sourceRef = candidate.source.sourceReference
        guard let state = acceptedBySource[sourceRef] else {
            accept(candidate, sourceRef: sourceRef)
            return .accept(lastAcceptedSourceRef == nil ? .initial : .sourceBoundary)
        }

        if lastAcceptedSourceRef != sourceRef || candidate.workspaceTransition != nil {
            accept(candidate, sourceRef: sourceRef)
            return .accept(.sourceBoundary)
        }

        let elapsed = candidate.instant.monotonicNanoseconds &- state.instant.monotonicNanoseconds

        if candidate.fingerprint.exactDigest == state.fingerprint.exactDigest {
            return .drop(.exactDuplicate)
        }

        let distance = candidate.fingerprint.normalizedDistance(to: state.fingerprint)
        if let distance,
           distance <= configuration.nearDuplicateThreshold,
           elapsed <= configuration.maximumNearDuplicateSuppressionNanoseconds {
            return .drop(.nearDuplicate)
        }

        if candidate.noiseHint.isCoalescible,
           elapsed <= configuration.maximumNoiseSuppressionNanoseconds,
           distance.map({ $0 <= configuration.noiseDistanceThreshold }) ?? false {
            return .drop(.coalescedNoise)
        }

        if elapsed < configuration.minimumFrameIntervalNanoseconds {
            return .drop(.throttled)
        }

        let reason: AcceptedChangeReason
        if candidate.noiseHint == .scrollSettled {
            reason = .scrollSettled
        } else if distance.map({ $0 <= configuration.nearDuplicateThreshold }) == true {
            // A long near-identical run periodically emits a representative instead of suppressing
            // unique evidence forever.
            reason = .boundedRepresentative
        } else {
            reason = .visualChange
        }
        accept(candidate, sourceRef: sourceRef)
        return .accept(reason)
    }

    private mutating func accept(_ candidate: FrameCandidate, sourceRef: String) {
        acceptedSourceOrder.removeAll(where: { $0 == sourceRef })
        acceptedSourceOrder.append(sourceRef)
        if acceptedSourceOrder.count > configuration.maximumTrackedSources {
            let evictedSourceRef = acceptedSourceOrder.removeFirst()
            acceptedBySource.removeValue(forKey: evictedSourceRef)
        }
        acceptedBySource[sourceRef] = AcceptedState(
            instant: candidate.instant,
            fingerprint: candidate.fingerprint
        )
        lastAcceptedSourceRef = sourceRef
    }
}
