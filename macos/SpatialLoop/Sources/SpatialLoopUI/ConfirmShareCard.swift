import SpatialLoopCore
import SwiftUI

/// Confirm-share surface with pinned footer.
/// Default state fits without scrolling; expanded details scroll in a bounded region only.
public struct ConfirmShareCard: View {
    public var presentation: ComposerPresentation
    public var receipt: ContextReceiptSummary?
    public var onConfirmShare: () -> Void
    public var onCancelShare: () -> Void
    /// When true, start expanded (tests only). Production always passes false.
    public var startExpanded: Bool
    public var onExpandedChanged: ((Bool) -> Void)?

    @Environment(\.colorScheme) private var colorScheme
    @State private var whatIsSharedExpanded: Bool

    public init(
        presentation: ComposerPresentation,
        receipt: ContextReceiptSummary?,
        onConfirmShare: @escaping () -> Void,
        onCancelShare: @escaping () -> Void,
        startExpanded: Bool = false,
        onExpandedChanged: ((Bool) -> Void)? = nil
    ) {
        self.presentation = presentation
        self.receipt = receipt
        self.onConfirmShare = onConfirmShare
        self.onCancelShare = onCancelShare
        self.startExpanded = startExpanded
        self.onExpandedChanged = onExpandedChanged
        // Explicit Bool state — never DisclosureGroup default expansion.
        _whatIsSharedExpanded = State(initialValue: startExpanded)
    }

    public var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            VStack(alignment: .leading, spacing: SpatialChrome.space3) {
                Text(GuidedCopy.confirmShareTitle)
                    .font(.headline)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityAddTraits(.isHeader)

                Text(presentation.sharingSummary?.text
                     ?? GuidedCopy.sharedLink(selectionLabel: "selection", memoryCount: 2))
                    .font(.callout)
                    .foregroundStyle(SpatialChrome.palette(for: colorScheme).inkSecondary)
                    .lineLimit(2)
                    .fixedSize(horizontal: false, vertical: true)

                // Explicit toggle — macOS DisclosureGroup was opening by default and clipping the footer.
                Button {
                    whatIsSharedExpanded.toggle()
                    onExpandedChanged?(whatIsSharedExpanded)
                } label: {
                    HStack(spacing: 6) {
                        Text(GuidedCopy.whatIsShared)
                            .font(.caption.weight(.semibold))
                        Spacer(minLength: 0)
                        Image(systemName: "chevron.right")
                            .font(.caption2.weight(.semibold))
                            .rotationEffect(.degrees(whatIsSharedExpanded ? 90 : 0))
                    }
                    .foregroundStyle(SpatialChrome.palette(for: colorScheme).ink)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityLabel(GuidedCopy.whatIsShared)
                .accessibilityValue(whatIsSharedExpanded ? "Expanded" : "Collapsed")
                .accessibilityHint("Shows optional sharing details. Actions stay available below.")

                if whatIsSharedExpanded {
                    ScrollView(.vertical, showsIndicators: true) {
                        Group {
                            if let receipt {
                                ReceiptView(
                                    receipt: receipt,
                                    compact: true,
                                    technicalExpandedByDefault: false
                                )
                            } else {
                                Text("Selection and related memories for this mark.")
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.top, SpatialChrome.space1)
                    }
                    .frame(maxHeight: ConfirmShareLayoutContract.detailsScrollMaxHeight)
                    .accessibilityLabel("Sharing details")
                }
            }
            .frame(maxWidth: .infinity, alignment: .topLeading)

            // Non-scrolling pinned footer — always visible in default and expanded states.
            Divider()
                .padding(.top, SpatialChrome.space3)
                .padding(.bottom, SpatialChrome.space2)

            HStack {
                Button("Back", action: onCancelShare)
                    .keyboardShortcut(.cancelAction)
                    .accessibilityLabel("Back")
                Spacer(minLength: SpatialChrome.space2)
                Button(ComposerNextAction.confirmShare.buttonTitle, action: onConfirmShare)
                    .keyboardShortcut(.defaultAction)
                    .buttonStyle(.borderedProminent)
                    .accessibilityLabel(ComposerNextAction.confirmShare.buttonTitle)
            }
            .padding(.bottom, 2)
        }
        .padding(.horizontal, SpatialChrome.space3)
        .padding(.top, SpatialChrome.space3)
        .padding(.bottom, SpatialChrome.space3)
        .frame(width: presentation.preferredCardWidth, alignment: .topLeading)
        .background {
            RoundedRectangle(cornerRadius: SpatialChrome.radiusCard, style: .continuous)
                .fill(.regularMaterial)
                .overlay {
                    RoundedRectangle(cornerRadius: SpatialChrome.radiusCard, style: .continuous)
                        .strokeBorder(
                            SpatialChrome.palette(for: colorScheme).glassStroke,
                            lineWidth: 1
                        )
                }
                .shadow(
                    color: .black.opacity(colorScheme == .dark ? 0.22 : 0.08),
                    radius: 8,
                    y: 2
                )
        }
        .accessibilityElement(children: .contain)
        .onAppear {
            if !startExpanded {
                whatIsSharedExpanded = false
            }
            onExpandedChanged?(whatIsSharedExpanded)
        }
    }
}
