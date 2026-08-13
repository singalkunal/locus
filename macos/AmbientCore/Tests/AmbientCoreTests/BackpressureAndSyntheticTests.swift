import AmbientCore
import Foundation
import XCTest

private actor SlowMetadataSink: FrameSink {
    nonisolated let contentMode: SinkContentMode = .metadataOnly
    private var count = 0

    func consume(_ emission: FrameEmission) async throws {
        try await Task.sleep(for: .milliseconds(200))
        try Task.checkCancellation()
        count += 1
    }

    func emissionCount() -> Int { count }
}

final class BackpressureAndSyntheticTests: XCTestCase {
    func testBoundedBackpressureAndCancellation() async {
        let sink = SlowMetadataSink()
        let pipeline = AmbientCapturePipeline(
            policy: CapturePolicy(revision: 1),
            sink: sink,
            configuration: AmbientPipelineConfiguration(
                maximumQueuedCandidates: 2,
                changeGate: ChangeGateConfiguration(minimumFrameIntervalNanoseconds: 0)
            )
        )
        await pipeline.start()
        await pipeline.submit(
            testFrame(id: "first", instant: testInstant(0), content: Data(repeating: 0, count: 64))
        )
        await Task.yield()

        for index in 1...10 {
            await pipeline.submit(
                testFrame(
                    id: "burst-\(index)",
                    instant: testInstant(UInt64(index)),
                    content: Data(repeating: UInt8(index), count: 64)
                )
            )
        }
        await pipeline.cancel()
        await pipeline.waitUntilIdle()

        let metrics = await pipeline.metricsSnapshot()
        XCTAssertGreaterThan(metrics.dropCount(.backpressure), 0)
        XCTAssertGreaterThan(metrics.dropCount(.cancelled), 0)
        XCTAssertLessThanOrEqual(metrics.queueHighWatermark, 2)
        let state = await pipeline.currentState()
        let emissionCount = await sink.emissionCount()
        XCTAssertEqual(state, .cancelled)
        XCTAssertEqual(emissionCount, 0)
        XCTAssertEqual(metrics.emittedContentBytes, 0)
    }

    func testOutOfOrderCandidateIsDropped() async {
        let sink = MetadataOnlyFrameSink()
        let pipeline = AmbientCapturePipeline(
            policy: CapturePolicy(revision: 1),
            sink: sink,
            configuration: AmbientPipelineConfiguration(
                changeGate: ChangeGateConfiguration(minimumFrameIntervalNanoseconds: 0)
            )
        )
        await pipeline.start()
        await pipeline.submit(
            testFrame(id: "newer", instant: testInstant(2), content: Data(repeating: 2, count: 64))
        )
        await pipeline.waitUntilIdle()
        await pipeline.submit(
            testFrame(id: "older", instant: testInstant(1), content: Data(repeating: 1, count: 64))
        )
        await pipeline.finish()

        let metrics = await pipeline.metricsSnapshot()
        let metadataCount = await sink.metadata().count
        XCTAssertEqual(metrics.dropCount(.outOfOrder), 1)
        XCTAssertEqual(metadataCount, 1)
    }

    func testSyntheticAcceptanceScenarioIsDeterministic() async {
        let first = await SyntheticAcceptanceScenario.run()
        let second = await SyntheticAcceptanceScenario.run()

        XCTAssertTrue(first.passed)
        XCTAssertTrue(second.passed)
        XCTAssertEqual(first.lines, second.lines)
        XCTAssertEqual(first.metrics.candidateFrames, 8)
        XCTAssertEqual(first.metrics.acceptedFrames, 3)
        XCTAssertEqual(first.metrics.emittedContentBytes, 192)
    }
}
