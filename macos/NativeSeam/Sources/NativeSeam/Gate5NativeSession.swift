import AmbientCore
import CoreGraphics
import Foundation
import SpatialLoopCore

/// Smallest Gate 5 native seam: policy → admitted checkpoint sink → evidence → two-app graph → spatial disclosure.
public final class Gate5NativeSession: @unchecked Sendable {
    public let policy: CapturePolicy
    public let sink: BoundedAdmittedCheckpointSink
    public let evidenceResolver: any SelectionEvidenceResolving
    public private(set) var graph: ReferentGraph?
    public private(set) var spatial: SpatialSessionController
    public private(set) var lastSubmission: SubmissionResult?
    public private(set) var evidenceSnapshots: [SelectionEvidenceSnapshot]

    private let pipeline: AmbientCapturePipeline

    public init(
        policy: CapturePolicy = Gate5SourcePolicy.make(selfProcessIdentifier: nil),
        sinkCapacity: Int = 8,
        evidenceResolver: any SelectionEvidenceResolving = SyntheticSelectionEvidenceResolver(),
        spatial: SpatialSessionController = SpatialSessionController(
            preferWriteDemo: false,
            defaultAgentKind: .codex,
            developerMode: false
        )
    ) {
        self.policy = policy
        self.sink = BoundedAdmittedCheckpointSink(capacity: sinkCapacity)
        self.evidenceResolver = evidenceResolver
        self.spatial = spatial
        self.evidenceSnapshots = []
        self.pipeline = AmbientCapturePipeline(policy: policy, sink: self.sink)
    }

    public func start() async {
        await pipeline.start()
    }

    public func finish() async {
        await pipeline.finish()
    }

    /// Submit a candidate through AmbientCore fail-closed policy into the bounded sink.
    @discardableResult
    public func submit(_ candidate: FrameCandidate) async -> SubmissionResult {
        let result = await pipeline.submit(candidate)
        lastSubmission = result
        return result
    }

    /// Resolve selection evidence for two apps and preserve both in ReferentGraph.
    public func buildTwoAppGraph(
        appA: String = "com.apple.dt.Xcode",
        appB: String = "com.apple.Terminal",
        accessibilityTrusted: Bool = true
    ) -> ReferentGraph {
        let evidenceA = evidenceResolver.resolve(
            bundleID: appA,
            preferredBounds: CGRect(x: 120, y: 240, width: 180, height: 36),
            accessibilityTrusted: accessibilityTrusted
        )
        let evidenceB = evidenceResolver.resolve(
            bundleID: appB,
            preferredBounds: CGRect(x: 420, y: 300, width: 160, height: 28),
            accessibilityTrusted: accessibilityTrusted
        )
        evidenceSnapshots = [evidenceA, evidenceB]
        let built = TwoAppReferentGraphBuilder.build(
            appABundle: appA,
            appBBundle: appB,
            evidenceA: evidenceA,
            evidenceB: evidenceB
        )
        graph = built
        return built
    }

    /// Drive the existing SpatialLoop disclosure / fake-session path without live agents.
    @discardableResult
    public func runSpatialDisclosureFlow() -> Bool {
        spatial.reset()
        spatial.defaultAgentKind = .codex
        spatial.beginShortcut(at: Date(timeIntervalSince1970: 500))
        if let first = graph?.referents.first {
            let mark = SyntheticFixtures.sampleMark(id: "gate5-mark", displayID: first.source.displayID)
            spatial.addMark(mark)
        } else {
            spatial.addMark(SyntheticFixtures.sampleMark(id: "gate5-mark"))
        }
        spatial.latchDrawTypeForDemo()
        spatial.prepareForComposer()
        if spatial.selectedDestination == nil {
            spatial.selectDestination(.codex)
        }
        spatial.instructionText = "Explain the two-app selection"
        _ = spatial.requestSend()
        // Confirm-share must expose visible Confirm & send (retained UX gate).
        let presented = spatial.presentation(displayWidth: 1280)
        guard presented.showShareConfirmation,
              presented.whatIsSharedExpandedByDefault == false,
              ConfirmShareLayoutContract.assertInvariants(presented).isEmpty
        else {
            return false
        }
        return spatial.confirmShareAndSend()
    }

    public func admittedCheckpointCount() async -> Int {
        await sink.count()
    }
}

public enum Gate5Fixtures {
    public static func eligibleCandidate(
        id: String = "eligible",
        bundleID: String = "com.example.allowed",
        pid: Int32 = 200,
        content: Data = Data("eligible-visual-checkpoint".utf8),
        sequence: UInt64 = 1,
        monotonicNanoseconds: UInt64 = 1_000_000_000
    ) -> FrameCandidate {
        let source = SourceIdentity(
            application: ApplicationIdentity(bundleIdentifier: bundleID, processIdentifier: pid),
            window: WindowIdentity(windowIdentifier: 11, ownerProcessIdentifier: pid),
            document: DocumentIdentity(stableReference: "doc-\(id)"),
            displayIdentifier: 1,
            surface: .ordinary
        )
        return FrameCandidate(
            candidateID: "locus:frame:\(id)",
            source: source,
            instant: CaptureInstant(
                wallTime: Date(timeIntervalSince1970: 1_786_579_200 + TimeInterval(sequence)),
                monotonicNanoseconds: monotonicNanoseconds,
                sequence: sequence
            ),
            workspaceTransition: nil,
            fingerprint: FrameFingerprint(
                exactDigest: AmbientHash.sha256(content),
                luminanceSamples: Array(content.prefix(32))
            ),
            noiseHint: .none,
            payload: FramePayload(declaredByteCount: content.count) { content }
        )
    }

    public static func deniedCodexCandidate() -> FrameCandidate {
        eligibleCandidate(
            id: "codex",
            bundleID: "com.openai.codex",
            pid: 301,
            content: Data("codex-secret".utf8),
            sequence: 10
        )
    }

    public static func deniedLocusCandidate() -> FrameCandidate {
        eligibleCandidate(
            id: "locus",
            bundleID: "com.locus.app",
            pid: 302,
            content: Data("locus-ui".utf8),
            sequence: 11
        )
    }
}
