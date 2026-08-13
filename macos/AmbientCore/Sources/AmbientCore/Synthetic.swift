import Foundation

public final class PayloadMaterializationProbe: @unchecked Sendable {
    private let lock = NSLock()
    private var count = 0

    public init() {}

    public func record() {
        lock.lock()
        count += 1
        lock.unlock()
    }

    public func materializationCount() -> Int {
        lock.lock()
        defer { lock.unlock() }
        return count
    }
}

public struct SyntheticFrameSource: Sendable {
    public let frames: [FrameCandidate]

    public init(frames: [FrameCandidate]) {
        self.frames = frames
    }

    public func run(into pipeline: AmbientCapturePipeline, drainAfterEachFrame: Bool = false) async {
        for frame in frames {
            await pipeline.submit(frame)
            if drainAfterEachFrame {
                await pipeline.waitUntilIdle()
            }
        }
    }
}

public struct SyntheticAcceptanceReport: Sendable {
    public let passed: Bool
    public let lines: [String]
    public let metrics: CaptureMetricsSnapshot

    public init(passed: Bool, lines: [String], metrics: CaptureMetricsSnapshot) {
        self.passed = passed
        self.lines = lines
        self.metrics = metrics
    }
}

public enum SyntheticAcceptanceScenario {
    public static func run() async -> SyntheticAcceptanceReport {
        let sink = RecordingFrameSink(contentMode: .visualCheckpoint)
        let policy = CapturePolicy(
            revision: 1,
            locusBundleIdentifiers: ["com.locus.app"],
            deniedBundleIdentifiers: ["com.example.denied"]
        )
        let pipeline = AmbientCapturePipeline(
            policy: policy,
            sink: sink,
            configuration: AmbientPipelineConfiguration(
                maximumQueuedCandidates: 8,
                changeGate: ChangeGateConfiguration(
                    minimumFrameIntervalNanoseconds: 100_000_000,
                    nearDuplicateThreshold: 0.015,
                    maximumNearDuplicateSuppressionNanoseconds: 2_000_000_000,
                    noiseDistanceThreshold: 0.08,
                    maximumNoiseSuppressionNanoseconds: 500_000_000
                )
            )
        )
        let excludedProbe = PayloadMaterializationProbe()
        let frames = makeFrames(excludedProbe: excludedProbe)

        await pipeline.start()
        await SyntheticFrameSource(frames: frames).run(
            into: pipeline,
            drainAfterEachFrame: true
        )
        await pipeline.finish()

        let metrics = await pipeline.metricsSnapshot()
        let emissions = await sink.emissions()
        let sinkBytes = await sink.decodedContentByteCount()
        let filterBoundaryPassed = exclusionPlanCheck()
        let cancellationBackpressurePassed = await cancellationBackpressureCheck()
        let finalState = await pipeline.currentState()
        let checks: [(String, Bool)] = [
            ("permission_free_synthetic", true),
            ("pre_delivery_filter_compilation", filterBoundaryPassed),
            ("exclusions_before_sink", excludedProbe.materializationCount() == 0),
            ("unknown_source_fail_closed", metrics.dropCount(.unknownSource) == 1),
            ("exact_duplicate_decision", metrics.dropCount(.exactDuplicate) == 1),
            ("near_duplicate_decision", metrics.dropCount(.nearDuplicate) == 1),
            ("locus_self_exclusion", metrics.dropCount(.locusSelfExcluded) == 1),
            ("ordered_checkpoint_output", emissions.map(\.metadata.instant.sequence) == [0, 3, 4]),
            ("visual_checkpoint_v1_output", v1CheckpointCompatibilityCheck(emissions)),
            ("cancellation_backpressure", cancellationBackpressurePassed),
            ("clean_shutdown", finalState == .stopped),
        ]
        var lines = checks.map { name, passed in
            "\(passed ? "PASS" : "FAIL") \(name)"
        }
        let deterministicSummary = [
            "candidates=\(metrics.candidateFrames)",
            "admitted=\(metrics.acceptedFrames)",
            "content_bytes=\(sinkBytes)",
            "exact_drops=\(metrics.dropCount(.exactDuplicate))",
            "near_drops=\(metrics.dropCount(.nearDuplicate))",
            "excluded_drops=\(metrics.dropCount(.policyExcluded) + metrics.dropCount(.locusSelfExcluded) + metrics.dropCount(.unknownSource))",
        ].joined(separator: " ")
        let passed = checks.allSatisfy { $0.1 }
            && metrics.candidateFrames == 8
            && metrics.acceptedFrames == 3
            && sinkBytes == 192
        lines.append("\(passed ? "PASS" : "FAIL") synthetic_summary \(deterministicSummary)")
        return SyntheticAcceptanceReport(passed: passed, lines: lines, metrics: metrics)
    }

    private static func makeFrames(
        excludedProbe: PayloadMaterializationProbe
    ) -> [FrameCandidate] {
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime]
        let start = formatter.date(from: "2026-08-13T00:00:00Z")!
        let clock = DeterministicCaptureClock(
            startWallTime: start,
            startMonotonicNanoseconds: 1_000_000_000,
            stepNanoseconds: 750_000_000
        )
        let allowed = source(bundleID: "com.example.allowed", pid: 101, windowID: 1001)
        let denied = source(bundleID: "com.example.denied", pid: 102, windowID: 1002)
        let locus = source(bundleID: "com.locus.app", pid: 103, windowID: 1003)

        let baseline = Data(repeating: 100, count: 64)
        let near = Data(repeating: 101, count: 64)
        let boundedNear = Data(repeating: 102, count: 64)
        let changed = Data(repeating: 220, count: 64)
        return [
            frame(id: 0, source: allowed, instant: clock.now(), content: baseline),
            frame(id: 1, source: allowed, instant: clock.now(), content: baseline),
            frame(id: 2, source: allowed, instant: clock.now(), content: near),
            frame(id: 3, source: allowed, instant: clock.now(), content: boundedNear),
            frame(id: 4, source: allowed, instant: clock.now(), content: changed),
            sentinelFrame(id: 5, source: denied, instant: clock.now(), probe: excludedProbe),
            sentinelFrame(
                id: 6,
                source: .unknown(displayIdentifier: 1),
                instant: clock.now(),
                probe: excludedProbe
            ),
            sentinelFrame(id: 7, source: locus, instant: clock.now(), probe: excludedProbe),
        ]
    }

    private static func exclusionPlanCheck() -> Bool {
        let plan = SourceExclusionCompiler.compile(
            catalog: ShareableSourceCatalog(
                applications: [
                    ShareableApplicationDescriptor(
                        bundleIdentifier: "com.example.allowed",
                        processIdentifier: 10
                    ),
                    ShareableApplicationDescriptor(
                        bundleIdentifier: "com.example.denied",
                        processIdentifier: 11
                    ),
                    ShareableApplicationDescriptor(
                        bundleIdentifier: "com.locus.app",
                        processIdentifier: 12
                    ),
                    ShareableApplicationDescriptor(bundleIdentifier: nil, processIdentifier: 13),
                ],
                windows: [
                    ShareableWindowDescriptor(windowIdentifier: 20, ownerProcessIdentifier: 10),
                    ShareableWindowDescriptor(windowIdentifier: 21, ownerProcessIdentifier: 10),
                ]
            ),
            policy: CapturePolicy(
                revision: 1,
                locusBundleIdentifiers: ["com.locus.app"],
                deniedBundleIdentifiers: ["com.example.denied"],
                deniedWindowIdentifiers: [21]
            )
        )
        return plan.preDeliveryExclusionProven
            && plan.includedApplicationProcessIdentifiers == [10]
            && plan.includedWindowIdentifiers == [20]
            && plan.excludedWindowIdentifiers == [21]
            && plan.unknownApplicationCount == 1
    }

    private static func v1CheckpointCompatibilityCheck(_ emissions: [FrameEmission]) -> Bool {
        let expectedCheckpointKeys: Set<String> = [
            "checkpoint_id",
            "interaction_id",
            "source",
            "content",
            "mime_type",
            "content_hash",
        ]
        let expectedSourceKeys: Set<String> = [
            "source_ref",
            "application",
            "document",
            "locator",
            "occurred_at",
        ]
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys]
        return !emissions.isEmpty && emissions.allSatisfy { emission in
            guard let checkpoint = emission.checkpoint,
                  let data = try? encoder.encode(checkpoint),
                  let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
                  Set(object.keys) == expectedCheckpointKeys,
                  let source = object["source"] as? [String: Any],
                  Set(source.keys) == expectedSourceKeys,
                  let hash = object["content_hash"] as? String,
                  hash.count == 71,
                  hash.hasPrefix("sha256:"),
                  object["mime_type"] as? String == "image/png",
                  let content = object["content"] as? String,
                  Data(base64Encoded: content) != nil
            else {
                return false
            }
            return true
        }
    }

    private static func cancellationBackpressureCheck() async -> Bool {
        let sink = BlockingSyntheticSink()
        let pipeline = AmbientCapturePipeline(
            policy: CapturePolicy(revision: 1),
            sink: sink,
            configuration: AmbientPipelineConfiguration(
                maximumQueuedCandidates: 2,
                changeGate: ChangeGateConfiguration(minimumFrameIntervalNanoseconds: 0)
            )
        )
        let source = source(bundleID: "com.example.allowed", pid: 201, windowID: 2001)
        await pipeline.start()
        await pipeline.submit(
            frame(
                id: 100,
                source: source,
                instant: CaptureInstant(
                    wallTime: Date(timeIntervalSince1970: 1_700_000_000),
                    monotonicNanoseconds: 1_000_000_000,
                    sequence: 100
                ),
                content: Data(repeating: 1, count: 64)
            )
        )
        await sink.waitUntilBlocked()
        for index in 1...4 {
            await pipeline.submit(
                frame(
                    id: 100 + index,
                    source: source,
                    instant: CaptureInstant(
                        wallTime: Date(timeIntervalSince1970: 1_700_000_000 + Double(index)),
                        monotonicNanoseconds: 1_000_000_000 + UInt64(index) * 1_000_000_000,
                        sequence: UInt64(100 + index)
                    ),
                    content: Data(repeating: UInt8(index + 1), count: 64)
                )
            )
        }
        await pipeline.cancel()
        await sink.release()
        await pipeline.waitUntilIdle()
        let metrics = await pipeline.metricsSnapshot()
        let emissionCount = await sink.emissionCount()
        return metrics.dropCount(.backpressure) == 2
            && metrics.dropCount(.cancelled) >= 3
            && metrics.queueHighWatermark == 2
            && metrics.emittedContentBytes == 0
            && emissionCount == 0
    }

    private static func source(bundleID: String, pid: Int32, windowID: UInt32) -> SourceIdentity {
        SourceIdentity(
            application: ApplicationIdentity(bundleIdentifier: bundleID, processIdentifier: pid),
            window: WindowIdentity(windowIdentifier: windowID, ownerProcessIdentifier: pid),
            displayIdentifier: 1,
            surface: .ordinary
        )
    }

    private static func frame(
        id: Int,
        source: SourceIdentity,
        instant: CaptureInstant,
        content: Data
    ) -> FrameCandidate {
        FrameCandidate(
            candidateID: "locus:frame:synthetic-\(id)",
            source: source,
            instant: instant,
            fingerprint: FrameFingerprint.synthetic(content: content),
            payload: FramePayload(data: content)
        )
    }

    private static func sentinelFrame(
        id: Int,
        source: SourceIdentity,
        instant: CaptureInstant,
        probe: PayloadMaterializationProbe
    ) -> FrameCandidate {
        let sentinel = Data("DENIED-SYNTHETIC-SENTINEL".utf8)
        return FrameCandidate(
            candidateID: "locus:frame:synthetic-\(id)",
            source: source,
            instant: instant,
            fingerprint: FrameFingerprint.synthetic(content: sentinel),
            payload: FramePayload(declaredByteCount: sentinel.count) {
                probe.record()
                return sentinel
            }
        )
    }
}

private actor BlockingSyntheticSink: FrameSink {
    nonisolated let contentMode: SinkContentMode = .metadataOnly
    private var blocked = false
    private var releaseContinuation: CheckedContinuation<Void, Never>?
    private var emitted = 0

    func consume(_ emission: FrameEmission) async throws {
        blocked = true
        await withCheckedContinuation { continuation in
            releaseContinuation = continuation
        }
        try Task.checkCancellation()
        emitted += 1
    }

    func waitUntilBlocked() async {
        while !blocked {
            await Task.yield()
        }
    }

    func release() {
        releaseContinuation?.resume()
        releaseContinuation = nil
    }

    func emissionCount() -> Int {
        emitted
    }
}
