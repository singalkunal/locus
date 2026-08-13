import AmbientCore
import Foundation
import XCTest

final class ChangeAndTimeTests: XCTestCase {
    func testExactAndBoundedNearDuplicateDecisions() {
        var gate = FrameChangeGate(
            configuration: ChangeGateConfiguration(
                minimumFrameIntervalNanoseconds: 0,
                nearDuplicateThreshold: 0.02,
                maximumNearDuplicateSuppressionNanoseconds: 2_000_000_000,
                noiseDistanceThreshold: 0.08,
                maximumNoiseSuppressionNanoseconds: 500_000_000
            )
        )
        let contentA = Data(repeating: 1, count: 64)
        let contentB = Data(repeating: 2, count: 64)
        let contentC = Data(repeating: 3, count: 64)

        XCTAssertEqual(
            gate.evaluate(testFrame(id: "a", instant: testInstant(0), content: contentA, samples: [100, 100])),
            .accept(.initial)
        )
        XCTAssertEqual(
            gate.evaluate(testFrame(id: "exact", instant: testInstant(1), content: contentA, samples: [100, 100])),
            .drop(.exactDuplicate)
        )
        XCTAssertEqual(
            gate.evaluate(testFrame(id: "near", instant: testInstant(2), content: contentB, samples: [101, 101])),
            .drop(.nearDuplicate)
        )
        XCTAssertEqual(
            gate.evaluate(testFrame(id: "bounded", instant: testInstant(3), content: contentC, samples: [102, 102])),
            .accept(.boundedRepresentative)
        )
    }

    func testSourceBoundaryWinsEvenWhenPixelsMatch() {
        var gate = FrameChangeGate(
            configuration: ChangeGateConfiguration(minimumFrameIntervalNanoseconds: 0)
        )
        let content = Data(repeating: 7, count: 64)
        let first = testFrame(id: "first", instant: testInstant(0), content: content)
        let second = testFrame(
            id: "second",
            source: testSource(bundleID: "com.example.second", pid: 101, windowID: 201),
            instant: testInstant(1),
            content: content
        )

        XCTAssertEqual(gate.evaluate(first), .accept(.initial))
        XCTAssertEqual(gate.evaluate(second), .accept(.sourceBoundary))
    }

    func testObviousAnimationNoiseIsConservativelyCoalesced() {
        var gate = FrameChangeGate(
            configuration: ChangeGateConfiguration(
                minimumFrameIntervalNanoseconds: 0,
                nearDuplicateThreshold: 0,
                maximumNearDuplicateSuppressionNanoseconds: 0,
                noiseDistanceThreshold: 0.1,
                maximumNoiseSuppressionNanoseconds: 1_000_000_000
            )
        )
        let first = testFrame(
            id: "first",
            instant: testInstant(0, step: 250_000_000),
            content: Data(repeating: 10, count: 64),
            samples: [100, 100]
        )
        let animation = testFrame(
            id: "animation",
            instant: testInstant(1, step: 250_000_000),
            content: Data(repeating: 11, count: 64),
            samples: [110, 110],
            noise: .animation
        )

        XCTAssertEqual(gate.evaluate(first), .accept(.initial))
        XCTAssertEqual(gate.evaluate(animation), .drop(.coalescedNoise))
    }

    func testWorkspaceTransitionsAlignByMonotonicTimeAndRejectReordering() async {
        let aligner = WorkspaceStateAligner()
        let sourceA = testSource()
        let sourceB = testSource(bundleID: "com.example.second", pid: 101, windowID: 201)
        let transitionA = WorkspaceTransition(
            transitionID: "locus:transition:a",
            kind: .applicationActivated,
            previousSource: nil,
            source: sourceA,
            instant: testInstant(1)
        )
        let transitionB = WorkspaceTransition(
            transitionID: "locus:transition:b",
            kind: .applicationActivated,
            previousSource: sourceA,
            source: sourceB,
            instant: testInstant(3)
        )
        let outOfOrder = WorkspaceTransition(
            transitionID: "locus:transition:late",
            kind: .windowChanged,
            previousSource: sourceB,
            source: sourceA,
            instant: testInstant(2)
        )

        let recordedA = await aligner.record(transitionA)
        let recordedB = await aligner.record(transitionB)
        let recordedOutOfOrder = await aligner.record(outOfOrder)
        let sourceAtTwo = await aligner.source(alignedTo: testInstant(2))
        let sourceAtFour = await aligner.source(alignedTo: testInstant(4))
        let transitionIDs = await aligner.orderedTransitions().map(\.transitionID)
        XCTAssertTrue(recordedA)
        XCTAssertTrue(recordedB)
        XCTAssertFalse(recordedOutOfOrder)
        XCTAssertEqual(sourceAtTwo, sourceA)
        XCTAssertEqual(sourceAtFour, sourceB)
        XCTAssertEqual(transitionIDs, ["locus:transition:a", "locus:transition:b"])
    }

    func testVisualCheckpointEncodingMatchesV1FieldNames() async throws {
        let sink = RecordingFrameSink()
        let pipeline = AmbientCapturePipeline(policy: CapturePolicy(revision: 1), sink: sink)
        let content = Data(repeating: 42, count: 64)
        await pipeline.start()
        await pipeline.submit(testFrame(id: "contract", instant: testInstant(0), content: content))
        await pipeline.finish()

        let storedCheckpoint = await sink.emissions().first?.checkpoint
        let checkpoint = try XCTUnwrap(storedCheckpoint)
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys]
        let object = try XCTUnwrap(
            JSONSerialization.jsonObject(with: encoder.encode(checkpoint)) as? [String: Any]
        )
        XCTAssertEqual(
            Set(object.keys),
            ["checkpoint_id", "interaction_id", "source", "content", "mime_type", "content_hash"]
        )
        XCTAssertTrue((object["content_hash"] as? String)?.hasPrefix("sha256:") == true)
        XCTAssertEqual(Data(base64Encoded: object["content"] as? String ?? ""), content)
    }
}
