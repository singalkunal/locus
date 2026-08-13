import AmbientCore
import Foundation
import NativeSeam
import SpatialLoopCore

@main
enum NativeSeamVerify {
    static func main() async {
        var failures = 0
        func expect(_ condition: Bool, _ message: String) {
            if !condition {
                fputs("FAIL: \(message)\n", stderr)
                failures += 1
            } else {
                print("ok: \(message)")
            }
        }

        expect(Gate5SourcePolicy.deniesLocus(), "policy denies Locus")
        expect(Gate5SourcePolicy.deniesCodex(), "policy denies Codex")

        let session = Gate5NativeSession()
        await session.start()

        let codexResult = await session.submit(Gate5Fixtures.deniedCodexCandidate())
        expect(codexResult == .excluded(ruleID: "denied-bundle"), "Codex excluded pre-sink")
        expect(await session.admittedCheckpointCount() == 0, "Codex produced zero admitted checkpoints")

        let locusResult = await session.submit(Gate5Fixtures.deniedLocusCandidate())
        expect(locusResult == .excluded(ruleID: "locus-self"), "Locus excluded pre-sink")

        let eligibleResult = await session.submit(
            Gate5Fixtures.eligibleCandidate(sequence: 20, monotonicNanoseconds: 2_000_000_000)
        )
        let eligibleEnqueued: Bool = {
            if case .enqueued = eligibleResult { return true }
            return false
        }()
        expect(eligibleEnqueued, "eligible candidate enqueued")
        await session.finish()
        expect(await session.admittedCheckpointCount() >= 1, "eligible admitted into bounded sink")

        let graph = session.buildTwoAppGraph(accessibilityTrusted: true)
        expect(graph.referents.count == 2, "two-app graph has two referents")
        expect(TwoAppReferentGraphBuilder.preservesTwoApps(graph), "two apps preserved")
        expect(session.evidenceSnapshots.contains { $0.mode == .accessibilitySelection }, "AX evidence when trusted")

        let pixelsSession = Gate5NativeSession(
            evidenceResolver: SyntheticSelectionEvidenceResolver(forcePixelsOnly: true)
        )
        let pixelsGraph = pixelsSession.buildTwoAppGraph(accessibilityTrusted: false)
        expect(TwoAppReferentGraphBuilder.preservesTwoApps(pixelsGraph), "pixels-only still preserves two apps")
        expect(
            pixelsSession.evidenceSnapshots.allSatisfy { $0.mode == .pixelsOnlyFallback && $0.honestLimitation != nil },
            "pixels-only fallback is honest"
        )

        expect(session.runSpatialDisclosureFlow(), "spatial disclosure/fake-session completes")
        expect(session.spatial.didMockDispatch, "mock dispatch after confirm")
        // Escape clears ink (retained UX gate from SpatialLoop confirm/ink acceptance).
        session.spatial.handleEscape()
        expect(session.spatial.ink.marks.isEmpty, "escape clears ink")

        // Bounded sink capacity — unique content + increasing instants so change-gate admits them.
        let tight = Gate5NativeSession(sinkCapacity: 2)
        await tight.start()
        for i in 0..<4 {
            let payload = Data("cap-content-\(i)".utf8)
            _ = await tight.submit(
                Gate5Fixtures.eligibleCandidate(
                    id: "cap-\(i)",
                    pid: Int32(400 + i),
                    content: payload,
                    sequence: UInt64(100 + i),
                    monotonicNanoseconds: UInt64(3_000_000_000 + i * 500_000_000)
                )
            )
        }
        await tight.finish()
        expect(await tight.admittedCheckpointCount() == 2, "sink stays bounded at capacity")

        if failures > 0 {
            fputs("\n\(failures) NativeSeamVerify failure(s)\n", stderr)
            exit(1)
        }
        print("\nNativeSeamVerify: all checks passed")
    }
}
