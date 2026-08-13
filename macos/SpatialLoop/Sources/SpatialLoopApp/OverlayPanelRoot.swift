import AppKit
import SpatialLoopCore
import SpatialLoopUI
import SwiftUI

struct OverlayPanelModel {
    var presentation: ComposerPresentation = .forSession(
        phase: .idle,
        silentListening: false,
        didMockDispatch: false,
        isAmbiguous: false,
        isWrite: false,
        awaitingWriteConfirm: false,
        awaitingShareConfirm: false,
        hasDestination: false,
        selectedAgentName: nil,
        referentLabel: nil,
        memoryCount: 0,
        developerMode: false
    )
    var instruction: String = ""
    var destinations: [AgentDestination] = []
    var selectedDestination: AgentDestination?
    var candidates: [ReferentCandidate] = []
    var selectedIndex: Int = 0
    var receipt: ContextReceiptSummary?
    var writePreview: ActionPreview?
    var stream: [MockStreamChunk] = []
    var referentLabel: String?
    var isStale: Bool = false
    var debugPhase: String = ""
}

struct OverlayPanelRoot: View {
    @State private var instruction: String = ""
    var model: OverlayPanelModel
    var onInstructionChange: (String) -> Void
    var onSelectDestination: (CodingAgentKind) -> Void
    var onSelectCandidate: (Int) -> Void
    var onSend: () -> Void
    var onConfirmShare: () -> Void
    var onCancelShare: () -> Void
    var onConfirmWrite: () -> Void
    var onCancelWrite: () -> Void
    var onStop: () -> Void
    var onRequestKeyFocus: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: SpatialChrome.space2) {
            // One product card only — referent lives in Shared link / highlight, not a second chip.
            AnchoredComposerView(
                presentation: model.presentation,
                instruction: Binding(
                    get: { instruction.isEmpty ? model.instruction : instruction },
                    set: { instruction = $0; onInstructionChange($0) }
                ),
                destinations: model.destinations,
                selectedDestination: model.selectedDestination,
                candidates: model.candidates,
                selectedCandidateIndex: model.selectedIndex,
                receipt: model.receipt,
                writePreview: model.writePreview,
                stream: model.stream,
                onSelectDestination: onSelectDestination,
                onSelectCandidate: onSelectCandidate,
                onSend: onSend,
                onConfirmShare: onConfirmShare,
                onCancelShare: onCancelShare,
                onConfirmWrite: onConfirmWrite,
                onCancelWrite: onCancelWrite,
                onStop: onStop,
                onRequestKeyFocus: onRequestKeyFocus
            )

            if model.presentation.showDebugInspector {
                Text(model.debugPhase)
                    .font(.system(.caption2, design: .monospaced))
                    .foregroundStyle(.secondary)
                    .padding(SpatialChrome.space2)
                    .background(.thinMaterial, in: RoundedRectangle(cornerRadius: SpatialChrome.radiusControl, style: .continuous))
            }
        }
        .frame(width: model.presentation.preferredCardWidth, alignment: .topLeading)
        .frame(
            maxHeight: model.presentation.showShareConfirmation
                ? ConfirmShareLayoutContract.expandedHostHeight
                : model.presentation.maxCardHeight,
            alignment: .topLeading
        )
        .onAppear { instruction = model.instruction }
        .onChange(of: model.instruction) { value in
            instruction = value
        }
    }
}
