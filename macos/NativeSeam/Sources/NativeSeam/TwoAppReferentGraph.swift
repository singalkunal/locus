import CoreGraphics
import Foundation
import SpatialLoopCore

/// Builds and preserves a two-application ReferentGraph for Gate 5.
public enum TwoAppReferentGraphBuilder {
    public static func build(
        appABundle: String = "com.apple.dt.Xcode",
        appBBundle: String = "com.apple.Terminal",
        evidenceA: SelectionEvidenceSnapshot,
        evidenceB: SelectionEvidenceSnapshot,
        occurredAt: Date = Date(timeIntervalSince1970: 1_786_579_200)
    ) -> ReferentGraph {
        let markA = SyntheticFixtures.sampleMark(id: "mark-app-a", order: 0)
        let markB = SyntheticFixtures.sampleMark(
            id: "mark-app-b",
            order: 1,
            displayID: 1
        )

        let referentA = makeReferent(
            mark: markA,
            bundle: appABundle,
            evidence: evidenceA,
            occurredAt: occurredAt,
            label: evidenceA.selectedText ?? evidenceA.documentLabel ?? "App A selection"
        )
        let referentB = makeReferent(
            mark: markB,
            bundle: appBBundle,
            evidence: evidenceB,
            occurredAt: occurredAt.addingTimeInterval(1),
            label: evidenceB.selectedText ?? evidenceB.documentLabel ?? "App B selection"
        )

        return ReferentGraph(
            graphId: "locus:graph:gate5-two-app",
            referents: [referentA, referentB],
            relations: [
                ReferentRelation(
                    relation: .apply_to,
                    fromReferentId: referentA.referentId,
                    toReferentId: referentB.referentId
                )
            ]
        )
    }

    /// Asserts both apps remain present after a round-trip style rebuild from the same evidence.
    public static func preservesTwoApps(_ graph: ReferentGraph) -> Bool {
        let apps = Set(graph.referents.map(\.source.application))
        return graph.referents.count >= 2 && apps.count >= 2
    }

    private static func makeReferent(
        mark: InkMark,
        bundle: String,
        evidence: SelectionEvidenceSnapshot,
        occurredAt: Date,
        label: String
    ) -> SyntheticReferent {
        let outline = evidence.bounds == .zero ? mark.bounds : evidence.bounds
        let candidate = ReferentCandidate(
            id: "locus:candidate:\(mark.id)",
            label: label,
            role: evidence.mode == .pixelsOnlyFallback ? "pixels" : "AXText",
            outline: outline,
            confidence: evidence.mode == .pixelsOnlyFallback ? 0.55 : 0.9,
            provenance: evidence.mode.rawValue
        )
        let source = SourceLocator(
            sourceRef: "locus:source:\(bundle):\(mark.id)",
            application: bundle,
            document: evidence.documentLabel ?? "unknown-document",
            locator: label,
            occurredAt: occurredAt,
            displayID: mark.displayID,
            scaleFactor: mark.scaleFactor,
            fingerprint: evidence.honestLimitation == nil ? "ax-fp" : "pixels-fp"
        )
        return SyntheticReferent(
            referentId: "locus:referent:\(mark.id)",
            source: source,
            locator: label,
            evidenceIds: ["locus:evidence:\(mark.id)"],
            state: .resolved,
            candidates: [candidate],
            markOrder: mark.order,
            outline: outline
        )
    }
}
