import AmbientCore
import Foundation
import XCTest

final class PrivacyBoundaryTests: XCTestCase {
    func testDeniedSentinelProducesZeroBytesAtSink() async {
        let probe = PayloadMaterializationProbe()
        let sink = RecordingFrameSink()
        let policy = CapturePolicy(
            revision: 1,
            deniedBundleIdentifiers: ["com.example.denied"]
        )
        let pipeline = AmbientCapturePipeline(policy: policy, sink: sink)
        let sentinel = Data("ordinary-sensitive-phrase-without-secret-shape".utf8)
        let frame = testFrame(
            id: "denied",
            source: testSource(bundleID: "com.example.denied"),
            instant: testInstant(0),
            content: sentinel,
            probe: probe
        )

        await pipeline.start()
        let result = await pipeline.submit(frame)
        await pipeline.finish()

        XCTAssertEqual(result, .excluded(ruleID: "denied-bundle"))
        XCTAssertEqual(probe.materializationCount(), 0)
        let sinkBytes = await sink.decodedContentByteCount()
        let emissionCount = await sink.emissions().count
        let metrics = await pipeline.metricsSnapshot()
        XCTAssertEqual(sinkBytes, 0)
        XCTAssertEqual(emissionCount, 0)
        XCTAssertEqual(metrics.emittedContentBytes, 0)
    }

    func testUnknownSourceFailsClosedWithoutMaterialization() async {
        let probe = PayloadMaterializationProbe()
        let sink = RecordingFrameSink()
        let pipeline = AmbientCapturePipeline(policy: CapturePolicy(revision: 1), sink: sink)
        let frame = testFrame(
            id: "unknown",
            source: .unknown(displayIdentifier: 1),
            instant: testInstant(0),
            content: Data("unknown-source-sentinel".utf8),
            probe: probe
        )

        await pipeline.start()
        let result = await pipeline.submit(frame)
        await pipeline.finish()

        XCTAssertEqual(result, .excluded(ruleID: "unknown-source"))
        XCTAssertEqual(probe.materializationCount(), 0)
        let sinkBytes = await sink.decodedContentByteCount()
        let metrics = await pipeline.metricsSnapshot()
        XCTAssertEqual(sinkBytes, 0)
        XCTAssertEqual(metrics.dropCount(.unknownSource), 1)
    }

    func testLocusSelfExclusionUsesBundleAndProcessIdentity() {
        let bundlePolicy = CapturePolicy(revision: 1, locusBundleIdentifiers: ["com.locus.app"])
        let bundleDecision = bundlePolicy.evaluate(testSource(bundleID: "com.locus.app"))
        XCTAssertFalse(bundleDecision.isAdmitted)
        XCTAssertEqual(bundleDecision.decision.ruleID, "locus-self")

        let processPolicy = CapturePolicy(revision: 2, selfProcessIdentifier: 100)
        let processDecision = processPolicy.evaluate(testSource(bundleID: "com.example.other", pid: 100))
        XCTAssertFalse(processDecision.isAdmitted)
        XCTAssertEqual(processDecision.decision.ruleID, "locus-self")
    }

    func testExclusionCompilerBuildsFailClosedApplicationAllowlist() {
        let policy = CapturePolicy(
            revision: 3,
            locusBundleIdentifiers: ["com.locus.app"],
            deniedBundleIdentifiers: ["com.example.denied"],
            deniedWindowIdentifiers: [33]
        )
        let catalog = ShareableSourceCatalog(
            applications: [
                ShareableApplicationDescriptor(bundleIdentifier: "com.example.allowed", processIdentifier: 1),
                ShareableApplicationDescriptor(bundleIdentifier: "com.example.denied", processIdentifier: 2),
                ShareableApplicationDescriptor(bundleIdentifier: "com.locus.app", processIdentifier: 3),
                ShareableApplicationDescriptor(bundleIdentifier: "com.apple.loginwindow", processIdentifier: 4),
                ShareableApplicationDescriptor(bundleIdentifier: nil, processIdentifier: 5),
            ],
            windows: [
                ShareableWindowDescriptor(windowIdentifier: 11, ownerProcessIdentifier: 1),
                ShareableWindowDescriptor(windowIdentifier: 33, ownerProcessIdentifier: 1),
                ShareableWindowDescriptor(windowIdentifier: 44, ownerProcessIdentifier: 2),
                ShareableWindowDescriptor(windowIdentifier: 55, ownerProcessIdentifier: nil),
            ]
        )

        let plan = SourceExclusionCompiler.compile(catalog: catalog, policy: policy)

        XCTAssertTrue(plan.preDeliveryExclusionProven)
        XCTAssertEqual(plan.policyRevision, 3)
        XCTAssertEqual(plan.includedApplicationProcessIdentifiers, [1])
        XCTAssertEqual(plan.includedWindowIdentifiers, [11])
        XCTAssertEqual(plan.excludedWindowIdentifiers, [33])
        XCTAssertEqual(plan.excludedApplicationCount, 3)
        XCTAssertEqual(plan.unknownApplicationCount, 1)
    }
}
