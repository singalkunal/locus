import Foundation

public enum SinkContentMode: Equatable, Sendable {
    case metadataOnly
    case visualCheckpoint
}

public protocol FrameSink: Sendable {
    var contentMode: SinkContentMode { get }
    func consume(_ emission: FrameEmission) async throws
}

public actor MetadataOnlyFrameSink: FrameSink {
    public nonisolated let contentMode: SinkContentMode = .metadataOnly
    private var storedMetadata: [ContentFreeFrameMetadata] = []

    public init() {}

    public func consume(_ emission: FrameEmission) async throws {
        precondition(emission.checkpoint == nil, "metadata-only sinks must not receive content")
        storedMetadata.append(emission.metadata)
    }

    public func metadata() -> [ContentFreeFrameMetadata] {
        storedMetadata
    }
}

public actor RecordingFrameSink: FrameSink {
    public nonisolated let contentMode: SinkContentMode
    private var storedEmissions: [FrameEmission] = []

    public init(contentMode: SinkContentMode = .visualCheckpoint) {
        self.contentMode = contentMode
    }

    public func consume(_ emission: FrameEmission) async throws {
        if contentMode == .metadataOnly {
            precondition(emission.checkpoint == nil, "metadata-only sinks must not receive content")
        }
        storedEmissions.append(emission)
    }

    public func emissions() -> [FrameEmission] {
        storedEmissions
    }

    public func decodedContentByteCount() -> Int {
        storedEmissions.reduce(0) { partial, emission in
            guard let checkpoint = emission.checkpoint else { return partial }
            switch checkpoint.mimeType {
            case .imagePNG:
                return partial + (Data(base64Encoded: checkpoint.content)?.count ?? 0)
            case .textPlain:
                return partial + checkpoint.content.utf8.count
            }
        }
    }
}

public struct AmbientPipelineConfiguration: Equatable, Sendable {
    public let maximumQueuedCandidates: Int
    public let changeGate: ChangeGateConfiguration

    public init(
        maximumQueuedCandidates: Int = 4,
        changeGate: ChangeGateConfiguration = ChangeGateConfiguration()
    ) {
        self.maximumQueuedCandidates = max(1, maximumQueuedCandidates)
        self.changeGate = changeGate
    }
}

public enum PipelineState: String, Equatable, Sendable {
    case idle
    case running
    case finishing
    case cancelled
    case stopped
}

public enum SubmissionResult: Equatable, Sendable {
    case enqueued
    case coalesced
    case excluded(ruleID: String)
    case dropped(FrameDropReason)
}

/// The sole serialized owner of capture policy, queueing, change state, metrics, and sink delivery.
public actor AmbientCapturePipeline {
    private let configuration: AmbientPipelineConfiguration
    private let sink: any FrameSink
    private let instrumentation: CaptureInstrumentation
    private var policy: CapturePolicy
    private var changeGate: FrameChangeGate
    private var state: PipelineState = .idle
    private var queue: [FrameCandidate] = []
    private var drainTask: Task<Void, Never>?
    private var metrics = CaptureMetricsAccumulator()

    public init(
        policy: CapturePolicy,
        sink: any FrameSink,
        configuration: AmbientPipelineConfiguration = AmbientPipelineConfiguration(),
        instrumentation: CaptureInstrumentation = CaptureInstrumentation()
    ) {
        self.policy = policy
        self.sink = sink
        self.configuration = configuration
        self.instrumentation = instrumentation
        self.changeGate = FrameChangeGate(configuration: configuration.changeGate)
    }

    public func start() {
        guard state == .idle else { return }
        state = .running
    }

    @discardableResult
    public func submit(_ candidate: FrameCandidate) -> SubmissionResult {
        metrics.sawCandidate(candidate.instant)
        guard state == .running else {
            let reason: FrameDropReason = state == .cancelled ? .cancelled : .notRunning
            recordDrop(reason)
            return .dropped(reason)
        }

        let policyResult = policy.evaluate(candidate.source)
        guard policyResult.isAdmitted else {
            let reason = dropReason(for: policyResult.decision.ruleID)
            recordDrop(reason)
            return .excluded(ruleID: policyResult.decision.ruleID)
        }

        // Coalesce only explicitly mechanical volatile updates from the same proven source. Source
        // boundaries and settled scrolls are never coalesced here.
        if candidate.noiseHint.isCoalescible,
           let last = queue.last,
           last.source.sourceReference == candidate.source.sourceReference,
           last.noiseHint == candidate.noiseHint,
           last.workspaceTransition == nil,
           candidate.workspaceTransition == nil {
            queue[queue.count - 1] = candidate
            recordDrop(.coalescedNoise)
            scheduleDrainIfNeeded()
            return .coalesced
        }

        if queue.count >= configuration.maximumQueuedCandidates {
            if candidate.workspaceTransition != nil,
               let volatileIndex = queue.firstIndex(where: { $0.workspaceTransition == nil }) {
                queue.remove(at: volatileIndex)
                recordDrop(.backpressure)
            } else {
                recordDrop(.backpressure)
                return .dropped(.backpressure)
            }
        }

        queue.append(candidate)
        metrics.queueHighWatermark = max(metrics.queueHighWatermark, queue.count)
        scheduleDrainIfNeeded()
        return .enqueued
    }

    /// A new revision rechecks every queued candidate before it can reach the sink.
    public func updatePolicy(_ newPolicy: CapturePolicy) {
        guard newPolicy.revision >= policy.revision else { return }
        policy = newPolicy
        var admitted: [FrameCandidate] = []
        admitted.reserveCapacity(queue.count)
        for candidate in queue {
            let evaluation = newPolicy.evaluate(candidate.source)
            if evaluation.isAdmitted {
                admitted.append(candidate)
            } else {
                recordDrop(dropReason(for: evaluation.decision.ruleID))
            }
        }
        queue = admitted
    }

    public func finish() async {
        if state == .idle {
            state = .stopped
            return
        }
        guard state == .running || state == .finishing else { return }
        state = .finishing
        scheduleDrainIfNeeded()
        await waitUntilIdle()
        if state == .finishing {
            state = .stopped
        }
    }

    public func cancel() {
        guard state == .running || state == .finishing else { return }
        state = .cancelled
        if !queue.isEmpty {
            recordDrop(.cancelled, count: UInt64(queue.count))
            queue.removeAll(keepingCapacity: false)
        }
        drainTask?.cancel()
        instrumentation.emitCancellation()
    }

    public func waitUntilIdle() async {
        while let task = drainTask {
            await task.value
        }
    }

    public func currentState() -> PipelineState {
        state
    }

    public func metricsSnapshot() -> CaptureMetricsSnapshot {
        metrics.snapshot()
    }

    /// Records a content-free source/adapter drop that occurs before a complete candidate exists.
    public func recordSourceDrop(_ reason: FrameDropReason) {
        recordDrop(reason)
    }

    private func scheduleDrainIfNeeded() {
        guard drainTask == nil, !queue.isEmpty, state == .running || state == .finishing else {
            if queue.isEmpty, state == .finishing {
                state = .stopped
            }
            return
        }
        drainTask = Task { [weak self] in
            await self?.drainQueue()
        }
    }

    private func drainQueue() async {
        while !Task.isCancelled {
            guard state == .running || state == .finishing, !queue.isEmpty else { break }
            let candidate = queue.removeFirst()
            await process(candidate)
        }
        drainTask = nil
        if state == .finishing, queue.isEmpty {
            state = .stopped
        } else if (state == .running || state == .finishing), !queue.isEmpty {
            scheduleDrainIfNeeded()
        }
    }

    private func process(_ candidate: FrameCandidate) async {
        metrics.processedFrames += 1
        let signpostState = instrumentation.beginCandidateProcessing()
        let processingStart = DispatchTime.now().uptimeNanoseconds
        defer {
            let elapsed = DispatchTime.now().uptimeNanoseconds &- processingStart
            metrics.recordedLatency(elapsed)
            instrumentation.endCandidateProcessing(signpostState)
        }

        guard !Task.isCancelled, (state == .running || state == .finishing) else {
            recordDrop(.cancelled)
            return
        }

        // This second policy check closes the policy-revision race between queueing and publication.
        let policyResult = policy.evaluate(candidate.source)
        guard policyResult.isAdmitted else {
            recordDrop(dropReason(for: policyResult.decision.ruleID))
            return
        }

        let decision = changeGate.evaluate(candidate)
        guard case let .accept(changeReason) = decision else {
            if case let .drop(reason) = decision {
                recordDrop(reason)
            }
            return
        }

        let checkpointID = "locus:checkpoint:\(AmbientHash.stableToken(candidate.candidateID))"
        let metadata = ContentFreeFrameMetadata(
            candidateID: candidate.candidateID,
            checkpointID: checkpointID,
            sourceRef: candidate.source.sourceReference,
            instant: candidate.instant,
            changeReason: changeReason,
            policyDecisionID: policyResult.decision.decisionID
        )

        var checkpoint: VisualCheckpointV1?
        var emittedByteCount = 0
        if sink.contentMode == .visualCheckpoint {
            do {
                let content = try candidate.payload.materialize()
                let contentHash = AmbientHash.sha256(content)
                if let expectedContentHash = candidate.payload.expectedContentHash,
                   contentHash != expectedContentHash {
                    recordDrop(.integrityMismatch)
                    return
                }
                emittedByteCount = content.count
                checkpoint = makeVisualCheckpoint(
                    candidate: candidate,
                    checkpointID: checkpointID,
                    content: content,
                    contentHash: contentHash
                )
            } catch {
                recordDrop(.integrityMismatch)
                return
            }
        }

        guard !Task.isCancelled, (state == .running || state == .finishing) else {
            recordDrop(.cancelled)
            return
        }
        do {
            try await sink.consume(FrameEmission(metadata: metadata, checkpoint: checkpoint))
            metrics.acceptedFrames += 1
            metrics.sinkEmissions += 1
            metrics.emittedContentBytes &+= UInt64(emittedByteCount)
            instrumentation.emitSinkEmission()
        } catch is CancellationError {
            recordDrop(.cancelled)
        } catch {
            recordDrop(.sinkFailure)
        }
    }

    private func makeVisualCheckpoint(
        candidate: FrameCandidate,
        checkpointID: String,
        content: Data,
        contentHash: String
    ) -> VisualCheckpointV1 {
        let application = candidate.source.application?.bundleIdentifier ?? "unavailable"
        let document = candidate.source.document?.stableReference ?? "unavailable"
        let locator = candidate.source.window
            .map { "window:\($0.windowIdentifier)" }
            ?? "window:unavailable"
        let serializedContent: String
        switch candidate.payload.mimeType {
        case .imagePNG:
            serializedContent = content.base64EncodedString()
        case .textPlain:
            serializedContent = String(data: content, encoding: .utf8) ?? content.base64EncodedString()
        }
        return VisualCheckpointV1(
            checkpointID: checkpointID,
            interactionID: candidate.interactionID,
            source: SourceLocatorV1(
                sourceRef: candidate.source.sourceReference,
                application: application,
                document: document,
                locator: locator,
                occurredAt: candidate.instant.iso8601
            ),
            content: serializedContent,
            mimeType: candidate.payload.mimeType,
            contentHash: contentHash
        )
    }

    private func recordDrop(_ reason: FrameDropReason, count: UInt64 = 1) {
        metrics.dropped(reason, count: count)
        instrumentation.emitDrop()
    }

    private func dropReason(for ruleID: String) -> FrameDropReason {
        switch ruleID {
        case "unknown-source", "incomplete-source", "sensitive-surface":
            return .unknownSource
        case "locus-self":
            return .locusSelfExcluded
        default:
            return .policyExcluded
        }
    }
}
