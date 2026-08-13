import SpatialLoopCore
import SwiftUI

public struct ReceiptView: View {
    public var receipt: ContextReceiptSummary
    public var compact: Bool
    /// Technical details must never open by default on the confirm surface.
    public var technicalExpandedByDefault: Bool
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var technicalExpanded: Bool

    public init(
        receipt: ContextReceiptSummary,
        compact: Bool = true,
        technicalExpandedByDefault: Bool = false
    ) {
        self.receipt = receipt
        self.compact = compact
        self.technicalExpandedByDefault = technicalExpandedByDefault
        _technicalExpanded = State(initialValue: technicalExpandedByDefault)
    }

    public var body: some View {
        VStack(alignment: .leading, spacing: SpatialChrome.space2) {
            if !compact {
                Label("Context receipt", systemImage: "doc.text.magnifyingglass")
                    .font(.headline)
                    .accessibilityAddTraits(.isHeader)
            }

            // Human-readable destination only — never lead with mock:// or hashes.
            LabeledContent("Agent", value: friendlyDestination(receipt.destination))
            LabeledContent("Included", value: receipt.includedLabels.joined(separator: ", "))

            if !receipt.omissions.isEmpty {
                Text("Not shared: \(receipt.omissions.joined(separator: ", "))")
                    .font(.caption2)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }

            DisclosureGroup("Technical details", isExpanded: $technicalExpanded) {
                VStack(alignment: .leading, spacing: 4) {
                    Text(receipt.destination)
                        .font(.system(.caption2, design: .monospaced))
                        .textSelection(.enabled)
                        .lineLimit(2)
                        .truncationMode(.middle)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    Text(receipt.serializedHash)
                        .font(.system(.caption2, design: .monospaced))
                        .textSelection(.enabled)
                        .lineLimit(3)
                        .truncationMode(.middle)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityLabel("Serialized hash")
                }
                .padding(.top, 4)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .font(.caption2)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(compact ? 0 : SpatialChrome.space3)
        .animation(reduceMotion ? nil : .easeOut(duration: SpatialChrome.animationShort), value: receipt.id)
        .onAppear {
            // Re-assert collapsed when this surface is (re)presented.
            if !technicalExpandedByDefault {
                technicalExpanded = false
            }
        }
    }

    private func friendlyDestination(_ raw: String) -> String {
        if raw.hasPrefix("mock://") {
            let kind = String(raw.dropFirst("mock://".count))
            return CodingAgentKind(rawValue: kind)?.displayName ?? kind
        }
        return raw
    }
}

public struct HistoryView: View {
    public var entries: [HistoryEntry]
    public var onSelect: ((HistoryEntry) -> Void)?

    public init(entries: [HistoryEntry], onSelect: ((HistoryEntry) -> Void)? = nil) {
        self.entries = entries
        self.onSelect = onSelect
    }

    public var body: some View {
        List(entries) { entry in
            Button {
                onSelect?(entry)
            } label: {
                VStack(alignment: .leading, spacing: 4) {
                    Text(entry.title)
                        .font(.body.weight(.semibold))
                        .foregroundStyle(.primary)
                    Text(entry.summary)
                        .font(.callout)
                        .foregroundStyle(.secondary)
                    Text(entry.occurredAt.formatted(date: .abbreviated, time: .shortened))
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityHint(entry.receiptId == nil ? "Cancelled session" : "Has context receipt")
        }
        .listStyle(.inset)
        .frame(minWidth: 360, minHeight: 280)
        .navigationTitle("History")
    }
}
