import CoreGraphics
import Foundation

/// Deterministic synthetic practice content — no live capture, memory, or network.
public enum SyntheticFixtures {
    public static let demoClock = Date(timeIntervalSince1970: 1_786_579_200) // fixed for demos/tests

    public static let primaryDisplay = DisplayDescriptor(
        id: 1,
        frameGlobalPoints: CGRect(x: 0, y: 0, width: 1440, height: 900),
        scaleFactor: 2,
        name: "Built-in Retina"
    )

    public static let secondaryDisplay = DisplayDescriptor(
        id: 2,
        frameGlobalPoints: CGRect(x: 1440, y: -180, width: 1920, height: 1080),
        scaleFactor: 1,
        name: "External 1080p"
    )

    public static var mixedScaleTransform: DisplayCoordinateTransform {
        DisplayCoordinateTransform(displays: [primaryDisplay, secondaryDisplay])
    }

    public static func practiceCandidates(around point: CGPoint, displayID: UInt32 = 1) -> [ReferentCandidate] {
        let base = CGRect(x: point.x - 60, y: point.y - 18, width: 180, height: 36)
        return [
            ReferentCandidate(
                id: "locus:candidate:rate-limit-box",
                label: "Rate-limit diagram box",
                role: "AXGroup",
                outline: base,
                confidence: 0.91,
                provenance: "synthetic.ax"
            ),
            ReferentCandidate(
                id: "locus:candidate:caption",
                label: "Figure caption",
                role: "AXStaticText",
                outline: base.offsetBy(dx: 0, dy: -44),
                confidence: 0.64,
                provenance: "synthetic.ocr"
            ),
            ReferentCandidate(
                id: "locus:candidate:sidebar",
                label: "Nearby sidebar item",
                role: "AXButton",
                outline: CGRect(x: point.x - 140, y: point.y - 10, width: 70, height: 28),
                confidence: 0.42,
                provenance: "synthetic.ax"
            )
        ]
    }

    public static func referent(
        for mark: InkMark,
        selectedIndex: Int = 0,
        stale: Bool = false
    ) -> SyntheticReferent {
        let candidates = practiceCandidates(
            around: mark.bounds.center,
            displayID: mark.displayID
        )
        let selected = candidates[min(max(selectedIndex, 0), candidates.count - 1)]
        let source = SourceLocator(
            sourceRef: "locus:source:practice-surface",
            application: "SpatialLoop Practice",
            document: "demo://practice/rate-limiting",
            locator: selected.id,
            occurredAt: mark.startedAt,
            displayID: mark.displayID,
            scaleFactor: mark.scaleFactor,
            fingerprint: stale ? "stale-fingerprint" : "fp-practice-v1"
        )
        return SyntheticReferent(
            referentId: "locus:referent:\(mark.id)",
            source: source,
            locator: selected.label,
            evidenceIds: ["locus:evidence:\(mark.id)"],
            state: stale ? .stale : (candidates.count > 1 ? .ambiguous : .resolved),
            candidates: candidates,
            markOrder: mark.order,
            outline: selected.outline
        )
    }

    public static func graph(from marks: [InkMark], selectedIndex: Int = 0, staleFirst: Bool = false) -> ReferentGraph {
        let referents = marks.enumerated().map { index, mark in
            referent(for: mark, selectedIndex: selectedIndex, stale: staleFirst && index == 0)
        }
        var relations: [ReferentRelation] = []
        if referents.count >= 2 {
            relations.append(
                ReferentRelation(
                    relation: .apply_to,
                    fromReferentId: referents[0].referentId,
                    toReferentId: referents[1].referentId
                )
            )
        }
        return ReferentGraph(
            graphId: "locus:graph:demo-session",
            referents: referents,
            relations: relations
        )
    }

    public static func sampleMark(
        id: String = "mark-1",
        order: Int = 0,
        kind: MarkKind = .closedStroke,
        displayID: UInt32 = 1,
        scaleFactor: CGFloat = 2
    ) -> InkMark {
        let samples: [InkSample] = [
            InkSample(displayPoint: CGPoint(x: 200, y: 400), relativeSeconds: 0),
            InkSample(displayPoint: CGPoint(x: 260, y: 420), relativeSeconds: 0.04),
            InkSample(displayPoint: CGPoint(x: 320, y: 400), relativeSeconds: 0.08),
            InkSample(displayPoint: CGPoint(x: 300, y: 360), relativeSeconds: 0.12),
            InkSample(displayPoint: CGPoint(x: 240, y: 350), relativeSeconds: 0.16),
            InkSample(displayPoint: CGPoint(x: 200, y: 400), relativeSeconds: 0.2)
        ]
        return InkMark(
            id: id,
            order: order,
            kind: kind == .point ? .point : InkClassifier.classify(samples: samples),
            displayID: displayID,
            scaleFactor: scaleFactor,
            startedAt: demoClock,
            samples: kind == .point ? [samples[0]] : samples,
            bounds: InkClassifier.bounds(of: kind == .point ? [samples[0]] : samples, padding: 4)
        )
    }

    public static let allAgentDestinations: [AgentDestination] = CodingAgentKind.allCases.map(destination(for:))

    public static func destination(for kind: CodingAgentKind) -> AgentDestination {
        let sharedCapabilities = [
            AgentCapabilityMock(
                id: "cap-context",
                label: "Bounded context package",
                detail: "Would receive a receipted InteractionEnvelope slice (mock)."
            ),
            AgentCapabilityMock(
                id: "cap-proposal",
                label: "Proposal stream",
                detail: "Would stream a proposal beside the referent (mock; no live adapter)."
            )
        ]
        switch kind {
        case .codex:
            return AgentDestination(
                kind: .codex,
                workspaceLabel: kind.mockWorkspaceLabel,
                connection: .simulatedAvailable,
                capabilities: sharedCapabilities + [
                    AgentCapabilityMock(id: "cap-edit", label: "Edit proposal", detail: "Synthetic write preview only.")
                ],
                routeNote: "Synthetic Codex route — not connected; no network."
            )
        case .claudeCode:
            return AgentDestination(
                kind: .claudeCode,
                workspaceLabel: kind.mockWorkspaceLabel,
                connection: .simulatedAvailable,
                capabilities: sharedCapabilities,
                routeNote: "Synthetic Claude Code route — not connected; no network."
            )
        case .cursor:
            return AgentDestination(
                kind: .cursor,
                workspaceLabel: kind.mockWorkspaceLabel,
                connection: .simulatedAvailable,
                capabilities: sharedCapabilities + [
                    AgentCapabilityMock(id: "cap-edit", label: "Edit proposal", detail: "Synthetic write preview only.")
                ],
                routeNote: "Synthetic Cursor route — not connected; no network."
            )
        case .hermes:
            return AgentDestination(
                kind: .hermes,
                workspaceLabel: kind.mockWorkspaceLabel,
                connection: .simulatedAvailable,
                capabilities: sharedCapabilities,
                routeNote: "Synthetic Hermes route — not connected; no network."
            )
        }
    }

    public static func contextReceipt(
        for graph: ReferentGraph,
        destination: AgentDestination
    ) -> ContextReceiptSummary {
        let labels = graph.referents.map(\.locator)
        let payload = labels.joined(separator: "|") + "|" + destination.kind.rawValue
        let hash = "sha256:" + sha256Hex(payload)
        return ContextReceiptSummary(
            id: "locus:receipt:demo-1",
            destination: "mock://\(destination.kind.rawValue)",
            includedLabels: labels,
            omissions: ["raw chronicle", "microphone audio", "live agent credentials"],
            serializedHash: hash,
            compiledAt: demoClock
        )
    }

    public static func disclosure(
        for graph: ReferentGraph,
        destination: AgentDestination,
        confirmed: Bool = false
    ) -> DispatchDisclosure {
        let receipt = contextReceipt(for: graph, destination: destination)
        let shared: [SharedDisclosureItem] = graph.referents.enumerated().map { index, referent in
            SharedDisclosureItem(
                id: referent.referentId,
                label: "Referent \(index + 1): \(referent.locator)",
                detail: "\(referent.source.application) · \(referent.state.rawValue)"
            )
        } + [
            SharedDisclosureItem(
                id: "share-instruction",
                label: "User instruction (mock)",
                detail: "Explain / apply rate-limit pattern — typed or silent-mock hold; raw keys not stored."
            ),
            SharedDisclosureItem(
                id: "share-receipt",
                label: "ContextReceipt hash",
                detail: receipt.serializedHash
            )
        ]
        return DispatchDisclosure(
            destination: destination,
            whatWillBeShared: shared,
            omissions: receipt.omissions,
            receipt: receipt,
            confirmed: confirmed
        )
    }

    public static func writeActionPreview(targetLabel: String, destination: AgentDestination) -> ActionPreview {
        ActionPreview(
            id: "locus:proposal:demo-write",
            visibleTarget: targetLabel,
            visibleEffect: "Insert Redis rate-limit helper into selected function (synthetic; never executes).",
            isWrite: true,
            destination: "mock://\(destination.kind.rawValue)"
        )
    }

    public static func readActionPreview(targetLabel: String, destination: AgentDestination) -> ActionPreview {
        ActionPreview(
            id: "locus:proposal:demo-read",
            visibleTarget: targetLabel,
            visibleEffect: "Explain the selected diagram region (read-only).",
            isWrite: false,
            destination: "mock://\(destination.kind.rawValue)"
        )
    }

    public static func mockStream(for destination: AgentDestination, isWrite: Bool) -> [MockStreamChunk] {
        let agent = destination.kind.displayName
        if isWrite {
            return [
                MockStreamChunk(index: 0, text: "[\(agent) mock] Proposed change: add token-bucket helper.", isFinal: false),
                MockStreamChunk(index: 1, text: " Anchored beside the referent — preview only;", isFinal: false),
                MockStreamChunk(index: 2, text: " no file write and no live adapter call.", isFinal: true)
            ]
        }
        return [
            MockStreamChunk(index: 0, text: "[\(agent) mock] This box describes the admission queue.", isFinal: false),
            MockStreamChunk(index: 1, text: " Tokens refill on a fixed interval;", isFinal: false),
            MockStreamChunk(index: 2, text: " overflow requests receive 429.", isFinal: true)
        ]
    }

    /// Optional mock default from settings; nil means the user must pick per interaction.
    public static func optionalDefaultKind(from defaults: UserDefaults = .standard) -> CodingAgentKind? {
        guard let raw = defaults.string(forKey: "spatialloop.defaultAgentKind"),
              let kind = CodingAgentKind(rawValue: raw) else {
            return nil
        }
        return kind
    }

    public static var history: [HistoryEntry] {
        [
            HistoryEntry(
                id: "locus:history:1",
                title: "Rate-limit diagram → Xcode",
                summary: "Synthetic apply_to transfer with context receipt.",
                occurredAt: demoClock.addingTimeInterval(-3600),
                receiptId: "locus:receipt:demo-1"
            ),
            HistoryEntry(
                id: "locus:history:2",
                title: "Practice Escape dismissal",
                summary: "Session cancelled; no episode created.",
                occurredAt: demoClock.addingTimeInterval(-7200),
                receiptId: nil
            )
        ]
    }

    public static func sha256Hex(_ string: String) -> String {
        // Deterministic non-crypto stub for demo hashing without CommonCrypto dependency in tests.
        // Not a security hash — labeled as such in the receipt UI.
        var hash: UInt64 = 0xcbf2_9ce4_8422_2325
        for byte in string.utf8 {
            hash ^= UInt64(byte)
            hash = hash &* 0x100_0000_01b3
        }
        var second: UInt64 = 0x8422_2325_cbf2_9ce4
        for byte in string.utf8.reversed() {
            second ^= UInt64(byte)
            second = second &* 0x100_0000_01b3
        }
        return String(format: "%016llx%016llx%016llx%016llx", hash, second, hash ^ second, hash &+ second)
    }
}

private extension CGRect {
    var center: CGPoint {
        CGPoint(x: midX, y: midY)
    }
}
