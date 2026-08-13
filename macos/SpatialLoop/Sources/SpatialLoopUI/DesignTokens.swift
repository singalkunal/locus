import AppKit
import SwiftUI

/// Single native token system for SpatialLoop surfaces.
/// Prefer system materials + SF Pro; no mixed ad-hoc glass/solid cards.
public enum SpatialChrome {
    // MARK: Layout
    public static let space1: CGFloat = 4
    public static let space2: CGFloat = 8
    public static let space3: CGFloat = 12
    public static let space4: CGFloat = 16
    public static let space5: CGFloat = 20
    public static let space6: CGFloat = 24

    public static let radiusControl: CGFloat = 8
    public static let radiusCard: CGFloat = 12
    public static let radiusChip: CGFloat = 8

    /// Compact anchored composer — product card, not a dashboard.
    public static let composerMinWidth: CGFloat = 360
    public static let composerIdealWidth: CGFloat = 400
    public static let composerMaxWidth: CGFloat = 440
    public static let composerMaxHeight: CGFloat = 260
    public static let onboardingWidth: CGFloat = 380
    public static let onboardingHeight: CGFloat = 248

    /// Legacy aliases used by overlay constraints / presentation.
    public static let cornerRadius: CGFloat = radiusCard
    public static let composerWidth: CGFloat = composerIdealWidth
    public static let panelWidth: CGFloat = composerIdealWidth

    // MARK: Motion
    public static let animationShort: Double = 0.16
    public static let animationMedium: Double = 0.22

    // MARK: Ink (AppKit CGColors for CA layers)
    public enum Ink {
        public static let strokeWidthActive: CGFloat = 2.0
        public static let strokeWidthResolved: CGFloat = 1.5
        public static let highlightCorner: CGFloat = 6
        public static let fillAlpha: CGFloat = 0.06
        public static let strokeAlphaActive: CGFloat = 0.55
        public static let strokeAlphaResolved: CGFloat = 0.70
    }

    public struct Palette {
        public let ink: Color
        public let inkSecondary: Color
        public let inkTertiary: Color
        public let accent: Color
        public let warning: Color
        public let danger: Color
        public let outlinePrimary: Color
        public let outlineAlternate: Color
        public let glassStroke: Color
        public let fieldFill: Color
        public let link: Color

        public static let light = Palette(
            ink: Color(nsColor: .labelColor),
            inkSecondary: Color(nsColor: .secondaryLabelColor),
            inkTertiary: Color(nsColor: .tertiaryLabelColor),
            accent: Color(nsColor: .controlAccentColor),
            warning: Color(nsColor: .systemOrange),
            danger: Color(nsColor: .systemRed),
            outlinePrimary: Color(nsColor: .systemBlue).opacity(0.85),
            outlineAlternate: Color(nsColor: .secondaryLabelColor).opacity(0.55),
            glassStroke: Color.primary.opacity(0.08),
            fieldFill: Color.primary.opacity(0.05),
            link: Color(nsColor: .linkColor)
        )

        public static let dark = Palette(
            ink: Color(nsColor: .labelColor),
            inkSecondary: Color(nsColor: .secondaryLabelColor),
            inkTertiary: Color(nsColor: .tertiaryLabelColor),
            accent: Color(nsColor: .controlAccentColor),
            warning: Color(nsColor: .systemOrange),
            danger: Color(nsColor: .systemRed),
            outlinePrimary: Color(nsColor: .systemBlue).opacity(0.9),
            outlineAlternate: Color(nsColor: .secondaryLabelColor).opacity(0.5),
            glassStroke: Color.white.opacity(0.12),
            fieldFill: Color.white.opacity(0.08),
            link: Color(nsColor: .linkColor)
        )
    }

    public static func palette(for scheme: ColorScheme) -> Palette {
        scheme == .dark ? .dark : .light
    }

    public static func composerWidth(forDisplayWidth displayWidth: CGFloat) -> CGFloat {
        if displayWidth < 1360 { return composerMinWidth }
        if displayWidth < 1500 { return composerIdealWidth }
        return min(composerMaxWidth, 420)
    }
}

/// One shared elevated surface — HUD material + hairline + soft shadow.
public struct SpatialSurfaceModifier: ViewModifier {
    var padding: CGFloat
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    public init(padding: CGFloat = SpatialChrome.space3) {
        self.padding = padding
    }

    public func body(content: Content) -> some View {
        content
            .padding(padding)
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
                        radius: reduceMotion ? 0 : 8,
                        y: reduceMotion ? 0 : 2
                    )
            }
    }
}

public extension View {
    func spatialSurface(padding: CGFloat = SpatialChrome.space3) -> some View {
        modifier(SpatialSurfaceModifier(padding: padding))
    }

    /// Alias kept for call sites — all cards share one material path.
    func spatialGlassPanel(compact: Bool = true) -> some View {
        spatialSurface(padding: compact ? SpatialChrome.space3 : SpatialChrome.space4)
    }
}
