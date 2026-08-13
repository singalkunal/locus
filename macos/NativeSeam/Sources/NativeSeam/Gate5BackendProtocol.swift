import AmbientCore
import Foundation
import SpatialLoopCore

public enum Gate5BackendProtocolError: Error, Equatable {
    case excludedSource
    case invalidTwoAppGraph
    case requestTooLarge
    case responseTooLarge
    case malformedResponse
    case denied(String)
}

/// Production-facing dependency direction: callers inject a bounded local transport.
/// The library does not know an executable path, repository path, socket, or live agent.
public protocol Gate5BackendTransport: AnyObject {
    func exchange(requestLine: Data) throws -> Data
}

public struct Gate5NativeEvidenceDTO: Codable, Sendable, Equatable {
    public var evidenceId: String
    public var observationId: String
    public var sourceRef: String
    public var sourceLocator: String
    public var applicationBundleId: String
    public var occurredAt: String
    public var content: String
    public var contentEncoding: String
    public var contentSha256: String
    public var modality: String
    public var authorOrigin: String
    public var authorityClass: String
    public var transformationChain: [String]
}

public struct Gate5NativeIngressDTO: Codable, Sendable, Equatable {
    public var interactionId: String
    public var instruction: String
    public var checkpoint: Gate5NativeEvidenceDTO
    public var referents: [Gate5NativeEvidenceDTO]
}

public struct Gate5DisclosureDTO: Codable, Sendable, Equatable {
    public var previewId: String
    public var previewHash: String
    public var destinationId: String
    public var destinationLabel: String
    public var sessionRef: String
    public var workspaceRef: String
    public var actionPreview: String
    public var bundleId: String
    public var contextReceiptId: String
    public var serializedHash: String
    public var compiledAt: String
    public var tokenCount: Int
    public var currentItemIds: [String]
    public var memoryItemIds: [String]
    public var evidenceItemIds: [String]
    public var includedLabels: [String]
    public var omissions: [String]
    public var confirmed: Bool
}

public struct Gate5ResponseErrorDTO: Codable, Sendable, Equatable {
    public var code: String
    public var message: String
}

public struct Gate5BackendPayloadDTO: Codable, Sendable, Equatable {
    public var admittedEvidenceIds: [String]?
    public var twoApplications: [String]?
    public var disclosure: Gate5DisclosureDTO?
    public var deliveryId: String?
    public var deliveryState: String?
    public var bundleId: String?
    public var serializedHash: String?
    public var eventTypes: [String]?
    public var streamChunks: [String]?
    public var bytesWritten: Int?
    public var expansionDisclosure: Gate5DisclosureDTO?
    public var reportHash: String?
    public var dispatch: Gate5FinalDispatchDTO?
    public var correction: Gate5FinalCorrectionDTO?
    public var contradiction: Gate5FinalContradictionDTO?
    public var deletion: Gate5FinalDeletionDTO?
}

public struct Gate5FinalDispatchDTO: Codable, Sendable, Equatable {
    public var successfulDeliveryCount: Int
    public var cancelledDeliveryState: String
    public var orderedStream: Bool
    public var exactAcknowledgement: Bool
    public var boundedExpansionNewReceipt: Bool
}

public struct Gate5FinalCorrectionDTO: Codable, Sendable, Equatable {
    public var laterReceiptHash: String
    public var laterMemoryIds: [String]
    public var changedLaterRecall: Bool
}

public struct Gate5FinalContradictionDTO: Codable, Sendable, Equatable {
    public var memoryIds: [String]
    public var status: String
}

public struct Gate5RestartRebuildDTO: Codable, Sendable, Equatable {
    public var journalFrontier: Int
    public var exactHits: Int
    public var ftsHits: Int
    public var relationHits: Int
    public var modelInputHits: Int
    public var memoryViewHits: Int
}

public struct Gate5ExternalCopyInventoryDTO: Codable, Sendable, Equatable {
    public var scope: String
    public var confirmedDeliveryIds: [String]
    public var possibleDeliveryIds: [String]
    public var notSentDeliveryIds: [String]
}

public struct Gate5FinalDeletionDTO: Codable, Sendable, Equatable {
    public var deletedClosureCount: Int
    public var deletionEpoch: Int
    public var raceBytesWritten: Int
    public var raceDeliveryState: String
    public var restartRebuild: Gate5RestartRebuildDTO
    public var externalCopyInventory: Gate5ExternalCopyInventoryDTO
}

public struct Gate5BackendResponseDTO: Codable, Sendable, Equatable {
    public var protocolVersion: String
    public var requestId: String
    public var operation: String
    public var outcome: String
    public var payload: Gate5BackendPayloadDTO
    public var error: Gate5ResponseErrorDTO?
}

private struct Gate5RequestPayloadDTO: Codable {
    var ingress: Gate5NativeIngressDTO? = nil
    var confirmed: Bool? = nil
    var previewId: String? = nil
    var previewHash: String? = nil
    var destinationId: String? = nil
    var sessionRef: String? = nil
    var workspaceRef: String? = nil
}

private struct Gate5RequestDTO: Codable {
    var protocolVersion: String = "locus.native_gate5.v2"
    var requestId: String
    var operation: String
    var payload: Gate5RequestPayloadDTO
}

public enum Gate5NativeIngressBuilder {
    private static let forbiddenBundles = Gate5SourcePolicy.codexBundleIdentifiers
        .union(Gate5SourcePolicy.locusBundleIdentifiers)
        .map { $0.lowercased() }

    public static func make(
        checkpoint: VisualCheckpointV1,
        graph: ReferentGraph,
        instruction: String
    ) throws -> Gate5NativeIngressDTO {
        guard !forbiddenBundles.contains(checkpoint.source.application.lowercased()) else {
            throw Gate5BackendProtocolError.excludedSource
        }
        let referents = graph.referents.sorted { $0.markOrder < $1.markOrder }
        guard referents.count == 2,
              Set(referents.map(\.source.application)).count == 2,
              referents.allSatisfy({ !forbiddenBundles.contains($0.source.application.lowercased()) })
        else {
            throw Gate5BackendProtocolError.invalidTwoAppGraph
        }
        let checkpointDTO = Gate5NativeEvidenceDTO(
            evidenceId: "locus:evidence:gate5-checkpoint",
            observationId: "locus:observation:gate5-checkpoint",
            sourceRef: "locus:source:gate5-checkpoint",
            sourceLocator: checkpoint.source.locator,
            applicationBundleId: checkpoint.source.application,
            occurredAt: checkpoint.source.occurredAt,
            content: checkpoint.content,
            contentEncoding: checkpoint.mimeType == .imagePNG ? "base64" : "plain_utf8",
            contentSha256: checkpoint.contentHash,
            modality: "visual_checkpoint",
            authorOrigin: "acquisition",
            authorityClass: "observation",
            transformationChain: ["ambientcore_visual_checkpoint_v1", "native_gate5_v2"]
        )
        let ids = ["a", "b"]
        let mapped = zip(ids, referents).map { suffix, referent in
            let text = referent.locator
            return Gate5NativeEvidenceDTO(
                evidenceId: "locus:evidence:gate5-referent-\(suffix)",
                observationId: "locus:observation:gate5-referent-\(suffix)",
                sourceRef: "locus:source:gate5-\(suffix == "a" ? "editor" : "terminal")",
                sourceLocator: text,
                applicationBundleId: referent.source.application,
                occurredAt: iso8601(referent.source.occurredAt),
                content: text,
                contentEncoding: "plain_utf8",
                contentSha256: AmbientHash.sha256(Data(text.utf8)),
                modality: referent.candidates.first?.role == "pixels" ? "pixels_only" : "selected_text",
                authorOrigin: "source",
                authorityClass: "source_statement",
                transformationChain: ["referent_graph_v1", "native_gate5_v2"]
            )
        }
        return Gate5NativeIngressDTO(
            interactionId: "locus:interaction:gate5-two-app",
            instruction: instruction,
            checkpoint: checkpointDTO,
            referents: mapped
        )
    }

    private static func iso8601(_ date: Date) -> String {
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return formatter.string(from: date)
    }
}

public enum Gate5DisclosureMapper {
    public static func spatial(
        _ dto: Gate5DisclosureDTO,
        confirmed: Bool
    ) throws -> DispatchDisclosure {
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        let compiledAt = formatter.date(from: dto.compiledAt)
            ?? ISO8601DateFormatter().date(from: dto.compiledAt)
        guard let compiledAt else { throw Gate5BackendProtocolError.malformedResponse }
        let receipt = ContextReceiptSummary(
            id: dto.contextReceiptId,
            destination: dto.destinationLabel,
            includedLabels: dto.includedLabels,
            omissions: dto.omissions,
            serializedHash: dto.serializedHash,
            compiledAt: compiledAt
        )
        let destination = AgentDestination(
            kind: .codex,
            workspaceLabel: dto.workspaceRef,
            connection: .simulatedAvailable,
            capabilities: [
                AgentCapabilityMock(id: "dispatch", label: "Deterministic dispatch", detail: "Fake local adapter only"),
                AgentCapabilityMock(id: "receipt", label: "Exact receipt acknowledgement", detail: "Session and hash bound"),
            ],
            routeNote: "Deterministic local fake; no agent API or network connection."
        )
        let shared = [
            SharedDisclosureItem(
                id: dto.destinationId,
                label: "Destination and workspace",
                detail: "\(dto.destinationLabel) · \(dto.workspaceRef)"
            ),
            SharedDisclosureItem(
                id: dto.previewId,
                label: "Action preview",
                detail: dto.actionPreview
            ),
        ] + dto.currentItemIds.enumerated().map { index, id in
            SharedDisclosureItem(id: id, label: "Current referent \(index + 1)", detail: "Current interaction")
        } + dto.memoryItemIds.enumerated().map { index, id in
            SharedDisclosureItem(id: id, label: "Older memory \(index + 1)", detail: "Cited durable memory")
        } + dto.evidenceItemIds.enumerated().map { index, id in
            SharedDisclosureItem(id: id, label: "Evidence \(index + 1)", detail: "Bounded cited excerpt")
        }
        return DispatchDisclosure(
            destination: destination,
            whatWillBeShared: shared,
            omissions: dto.omissions,
            receipt: receipt,
            confirmed: confirmed
        )
    }
}

public final class Gate5BackendClient {
    public static let maximumLineBytes = 64 * 1024

    private let transport: any Gate5BackendTransport
    private let encoder: JSONEncoder
    private let decoder: JSONDecoder
    private var serial = 0

    public init(transport: any Gate5BackendTransport) {
        self.transport = transport
        self.encoder = JSONEncoder()
        self.encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
        self.encoder.keyEncodingStrategy = .convertToSnakeCase
        self.decoder = JSONDecoder()
        self.decoder.keyDecodingStrategy = .convertFromSnakeCase
    }

    public func prepare(_ ingress: Gate5NativeIngressDTO) throws -> Gate5BackendResponseDTO {
        try send(operation: "prepare", payload: Gate5RequestPayloadDTO(ingress: ingress))
    }

    public func confirmDispatch(
        _ disclosure: Gate5DisclosureDTO,
        operation: String
    ) throws -> Gate5BackendResponseDTO {
        try send(
            operation: operation,
            payload: Gate5RequestPayloadDTO(
                ingress: nil,
                confirmed: true,
                previewId: disclosure.previewId,
                previewHash: disclosure.previewHash,
                destinationId: disclosure.destinationId,
                sessionRef: disclosure.sessionRef,
                workspaceRef: disclosure.workspaceRef
            )
        )
    }

    public func prepareCancel() throws -> Gate5BackendResponseDTO {
        try send(operation: "prepare_cancel", payload: Gate5RequestPayloadDTO())
    }

    public func finishCorrectness() throws -> Gate5BackendResponseDTO {
        try send(operation: "finish_correctness", payload: Gate5RequestPayloadDTO())
    }

    private func send(
        operation: String,
        payload: Gate5RequestPayloadDTO
    ) throws -> Gate5BackendResponseDTO {
        serial += 1
        let request = Gate5RequestDTO(
            requestId: "locus:request:gate5-native-\(String(format: "%03d", serial))",
            operation: operation,
            payload: payload
        )
        var line = try encoder.encode(request)
        line.append(0x0A)
        guard line.count <= Self.maximumLineBytes else {
            throw Gate5BackendProtocolError.requestTooLarge
        }
        let responseLine = try transport.exchange(requestLine: line)
        guard responseLine.count <= Self.maximumLineBytes else {
            throw Gate5BackendProtocolError.responseTooLarge
        }
        let response = try decoder.decode(Gate5BackendResponseDTO.self, from: responseLine)
        guard response.protocolVersion == "locus.native_gate5.v2" else {
            throw Gate5BackendProtocolError.malformedResponse
        }
        if response.outcome != "succeeded" {
            throw Gate5BackendProtocolError.denied(response.error?.code ?? "unknown")
        }
        return response
    }
}
