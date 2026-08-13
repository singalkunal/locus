import SpatialLoopCore
import SwiftUI

/// Primary anchored product card: question → agent → Send → Shared link.
/// Confirm / answer states replace the composer in the same card bounds.
public struct AnchoredComposerView: View {
    public var presentation: ComposerPresentation
    public var instruction: Binding<String>
    public var destinations: [AgentDestination]
    public var selectedDestination: AgentDestination?
    public var candidates: [ReferentCandidate]
    public var selectedCandidateIndex: Int
    public var receipt: ContextReceiptSummary?
    public var writePreview: ActionPreview?
    public var stream: [MockStreamChunk]
    public var onSelectDestination: (CodingAgentKind) -> Void
    public var onSelectCandidate: (Int) -> Void
    public var onSend: () -> Void
    public var onConfirmShare: () -> Void
    public var onCancelShare: () -> Void
    public var onConfirmWrite: () -> Void
    public var onCancelWrite: () -> Void
    public var onStop: () -> Void
    public var onRequestKeyFocus: () -> Void

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.colorScheme) private var colorScheme
    @FocusState private var instructionFocused: Bool
    @State private var showSharedDetails = false

    public init(
        presentation: ComposerPresentation,
        instruction: Binding<String>,
        destinations: [AgentDestination],
        selectedDestination: AgentDestination?,
        candidates: [ReferentCandidate],
        selectedCandidateIndex: Int,
        receipt: ContextReceiptSummary?,
        writePreview: ActionPreview?,
        stream: [MockStreamChunk],
        onSelectDestination: @escaping (CodingAgentKind) -> Void,
        onSelectCandidate: @escaping (Int) -> Void,
        onSend: @escaping () -> Void,
        onConfirmShare: @escaping () -> Void,
        onCancelShare: @escaping () -> Void,
        onConfirmWrite: @escaping () -> Void,
        onCancelWrite: @escaping () -> Void,
        onStop: @escaping () -> Void,
        onRequestKeyFocus: @escaping () -> Void
    ) {
        self.presentation = presentation
        self.instruction = instruction
        self.destinations = destinations
        self.selectedDestination = selectedDestination
        self.candidates = candidates
        self.selectedCandidateIndex = selectedCandidateIndex
        self.receipt = receipt
        self.writePreview = writePreview
        self.stream = stream
        self.onSelectDestination = onSelectDestination
        self.onSelectCandidate = onSelectCandidate
        self.onSend = onSend
        self.onConfirmShare = onConfirmShare
        self.onCancelShare = onCancelShare
        self.onConfirmWrite = onConfirmWrite
        self.onCancelWrite = onCancelWrite
        self.onStop = onStop
        self.onRequestKeyFocus = onRequestKeyFocus
    }

    public var body: some View {
        Group {
            if presentation.showWriteConfirmation, let writePreview {
                WriteConfirmSheet(
                    preview: writePreview,
                    onConfirm: onConfirmWrite,
                    onCancel: onCancelWrite
                )
            } else if presentation.showShareConfirmation {
                ConfirmShareCard(
                    presentation: presentation,
                    receipt: receipt,
                    onConfirmShare: onConfirmShare,
                    onCancelShare: onCancelShare,
                    startExpanded: false
                )
                // Force fresh collapsed state every time confirm is presented.
                .id("confirm-\(receipt?.id ?? "none")-\(presentation.showShareConfirmation)")
            } else if presentation.showStreamCard {
                streamCard
            } else if presentation.showAnchoredComposer {
                composerCard
            }
        }
        .frame(width: presentation.preferredCardWidth, alignment: .topLeading)
        .frame(maxHeight: presentation.showShareConfirmation
               ? ConfirmShareLayoutContract.expandedHostHeight
               : presentation.maxCardHeight,
               alignment: .topLeading)
        .animation(reduceMotion ? nil : .easeOut(duration: SpatialChrome.animationShort), value: presentation.stage)
        .onAppear { requestFocusIfNeeded() }
        .onChange(of: presentation.needsKeyFocus) { needed in
            if needed { requestFocusIfNeeded() }
        }
        .popover(isPresented: $showSharedDetails, arrowEdge: .bottom) {
            sharedDetailsPopover
        }
    }

    private var composerCard: some View {
        VStack(alignment: .leading, spacing: SpatialChrome.space3) {
            if presentation.showListeningIndicator {
                Label("Listening (silent mock)", systemImage: "mic.slash.fill")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(SpatialChrome.palette(for: colorScheme).inkSecondary)
            }

            TextField("Ask about this…", text: instruction)
                .textFieldStyle(.plain)
                .font(.body)
                .padding(.horizontal, SpatialChrome.space2)
                .padding(.vertical, 9)
                .background(
                    RoundedRectangle(cornerRadius: SpatialChrome.radiusControl, style: .continuous)
                        .fill(SpatialChrome.palette(for: colorScheme).fieldFill)
                )
                .focused($instructionFocused)
                .onTapGesture {
                    onRequestKeyFocus()
                    instructionFocused = true
                }
                .accessibilityLabel("Question")
                .accessibilityHint("Type what you want to ask about the marked selection.")

            if presentation.showAlternativeChips, candidates.count > 1 {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: SpatialChrome.space2) {
                        ForEach(Array(candidates.enumerated()), id: \.element.id) { index, candidate in
                            Button {
                                onSelectCandidate(index)
                            } label: {
                                Text("\(index + 1)·\(shortLabel(candidate.label))")
                                    .font(.caption2.weight(.semibold))
                                    .padding(.horizontal, SpatialChrome.space2)
                                    .padding(.vertical, SpatialChrome.space1)
                                    .background(
                                        RoundedRectangle(cornerRadius: SpatialChrome.radiusChip, style: .continuous)
                                            .fill(index == selectedCandidateIndex
                                                ? Color.accentColor.opacity(0.18)
                                                : SpatialChrome.palette(for: colorScheme).fieldFill)
                                    )
                            }
                            .buttonStyle(.plain)
                            .accessibilityLabel("Candidate \(index + 1): \(candidate.label)")
                        }
                    }
                }
            }

            HStack(alignment: .center, spacing: SpatialChrome.space2) {
                if presentation.showAgentChip {
                    AgentChipMenu(
                        destinations: destinations,
                        selected: selectedDestination,
                        onSelect: onSelectDestination
                    )
                }

                Spacer(minLength: 0)

                primaryActionControl
            }

            if presentation.showSharingSummary, let summary = presentation.sharingSummary {
                Button {
                    showSharedDetails = summary.isLink
                } label: {
                    Text(summary.text)
                        .font(.caption)
                        .foregroundStyle(summary.isLink
                            ? SpatialChrome.palette(for: colorScheme).link
                            : SpatialChrome.palette(for: colorScheme).inkSecondary)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .multilineTextAlignment(.leading)
                }
                .buttonStyle(.plain)
                .disabled(!summary.isLink)
                .accessibilityLabel(summary.text)
                .accessibilityHint(summary.isLink ? "Shows what will be shared" : "")
            }
        }
        .spatialSurface()
    }

    private var streamCard: some View {
        VStack(alignment: .leading, spacing: SpatialChrome.space2) {
            HStack(spacing: SpatialChrome.space2) {
                Label(selectedDestination?.kind.displayName ?? "Answer", systemImage: "text.bubble")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(SpatialChrome.palette(for: colorScheme).inkSecondary)
                Spacer()
                Button(GuidedCopy.stopLabel, action: onStop)
                    .keyboardShortcut(.cancelAction)
                    .controlSize(.small)
            }
            Text(stream.map(\.text).joined())
                .font(.callout)
                .frame(maxWidth: .infinity, alignment: .leading)
                .lineLimit(10)
                .fixedSize(horizontal: false, vertical: true)
            Text("Esc to dismiss")
                .font(.caption2)
                .foregroundStyle(SpatialChrome.palette(for: colorScheme).inkTertiary)
        }
        .spatialSurface()
        .accessibilityElement(children: .contain)
        .accessibilityLabel("Answer from \(selectedDestination?.kind.displayName ?? "agent")")
    }

    @ViewBuilder
    private var primaryActionControl: some View {
        switch presentation.nextAction {
        case .send:
            Button(GuidedCopy.sendLabel, action: onSend)
                .keyboardShortcut(.defaultAction)
                .buttonStyle(.borderedProminent)
                .controlSize(.regular)
                .accessibilityHint("Opens a short confirmation of what will be shared, then sends.")
        case .chooseAgent:
            Text("Choose an agent")
                .font(.caption)
                .foregroundStyle(SpatialChrome.palette(for: colorScheme).inkSecondary)
        case .mark:
            Text("Draw or click to mark")
                .font(.caption)
                .foregroundStyle(SpatialChrome.palette(for: colorScheme).inkSecondary)
        default:
            EmptyView()
        }
    }

    private var sharedDetailsPopover: some View {
        VStack(alignment: .leading, spacing: SpatialChrome.space2) {
            Text(GuidedCopy.whatIsShared)
                .font(.headline)
            if let receipt {
                ReceiptView(receipt: receipt, compact: true)
            } else {
                Text("Selection and related memories for this mark.")
                    .font(.callout)
                    .foregroundStyle(.secondary)
            }
        }
        .padding(SpatialChrome.space4)
        .frame(width: 320)
    }

    private func requestFocusIfNeeded() {
        guard presentation.needsKeyFocus else { return }
        onRequestKeyFocus()
        instructionFocused = true
    }

    private func shortLabel(_ label: String) -> String {
        if label.count <= 18 { return label }
        return String(label.prefix(16)) + "…"
    }
}

public struct StatusChipView: View {
    public var title: String
    public var detail: String
    public var isStale: Bool

    public init(title: String, detail: String, isStale: Bool) {
        self.title = title
        self.detail = detail
        self.isStale = isStale
    }

    public var body: some View {
        HStack(spacing: 6) {
            Image(systemName: isStale ? "exclamationmark.triangle.fill" : "scope")
            Text(title)
                .font(.caption.weight(.semibold))
                .lineLimit(1)
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 6)
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: SpatialChrome.radiusChip, style: .continuous))
        .accessibilityLabel("\(title). \(detail)")
    }
}

public struct MockStreamView: View {
    public var chunks: [MockStreamChunk]
    public var phaseLabel: String
    public var silentListening: Bool

    public init(chunks: [MockStreamChunk], phaseLabel: String, silentListening: Bool) {
        self.chunks = chunks
        self.phaseLabel = phaseLabel
        self.silentListening = silentListening
    }

    public var body: some View {
        VStack(alignment: .leading, spacing: SpatialChrome.space2) {
            Text(phaseLabel).font(.caption.weight(.semibold))
            Text(chunks.map(\.text).joined()).font(.callout)
        }
        .spatialSurface()
    }
}

public struct ActionPreviewView: View {
    public var preview: ActionPreview
    public var gateReason: String?
    public var onApprove: () -> Void
    public var onDeny: () -> Void

    public init(
        preview: ActionPreview,
        gateReason: String? = nil,
        onApprove: @escaping () -> Void,
        onDeny: @escaping () -> Void
    ) {
        self.preview = preview
        self.gateReason = gateReason
        self.onApprove = onApprove
        self.onDeny = onDeny
    }

    public var body: some View {
        WriteConfirmSheet(preview: preview, onConfirm: onApprove, onCancel: onDeny)
    }
}
