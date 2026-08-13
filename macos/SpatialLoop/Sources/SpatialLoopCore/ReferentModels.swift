import CoreGraphics
import Foundation

/// ReferentGraph-compatible synthetic models for the demo shell.
/// Field names align with contracts/v1 without importing other packages.

public enum ReferentState: String, Codable, Sendable, Equatable {
    case resolving
    case resolved
    case ambiguous
    case stale
    case deleted
}

public struct SourceLocator: Codable, Sendable, Equatable {
    public var sourceRef: String
    public var application: String
    public var document: String
    public var locator: String
    public var occurredAt: Date
    public var displayID: UInt32
    public var scaleFactor: CGFloat
    public var fingerprint: String

    public init(
        sourceRef: String,
        application: String,
        document: String,
        locator: String,
        occurredAt: Date,
        displayID: UInt32,
        scaleFactor: CGFloat,
        fingerprint: String
    ) {
        self.sourceRef = sourceRef
        self.application = application
        self.document = document
        self.locator = locator
        self.occurredAt = occurredAt
        self.displayID = displayID
        self.scaleFactor = scaleFactor
        self.fingerprint = fingerprint
    }
}

public struct ReferentCandidate: Codable, Sendable, Equatable, Identifiable {
    public var id: String
    public var label: String
    public var role: String
    public var outline: CGRect
    public var confidence: Double
    public var provenance: String

    public init(
        id: String,
        label: String,
        role: String,
        outline: CGRect,
        confidence: Double,
        provenance: String
    ) {
        self.id = id
        self.label = label
        self.role = role
        self.outline = outline
        self.confidence = confidence
        self.provenance = provenance
    }
}

public struct SyntheticReferent: Codable, Sendable, Equatable, Identifiable {
    public var referentId: String
    public var source: SourceLocator
    public var locator: String
    public var evidenceIds: [String]
    public var state: ReferentState
    public var candidates: [ReferentCandidate]
    public var markOrder: Int
    public var outline: CGRect

    public var id: String { referentId }

    public init(
        referentId: String,
        source: SourceLocator,
        locator: String,
        evidenceIds: [String],
        state: ReferentState,
        candidates: [ReferentCandidate],
        markOrder: Int,
        outline: CGRect
    ) {
        self.referentId = referentId
        self.source = source
        self.locator = locator
        self.evidenceIds = evidenceIds
        self.state = state
        self.candidates = candidates
        self.markOrder = markOrder
        self.outline = outline
    }
}

public enum ReferentRelationKind: String, Codable, Sendable, Equatable {
    case compare
    case apply_to
    case derive_from
    case replace
}

public struct ReferentRelation: Codable, Sendable, Equatable {
    public var relation: ReferentRelationKind
    public var fromReferentId: String
    public var toReferentId: String

    public init(relation: ReferentRelationKind, fromReferentId: String, toReferentId: String) {
        self.relation = relation
        self.fromReferentId = fromReferentId
        self.toReferentId = toReferentId
    }
}

public struct ReferentGraph: Codable, Sendable, Equatable {
    public var graphId: String
    public var referents: [SyntheticReferent]
    public var relations: [ReferentRelation]

    public init(graphId: String, referents: [SyntheticReferent], relations: [ReferentRelation]) {
        self.graphId = graphId
        self.referents = referents
        self.relations = relations
    }
}

public struct ContextReceiptSummary: Codable, Sendable, Equatable, Identifiable {
    public var id: String
    public var destination: String
    public var includedLabels: [String]
    public var omissions: [String]
    public var serializedHash: String
    public var compiledAt: Date

    public init(
        id: String,
        destination: String,
        includedLabels: [String],
        omissions: [String],
        serializedHash: String,
        compiledAt: Date
    ) {
        self.id = id
        self.destination = destination
        self.includedLabels = includedLabels
        self.omissions = omissions
        self.serializedHash = serializedHash
        self.compiledAt = compiledAt
    }
}

public struct ActionPreview: Codable, Sendable, Equatable, Identifiable {
    public var id: String
    public var visibleTarget: String
    public var visibleEffect: String
    public var isWrite: Bool
    public var destination: String

    public init(
        id: String,
        visibleTarget: String,
        visibleEffect: String,
        isWrite: Bool,
        destination: String
    ) {
        self.id = id
        self.visibleTarget = visibleTarget
        self.visibleEffect = visibleEffect
        self.isWrite = isWrite
        self.destination = destination
    }
}

public struct MockStreamChunk: Codable, Sendable, Equatable {
    public var index: Int
    public var text: String
    public var isFinal: Bool

    public init(index: Int, text: String, isFinal: Bool) {
        self.index = index
        self.text = text
        self.isFinal = isFinal
    }
}

public struct HistoryEntry: Codable, Sendable, Equatable, Identifiable {
    public var id: String
    public var title: String
    public var summary: String
    public var occurredAt: Date
    public var receiptId: String?

    public init(id: String, title: String, summary: String, occurredAt: Date, receiptId: String?) {
        self.id = id
        self.title = title
        self.summary = summary
        self.occurredAt = occurredAt
        self.receiptId = receiptId
    }
}
