import Foundation

/// Peer coding-agent destinations for the synthetic spatial loop.
/// Not a live transport — architecture owns the real AgentSessionAdapter later.
public enum CodingAgentKind: String, Codable, Sendable, CaseIterable, Identifiable, Equatable {
    case codex
    case claudeCode
    case cursor
    case hermes

    public var id: String { rawValue }

    public var displayName: String {
        switch self {
        case .codex: return "Codex"
        case .claudeCode: return "Claude Code"
        case .cursor: return "Cursor"
        case .hermes: return "Hermes"
        }
    }

    public var symbolName: String {
        switch self {
        case .codex: return "chevron.left.forwardslash.chevron.right"
        case .claudeCode: return "text.bubble"
        case .cursor: return "cursorarrow.click"
        case .hermes: return "message.and.waveform"
        }
    }

    public var mockWorkspaceLabel: String {
        switch self {
        case .codex: return "workspace · locus (mock)"
        case .claudeCode: return "workspace · locus (mock)"
        case .cursor: return "workspace · demo-project (mock)"
        case .hermes: return "workspace · personal (mock)"
        }
    }
}

/// Simulated capability/connection surface. Never claims a live link.
public enum MockConnectionState: String, Codable, Sendable, Equatable {
    case simulatedAvailable
    case simulatedUnavailable

    public var chipLabel: String {
        switch self {
        case .simulatedAvailable: return "Mock route ready"
        case .simulatedUnavailable: return "Mock route unavailable"
        }
    }
}

public struct AgentCapabilityMock: Codable, Sendable, Equatable, Identifiable {
    public var id: String
    public var label: String
    public var detail: String

    public init(id: String, label: String, detail: String) {
        self.id = id
        self.label = label
        self.detail = detail
    }
}

public struct AgentDestination: Codable, Sendable, Equatable, Identifiable {
    public var kind: CodingAgentKind
    public var workspaceLabel: String
    public var connection: MockConnectionState
    public var capabilities: [AgentCapabilityMock]
    public var routeNote: String

    public var id: String { kind.id }

    public var chipTitle: String { kind.displayName }
    public var chipSubtitle: String { "\(workspaceLabel) · \(connection.chipLabel)" }

    public init(
        kind: CodingAgentKind,
        workspaceLabel: String,
        connection: MockConnectionState,
        capabilities: [AgentCapabilityMock],
        routeNote: String
    ) {
        self.kind = kind
        self.workspaceLabel = workspaceLabel
        self.connection = connection
        self.capabilities = capabilities
        self.routeNote = routeNote
    }
}

public struct SharedDisclosureItem: Codable, Sendable, Equatable, Identifiable {
    public var id: String
    public var label: String
    public var detail: String

    public init(id: String, label: String, detail: String) {
        self.id = id
        self.label = label
        self.detail = detail
    }
}

public struct DispatchDisclosure: Codable, Sendable, Equatable {
    public var destination: AgentDestination
    public var whatWillBeShared: [SharedDisclosureItem]
    public var omissions: [String]
    public var receipt: ContextReceiptSummary
    public var confirmed: Bool

    public init(
        destination: AgentDestination,
        whatWillBeShared: [SharedDisclosureItem],
        omissions: [String],
        receipt: ContextReceiptSummary,
        confirmed: Bool
    ) {
        self.destination = destination
        self.whatWillBeShared = whatWillBeShared
        self.omissions = omissions
        self.receipt = receipt
        self.confirmed = confirmed
    }
}

/// Gates mock dispatch on explicit agent target + disclosure confirmation (+ write preview when needed).
public struct DispatchGate: Sendable {
    public init() {}

    public struct Decision: Equatable, Sendable {
        public var mayProceed: Bool
        public var reason: String

        public init(mayProceed: Bool, reason: String) {
            self.mayProceed = mayProceed
            self.reason = reason
        }
    }

    public func evaluate(
        destination: AgentDestination?,
        disclosureConfirmed: Bool,
        actionPreview: ActionPreview?,
        actionApproved: Bool
    ) -> Decision {
        guard let destination else {
            return Decision(mayProceed: false, reason: "Select a coding agent destination before dispatch.")
        }
        if destination.connection == .simulatedUnavailable {
            return Decision(
                mayProceed: false,
                reason: "\(destination.kind.displayName) mock route is marked unavailable in this demo."
            )
        }
        guard disclosureConfirmed else {
            return Decision(
                mayProceed: false,
                reason: "Share confirmation required before dispatch."
            )
        }
        let actionGate = ActionPreviewGate().evaluate(preview: actionPreview, approved: actionApproved)
        if !actionGate.mayProceed {
            return Decision(mayProceed: false, reason: actionGate.reason)
        }
        return Decision(
            mayProceed: true,
            reason: "Mock dispatch to \(destination.kind.displayName) allowed; no live adapter or network."
        )
    }
}
