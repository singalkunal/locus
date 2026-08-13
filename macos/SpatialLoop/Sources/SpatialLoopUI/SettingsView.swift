import SpatialLoopCore
import SwiftUI

public struct SettingsView: View {
    @AppStorage("spatialloop.demoWritePreview") private var preferWritePreview = false
    @AppStorage("spatialloop.useLocalKeyFallback") private var useLocalKeyFallback = true
    @AppStorage("spatialloop.defaultAgentKind") private var defaultAgentKind = "codex"
    @AppStorage("spatialloop.developerMode") private var developerMode = false
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.colorScheme) private var colorScheme

    public var onClose: (() -> Void)?

    public init(onClose: (() -> Void)? = nil) {
        self.onClose = onClose
    }

    public var body: some View {
        VStack(alignment: .leading, spacing: SpatialChrome.space4) {
            Text("Settings")
                .font(.title3.weight(.semibold))
                .accessibilityAddTraits(.isHeader)

            Group {
                Toggle("Prefer write confirmation demo", isOn: $preferWritePreview)
                    .accessibilityHint("When on, Send shows a write confirmation. Nothing is executed.")
                Toggle("Use local key fallback", isOn: $useLocalKeyFallback)
                Picker("Default agent", selection: $defaultAgentKind) {
                    Text("None (choose each time)").tag("")
                    ForEach(CodingAgentKind.allCases) { kind in
                        Text(kind.displayName).tag(kind.rawValue)
                    }
                }
                Toggle("Developer mode", isOn: $developerMode)
                    .accessibilityHint("Shows debug labels. Off by default.")
            }
            .toggleStyle(.switch)

            Divider()

            VStack(alignment: .leading, spacing: SpatialChrome.space3) {
                Text("Permissions")
                    .font(.headline)
                labeledRow(
                    symbol: "accessibility",
                    title: "Accessibility",
                    detail: "Optional for global ⌃⇧Space. Practice works with a local fallback."
                )
                labeledRow(
                    symbol: "rectangle.dashed.badge.record",
                    title: "Screen Recording",
                    detail: "Not requested — no live capture in this package."
                )
                labeledRow(
                    symbol: "mic.slash",
                    title: "Microphone",
                    detail: "Silent mock only. Raw audio and keystrokes are never captured."
                )
            }

            HStack {
                Text(reduceMotion ? "Reduce Motion on" : "Reduce Motion off")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                Spacer()
                Text(colorScheme == .dark ? "Dark" : "Light")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }

            if onClose != nil {
                HStack {
                    Spacer()
                    Button("Close") { onClose?() }
                        .keyboardShortcut(.cancelAction)
                }
            }
        }
        .padding(SpatialChrome.space5)
        .frame(minWidth: 400, minHeight: 400, alignment: .topLeading)
        .background(.regularMaterial)
    }

    @ViewBuilder
    private func labeledRow(symbol: String, title: String, detail: String) -> some View {
        HStack(alignment: .top, spacing: SpatialChrome.space2) {
            Image(systemName: symbol)
                .frame(width: 18)
                .foregroundStyle(.secondary)
            VStack(alignment: .leading, spacing: 2) {
                Text(title).font(.callout.weight(.semibold))
                Text(detail)
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .accessibilityElement(children: .combine)
    }
}
