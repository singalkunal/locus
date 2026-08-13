import SpatialLoopCore
import SwiftUI

/// Compact agent chip + menu — never a four-card grid on the primary surface.
public struct AgentChipMenu: View {
    public var destinations: [AgentDestination]
    public var selected: AgentDestination?
    public var onSelect: (CodingAgentKind) -> Void

    @Environment(\.colorScheme) private var colorScheme

    public init(
        destinations: [AgentDestination],
        selected: AgentDestination?,
        onSelect: @escaping (CodingAgentKind) -> Void
    ) {
        self.destinations = destinations
        self.selected = selected
        self.onSelect = onSelect
    }

    public var body: some View {
        Menu {
            ForEach(destinations) { destination in
                Button {
                    onSelect(destination.kind)
                } label: {
                    Label(destination.kind.displayName, systemImage: destination.kind.symbolName)
                }
            }
        } label: {
            HStack(spacing: 6) {
                Image(systemName: selected?.kind.symbolName ?? "arrow.triangle.branch")
                Text(selected?.kind.displayName ?? "Agent")
                    .font(.callout.weight(.semibold))
                Image(systemName: "chevron.up.chevron.down")
                    .font(.caption2)
                    .foregroundStyle(SpatialChrome.palette(for: colorScheme).inkSecondary)
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 6)
            .background(
                RoundedRectangle(cornerRadius: SpatialChrome.radiusChip, style: .continuous)
                    .fill(SpatialChrome.palette(for: colorScheme).fieldFill)
            )
        }
        .menuStyle(.borderlessButton)
        .accessibilityLabel("Selected agent \(selected?.kind.displayName ?? "none")")
        .accessibilityHint("Choose Codex, Claude Code, Cursor, or Hermes. Mock route only.")
    }
}

/// Subtle Shared link; details live behind progressive disclosure.
public struct SharingSummaryRow: View {
    public var summary: SharingSummaryLine
    public var receipt: ContextReceiptSummary?
    public var onOpen: (() -> Void)?

    @Environment(\.colorScheme) private var colorScheme

    public init(summary: SharingSummaryLine, receipt: ContextReceiptSummary?, onOpen: (() -> Void)? = nil) {
        self.summary = summary
        self.receipt = receipt
        self.onOpen = onOpen
    }

    public var body: some View {
        Button {
            onOpen?()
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
    }
}

/// Focused write confirmation shown only at send time.
public struct WriteConfirmSheet: View {
    public var preview: ActionPreview
    public var onConfirm: () -> Void
    public var onCancel: () -> Void

    @Environment(\.colorScheme) private var colorScheme

    public init(preview: ActionPreview, onConfirm: @escaping () -> Void, onCancel: @escaping () -> Void) {
        self.preview = preview
        self.onConfirm = onConfirm
        self.onCancel = onCancel
    }

    public var body: some View {
        VStack(alignment: .leading, spacing: SpatialChrome.space3) {
            Label("Confirm write", systemImage: "pencil.and.outline")
                .font(.headline)
                .foregroundStyle(SpatialChrome.palette(for: colorScheme).warning)
            Text(preview.visibleTarget)
                .font(.callout.weight(.semibold))
            Text(preview.visibleEffect)
                .font(.caption)
                .foregroundStyle(SpatialChrome.palette(for: colorScheme).inkSecondary)
                .fixedSize(horizontal: false, vertical: true)
            Text("Nothing is written in this demo.")
                .font(.caption2)
                .foregroundStyle(SpatialChrome.palette(for: colorScheme).inkTertiary)
            HStack {
                Button("Back", action: onCancel)
                    .keyboardShortcut(.cancelAction)
                Spacer()
                Button(ComposerNextAction.confirmWrite.buttonTitle, action: onConfirm)
                    .keyboardShortcut(.defaultAction)
                    .buttonStyle(.borderedProminent)
            }
        }
        .spatialSurface()
        .accessibilityElement(children: .contain)
    }
}
