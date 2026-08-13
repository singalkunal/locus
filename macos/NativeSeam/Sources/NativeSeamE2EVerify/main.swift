import AmbientCore
import CoreGraphics
import Foundation
import NativeSeam
import SpatialLoopCore

private enum VerifyError: Error {
    case invalidArguments
    case backendLaunch
    case backendEOF
    case backendFailure(String)
}

private final class ProcessJSONLTransport: Gate5BackendTransport {
    private let process = Process()
    private let input = Pipe()
    private let output = Pipe()
    private let errors = Pipe()
    private(set) var transcript = Data()

    init(repositoryRoot: URL, workRoot: URL) throws {
        process.executableURL = URL(fileURLWithPath: "/usr/bin/env")
        process.arguments = [
            "uv", "run", "--project", "backend", "python", "-m",
            "locus.cli.fixture_gate5_e2e", "--serve", "--root", workRoot.path,
        ]
        process.currentDirectoryURL = repositoryRoot
        process.standardInput = input
        process.standardOutput = output
        process.standardError = errors
        try process.run()
        guard process.isRunning else { throw VerifyError.backendLaunch }
    }

    func exchange(requestLine: Data) throws -> Data {
        transcript.append(requestLine)
        try input.fileHandleForWriting.write(contentsOf: requestLine)
        var response = Data()
        while response.last != 0x0A {
            guard let byte = try output.fileHandleForReading.read(upToCount: 1), !byte.isEmpty else {
                throw VerifyError.backendEOF
            }
            response.append(byte)
            if response.count > Gate5BackendClient.maximumLineBytes {
                throw Gate5BackendProtocolError.responseTooLarge
            }
        }
        transcript.append(response)
        return response
    }

    func shutdown() throws {
        try input.fileHandleForWriting.close()
        process.waitUntilExit()
        if process.terminationStatus != 0 {
            let data = try errors.fileHandleForReading.readToEnd() ?? Data()
            let message = String(data: data.prefix(512), encoding: .utf8) ?? "backend failed"
            throw VerifyError.backendFailure(message)
        }
    }
}

@main
enum NativeSeamE2EVerify {
    static func main() async {
        var failures = 0
        func expect(_ condition: @autoclosure () -> Bool, _ message: String) {
            if condition() {
                print("ok: \(message)")
            } else {
                fputs("FAIL: \(message)\n", stderr)
                failures += 1
            }
        }

        do {
            let repositoryRoot = try parseRepositoryRoot()
            let workRoot = repositoryRoot
                .appendingPathComponent("macos/NativeSeam/.build", isDirectory: true)
                .appendingPathComponent("gate5-e2e-runtime-\(ProcessInfo.processInfo.processIdentifier)", isDirectory: true)
            try FileManager.default.createDirectory(
                at: workRoot,
                withIntermediateDirectories: true,
                attributes: [.posixPermissions: 0o700]
            )

            let excludedCodexCanary = "EXCLUDED-CODEX-BOUNDARY-CANARY"
            let excludedLocusCanary = "EXCLUDED-LOCUS-BOUNDARY-CANARY"
            let session = Gate5NativeSession()
            await session.start()
            let codex = await session.submit(
                Gate5Fixtures.eligibleCandidate(
                    id: "codex-boundary-canary",
                    bundleID: "com.openai.codex",
                    pid: 701,
                    content: Data(excludedCodexCanary.utf8),
                    sequence: 10
                )
            )
            let locus = await session.submit(
                Gate5Fixtures.eligibleCandidate(
                    id: "locus-boundary-canary",
                    bundleID: "com.locus.app",
                    pid: 702,
                    content: Data(excludedLocusCanary.utf8),
                    sequence: 11
                )
            )
            expect(codex == .excluded(ruleID: "denied-bundle"), "Codex canary excluded before serialization")
            expect(locus == .excluded(ruleID: "locus-self"), "Locus canary excluded before serialization")
            let excludedCheckpointCount = await session.admittedCheckpointCount()
            expect(excludedCheckpointCount == 0, "excluded canaries never enter checkpoint sink")

            let eligible = await session.submit(
                Gate5Fixtures.eligibleCandidate(
                    sequence: 20,
                    monotonicNanoseconds: 2_000_000_000
                )
            )
            if case .enqueued = eligible {
                expect(true, "eligible checkpoint admitted by native policy")
            } else {
                expect(false, "eligible checkpoint admitted by native policy")
            }
            await session.finish()
            guard let checkpoint = await session.sink.admittedCheckpoints().first else {
                throw VerifyError.backendFailure("eligible checkpoint unavailable")
            }

            let occurredAt = Date(timeIntervalSince1970: 1_786_579_260)
            let editorEvidence = SelectionEvidenceSnapshot(
                mode: .accessibilitySelection,
                applicationBundleID: "com.example.editor",
                documentLabel: "SyntheticEditor.swift",
                selectedText: "selected rate-limit helper",
                bounds: CGRect(x: 120, y: 240, width: 180, height: 36),
                honestLimitation: nil
            )
            let terminalEvidence = SelectionEvidenceSnapshot(
                mode: .accessibilitySelection,
                applicationBundleID: "com.example.terminal",
                documentLabel: "SyntheticTerminal",
                selectedText: "selected rate-limit destination",
                bounds: CGRect(x: 420, y: 300, width: 160, height: 28),
                honestLimitation: nil
            )
            let graph = TwoAppReferentGraphBuilder.build(
                appABundle: editorEvidence.applicationBundleID,
                appBBundle: terminalEvidence.applicationBundleID,
                evidenceA: editorEvidence,
                evidenceB: terminalEvidence,
                occurredAt: occurredAt
            )
            expect(TwoAppReferentGraphBuilder.preservesTwoApps(graph), "two-app ReferentGraph crosses app switch intact")

            let ingress = try Gate5NativeIngressBuilder.make(
                checkpoint: checkpoint,
                graph: graph,
                instruction: "Apply the earlier rate-limit pattern to the current synthetic destination."
            )
            expect(ingress.referents.count == 2, "native ingress keeps exactly two referents")
            expect(ingress.checkpoint.contentSha256.hasPrefix("sha256:"), "checkpoint integrity crosses native seam")
            expect(ingress.referents.allSatisfy { $0.occurredAt.contains("T") && $0.contentSha256.hasPrefix("sha256:") }, "referent time and integrity cross native seam")

            let transport = try ProcessJSONLTransport(
                repositoryRoot: repositoryRoot,
                workRoot: workRoot
            )
            let client = Gate5BackendClient(transport: transport)
            let prepared = try client.prepare(ingress)
            guard let disclosureDTO = prepared.payload.disclosure else {
                throw Gate5BackendProtocolError.malformedResponse
            }
            let disclosure = try Gate5DisclosureMapper.spatial(disclosureDTO, confirmed: false)
            expect(disclosure.whatWillBeShared.filter { $0.label.hasPrefix("Current referent") }.count == 2, "disclosure separates two current referents")
            expect(disclosure.whatWillBeShared.contains { $0.label.hasPrefix("Older memory") }, "disclosure separates older memory from current context")
            expect(disclosure.receipt.serializedHash == disclosureDTO.serializedHash, "SpatialLoop receipt preserves immutable backend hash")
            expect(disclosureDTO.tokenCount <= 4000, "compiled ContextBundle stays within 4,000 tokens")

            let dispatched = try client.confirmDispatch(disclosureDTO, operation: "confirm_dispatch")
            expect(dispatched.payload.deliveryState == "successful", "exact acknowledged dispatch persists successful")
            expect(
                dispatched.payload.eventTypes?.prefix(7) == [
                    "discovered", "connected", "session_started", "workspace_selected",
                    "turn_started", "answer_delta", "answer_delta",
                ],
                "fake capability lifecycle and stream chunks are ordered"
            )
            guard let expansionDTO = dispatched.payload.expansionDisclosure else {
                throw Gate5BackendProtocolError.malformedResponse
            }
            expect(expansionDTO.serializedHash != disclosureDTO.serializedHash, "bounded expansion receives a new bundle and receipt")
            let expanded = try client.confirmDispatch(expansionDTO, operation: "confirm_expansion")
            expect(expanded.payload.deliveryState == "successful", "confirmed bounded expansion is exactly acknowledged")

            let cancelPrepared = try client.prepareCancel()
            guard let cancelDTO = cancelPrepared.payload.disclosure else {
                throw Gate5BackendProtocolError.malformedResponse
            }
            let cancelled = try client.confirmDispatch(cancelDTO, operation: "confirm_cancel")
            expect(cancelled.payload.deliveryState == "indeterminate", "cancelled post-byte turn remains possible copy")
            expect(cancelled.payload.eventTypes?.last == "cancelled", "cancel stops stream without a later chunk or acknowledgement")

            let final = try client.finishCorrectness()
            expect(final.payload.reportHash?.hasPrefix("sha256:") == true, "backend fixture returns deterministic report hash")
            expect(final.payload.correction?.changedLaterRecall == true, "user correction changes later governed recall")
            expect(final.payload.contradiction?.status == "disputed", "unresolved contradiction stays disputed")
            if let deletion = final.payload.deletion {
                expect(deletion.raceBytesWritten == 0 && deletion.raceDeliveryState == "not_sent", "deletion race is not_sent before first byte")
                expect(deletion.restartRebuild.exactHits == 0, "restart/rebuild has zero exact hits")
                expect(deletion.restartRebuild.ftsHits == 0, "restart/rebuild has zero FTS hits")
                expect(deletion.restartRebuild.relationHits == 0, "restart/rebuild has zero relation hits")
                expect(deletion.restartRebuild.modelInputHits == 0, "restart/rebuild has zero model-input hits")
                expect(deletion.externalCopyInventory.confirmedDeliveryIds.count == 2, "external-copy accounting retains confirmed deliveries")
                expect(deletion.externalCopyInventory.possibleDeliveryIds.count == 1, "external-copy accounting retains cancelled possible copy")
                expect(deletion.externalCopyInventory.notSentDeliveryIds.count == 1, "external-copy accounting retains not-sent race")
                expect(deletion.externalCopyInventory.scope == "delivery_level_only", "inventory avoids unsupported item/destination claims")
            } else {
                expect(false, "final deletion report is present")
            }

            try transport.shutdown()
            let canaries = [Data(excludedCodexCanary.utf8), Data(excludedLocusCanary.utf8)]
            expect(canaries.allSatisfy { transport.transcript.range(of: $0) == nil }, "excluded canary never crosses stdio process boundary")
            let leakedToStorage = try containsAny(canaries, under: workRoot)
            expect(!leakedToStorage, "excluded canary absent from database and local fixture artifacts")

            if failures > 0 {
                fputs("\n\(failures) NativeSeamE2EVerify failure(s)\n", stderr)
                exit(1)
            }
            print("\nNativeSeamE2EVerify: all checks passed")
        } catch {
            fputs("FAIL: NativeSeamE2EVerify error: \(error)\n", stderr)
            exit(1)
        }
    }

    private static func parseRepositoryRoot() throws -> URL {
        let arguments = Array(CommandLine.arguments.dropFirst())
        guard arguments.count == 2, arguments[0] == "--repository-root" else {
            fputs("usage: NativeSeamE2EVerify --repository-root <locus-root>\n", stderr)
            throw VerifyError.invalidArguments
        }
        let root = URL(fileURLWithPath: arguments[1], isDirectory: true).standardizedFileURL
        guard FileManager.default.fileExists(atPath: root.appendingPathComponent("backend/pyproject.toml").path) else {
            throw VerifyError.invalidArguments
        }
        return root
    }

    private static func containsAny(_ needles: [Data], under root: URL) throws -> Bool {
        guard let enumerator = FileManager.default.enumerator(
            at: root,
            includingPropertiesForKeys: [.isRegularFileKey],
            options: [.skipsHiddenFiles]
        ) else { return false }
        for case let url as URL in enumerator {
            let values = try url.resourceValues(forKeys: [.isRegularFileKey])
            guard values.isRegularFile == true else { continue }
            let data = try Data(contentsOf: url, options: [.mappedIfSafe])
            if needles.contains(where: { data.range(of: $0) != nil }) { return true }
        }
        return false
    }
}
