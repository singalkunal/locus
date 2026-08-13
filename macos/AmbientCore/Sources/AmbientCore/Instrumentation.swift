import Foundation
import os

public struct CaptureMetricsSnapshot: Equatable, Sendable {
    public let candidateFrames: UInt64
    public let processedFrames: UInt64
    public let acceptedFrames: UInt64
    public let sinkEmissions: UInt64
    public let emittedContentBytes: UInt64
    public let queueHighWatermark: Int
    public let drops: [FrameDropReason: UInt64]
    public let processingLatencyNanosecondsTotal: UInt64
    public let processingLatencyNanosecondsMaximum: UInt64
    public let firstCandidateMonotonicNanoseconds: UInt64?
    public let lastCandidateMonotonicNanoseconds: UInt64?

    public init(
        candidateFrames: UInt64,
        processedFrames: UInt64,
        acceptedFrames: UInt64,
        sinkEmissions: UInt64,
        emittedContentBytes: UInt64,
        queueHighWatermark: Int,
        drops: [FrameDropReason: UInt64],
        processingLatencyNanosecondsTotal: UInt64,
        processingLatencyNanosecondsMaximum: UInt64,
        firstCandidateMonotonicNanoseconds: UInt64?,
        lastCandidateMonotonicNanoseconds: UInt64?
    ) {
        self.candidateFrames = candidateFrames
        self.processedFrames = processedFrames
        self.acceptedFrames = acceptedFrames
        self.sinkEmissions = sinkEmissions
        self.emittedContentBytes = emittedContentBytes
        self.queueHighWatermark = queueHighWatermark
        self.drops = drops
        self.processingLatencyNanosecondsTotal = processingLatencyNanosecondsTotal
        self.processingLatencyNanosecondsMaximum = processingLatencyNanosecondsMaximum
        self.firstCandidateMonotonicNanoseconds = firstCandidateMonotonicNanoseconds
        self.lastCandidateMonotonicNanoseconds = lastCandidateMonotonicNanoseconds
    }

    public func dropCount(_ reason: FrameDropReason) -> UInt64 {
        drops[reason, default: 0]
    }

    public var averageProcessingLatencyNanoseconds: UInt64 {
        guard processedFrames > 0 else { return 0 }
        return processingLatencyNanosecondsTotal / processedFrames
    }

    public var observedDurationNanoseconds: UInt64 {
        guard let firstCandidateMonotonicNanoseconds,
              let lastCandidateMonotonicNanoseconds,
              lastCandidateMonotonicNanoseconds >= firstCandidateMonotonicNanoseconds
        else {
            return 0
        }
        return lastCandidateMonotonicNanoseconds - firstCandidateMonotonicNanoseconds
    }

    public var candidateFramesPerSecond: Double {
        guard observedDurationNanoseconds > 0 else { return 0 }
        return Double(candidateFrames) / (Double(observedDurationNanoseconds) / 1_000_000_000.0)
    }

    public var contentFreeSummary: String {
        let dropSummary = FrameDropReason.allCases
            .compactMap { reason -> String? in
                let count = dropCount(reason)
                return count == 0 ? nil : "\(reason.rawValue)=\(count)"
            }
            .joined(separator: ",")
        return [
            "candidates=\(candidateFrames)",
            "processed=\(processedFrames)",
            "accepted=\(acceptedFrames)",
            "sink_emissions=\(sinkEmissions)",
            "content_bytes=\(emittedContentBytes)",
            "queue_high_watermark=\(queueHighWatermark)",
            "avg_processing_ns=\(averageProcessingLatencyNanoseconds)",
            "max_processing_ns=\(processingLatencyNanosecondsMaximum)",
            "candidate_fps=\(String(format: "%.3f", candidateFramesPerSecond))",
            "drops=[\(dropSummary)]",
        ].joined(separator: " ")
    }
}

struct CaptureMetricsAccumulator: Sendable {
    var candidateFrames: UInt64 = 0
    var processedFrames: UInt64 = 0
    var acceptedFrames: UInt64 = 0
    var sinkEmissions: UInt64 = 0
    var emittedContentBytes: UInt64 = 0
    var queueHighWatermark: Int = 0
    var drops: [FrameDropReason: UInt64] = [:]
    var processingLatencyNanosecondsTotal: UInt64 = 0
    var processingLatencyNanosecondsMaximum: UInt64 = 0
    var firstCandidateMonotonicNanoseconds: UInt64?
    var lastCandidateMonotonicNanoseconds: UInt64?

    mutating func sawCandidate(_ instant: CaptureInstant) {
        candidateFrames += 1
        firstCandidateMonotonicNanoseconds = min(
            firstCandidateMonotonicNanoseconds ?? instant.monotonicNanoseconds,
            instant.monotonicNanoseconds
        )
        lastCandidateMonotonicNanoseconds = max(
            lastCandidateMonotonicNanoseconds ?? instant.monotonicNanoseconds,
            instant.monotonicNanoseconds
        )
    }

    mutating func dropped(_ reason: FrameDropReason, count: UInt64 = 1) {
        drops[reason, default: 0] += count
    }

    mutating func recordedLatency(_ nanoseconds: UInt64) {
        processingLatencyNanosecondsTotal &+= nanoseconds
        processingLatencyNanosecondsMaximum = max(processingLatencyNanosecondsMaximum, nanoseconds)
    }

    func snapshot() -> CaptureMetricsSnapshot {
        CaptureMetricsSnapshot(
            candidateFrames: candidateFrames,
            processedFrames: processedFrames,
            acceptedFrames: acceptedFrames,
            sinkEmissions: sinkEmissions,
            emittedContentBytes: emittedContentBytes,
            queueHighWatermark: queueHighWatermark,
            drops: drops,
            processingLatencyNanosecondsTotal: processingLatencyNanosecondsTotal,
            processingLatencyNanosecondsMaximum: processingLatencyNanosecondsMaximum,
            firstCandidateMonotonicNanoseconds: firstCandidateMonotonicNanoseconds,
            lastCandidateMonotonicNanoseconds: lastCandidateMonotonicNanoseconds
        )
    }
}

public final class CaptureInstrumentation: @unchecked Sendable {
    private let signposter: OSSignposter

    public init(subsystem: String = "local.locus.ambient", category: String = "capture") {
        signposter = OSSignposter(subsystem: subsystem, category: category)
    }

    func beginCandidateProcessing() -> OSSignpostIntervalState {
        signposter.beginInterval("candidate_processing")
    }

    func endCandidateProcessing(_ state: OSSignpostIntervalState) {
        signposter.endInterval("candidate_processing", state)
    }

    func emitDrop() {
        signposter.emitEvent("frame_dropped")
    }

    func emitSinkEmission() {
        signposter.emitEvent("sink_emission")
    }

    func emitCancellation() {
        signposter.emitEvent("pipeline_cancelled")
    }
}
