import AmbientCore
import ApplicationServices
import CoreGraphics
import Foundation

/// How selection evidence was obtained — pixels-only is an honest fallback, not silent AX success.
public enum SelectionEvidenceMode: String, Codable, Sendable, Equatable {
    case accessibilitySelection
    case accessibilityDocument
    case pixelsOnlyFallback
}

public struct SelectionEvidenceSnapshot: Codable, Sendable, Equatable {
    public var mode: SelectionEvidenceMode
    public var applicationBundleID: String
    public var documentLabel: String?
    public var selectedText: String?
    public var bounds: CGRect
    public var honestLimitation: String?

    public init(
        mode: SelectionEvidenceMode,
        applicationBundleID: String,
        documentLabel: String?,
        selectedText: String?,
        bounds: CGRect,
        honestLimitation: String?
    ) {
        self.mode = mode
        self.applicationBundleID = applicationBundleID
        self.documentLabel = documentLabel
        self.selectedText = selectedText
        self.bounds = bounds
        self.honestLimitation = honestLimitation
    }
}

public protocol SelectionEvidenceResolving: Sendable {
    func resolve(
        bundleID: String,
        preferredBounds: CGRect,
        accessibilityTrusted: Bool
    ) -> SelectionEvidenceSnapshot
}

/// Synthetic resolver used by Verify — exercises AX-success and pixels-only paths without live AX.
public struct SyntheticSelectionEvidenceResolver: SelectionEvidenceResolving {
    public var forcePixelsOnly: Bool

    public init(forcePixelsOnly: Bool = false) {
        self.forcePixelsOnly = forcePixelsOnly
    }

    public func resolve(
        bundleID: String,
        preferredBounds: CGRect,
        accessibilityTrusted: Bool
    ) -> SelectionEvidenceSnapshot {
        if forcePixelsOnly || !accessibilityTrusted {
            return SelectionEvidenceSnapshot(
                mode: .pixelsOnlyFallback,
                applicationBundleID: bundleID,
                documentLabel: nil,
                selectedText: nil,
                bounds: preferredBounds,
                honestLimitation: "Accessibility unavailable or untrusted — pixels-only crop; no AX selection or document text."
            )
        }
        if bundleID.contains("preview") || bundleID.contains("design") {
            return SelectionEvidenceSnapshot(
                mode: .pixelsOnlyFallback,
                applicationBundleID: bundleID,
                documentLabel: "Canvas surface",
                selectedText: nil,
                bounds: preferredBounds,
                honestLimitation: "Target exposes weak Accessibility — honest pixels-only evidence."
            )
        }
        return SelectionEvidenceSnapshot(
            mode: .accessibilitySelection,
            applicationBundleID: bundleID,
            documentLabel: "SyntheticDocument.swift",
            selectedText: "selected rate-limit helper",
            bounds: preferredBounds,
            honestLimitation: nil
        )
    }
}

/// Live probe: reads AX capability without prompting; prefers real selection/document text when present.
public struct LiveSelectionEvidenceResolver: SelectionEvidenceResolving {
    private let capabilityProbe: any AccessibilityCapabilityProbing

    public init(capabilityProbe: any AccessibilityCapabilityProbing = SystemAccessibilityCapabilityProbe()) {
        self.capabilityProbe = capabilityProbe
    }

    public func resolve(
        bundleID: String,
        preferredBounds: CGRect,
        accessibilityTrusted: Bool
    ) -> SelectionEvidenceSnapshot {
        let capability = capabilityProbe.capability()
        let trusted = accessibilityTrusted && capability == .trusted
        guard trusted else {
            return SelectionEvidenceSnapshot(
                mode: .pixelsOnlyFallback,
                applicationBundleID: bundleID,
                documentLabel: nil,
                selectedText: nil,
                bounds: preferredBounds,
                honestLimitation: "Accessibility not trusted — pixels-only fallback; selection/document text not claimed."
            )
        }

        let ax = SystemAccessibilitySelectionReader.currentEvidence(preferredBounds: preferredBounds)
        if let selected = ax.selectedText, !selected.isEmpty {
            return SelectionEvidenceSnapshot(
                mode: .accessibilitySelection,
                applicationBundleID: bundleID,
                documentLabel: ax.documentLabel,
                selectedText: selected,
                bounds: ax.bounds ?? preferredBounds,
                honestLimitation: nil
            )
        }
        if let document = ax.documentLabel, !document.isEmpty {
            return SelectionEvidenceSnapshot(
                mode: .accessibilityDocument,
                applicationBundleID: bundleID,
                documentLabel: document,
                selectedText: nil,
                bounds: ax.bounds ?? preferredBounds,
                honestLimitation: "AX trusted; no selected text — document/title evidence only."
            )
        }
        return SelectionEvidenceSnapshot(
            mode: .pixelsOnlyFallback,
            applicationBundleID: bundleID,
            documentLabel: nil,
            selectedText: nil,
            bounds: preferredBounds,
            honestLimitation: "AX trusted but no selection/document attributes available — honest pixels-only fallback."
        )
    }
}

/// Best-effort focused-element reader. Never fabricates text; returns nil fields when AX is empty.
enum SystemAccessibilitySelectionReader {
    struct RawEvidence {
        var selectedText: String?
        var documentLabel: String?
        var bounds: CGRect?
    }

    static func currentEvidence(preferredBounds: CGRect) -> RawEvidence {
        var result = RawEvidence(selectedText: nil, documentLabel: nil, bounds: preferredBounds)
        let system = AXUIElementCreateSystemWide()
        var focusedObject: AnyObject?
        let focusedStatus = AXUIElementCopyAttributeValue(
            system,
            kAXFocusedUIElementAttribute as CFString,
            &focusedObject
        )
        guard focusedStatus == .success, let focused = focusedObject else {
            return result
        }
        let element = focused as! AXUIElement

        if let selected = copyStringAttribute(element, kAXSelectedTextAttribute as CFString),
           !selected.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            result.selectedText = selected
        }

        if let title = copyStringAttribute(element, kAXTitleAttribute as CFString), !title.isEmpty {
            result.documentLabel = title
        } else if let value = copyStringAttribute(element, kAXValueAttribute as CFString),
                  result.selectedText == nil,
                  value.count < 120 {
            result.documentLabel = value
        } else if let desc = copyStringAttribute(element, kAXDescriptionAttribute as CFString), !desc.isEmpty {
            result.documentLabel = desc
        }

        if let frame = copyFrame(element) {
            result.bounds = frame
        }
        return result
    }

    private static func copyStringAttribute(_ element: AXUIElement, _ attribute: CFString) -> String? {
        var value: AnyObject?
        let status = AXUIElementCopyAttributeValue(element, attribute, &value)
        guard status == .success else { return nil }
        if let string = value as? String { return string }
        return nil
    }

    private static func copyFrame(_ element: AXUIElement) -> CGRect? {
        var positionValue: AnyObject?
        var sizeValue: AnyObject?
        guard AXUIElementCopyAttributeValue(element, kAXPositionAttribute as CFString, &positionValue) == .success,
              AXUIElementCopyAttributeValue(element, kAXSizeAttribute as CFString, &sizeValue) == .success,
              let positionRef = positionValue,
              let sizeRef = sizeValue
        else {
            return nil
        }

        var origin = CGPoint.zero
        var size = CGSize.zero
        // AXValueGetValue is the supported bridge for CGPoint/CGSize AX values.
        guard AXValueGetValue(positionRef as! AXValue, .cgPoint, &origin),
              AXValueGetValue(sizeRef as! AXValue, .cgSize, &size)
        else {
            return nil
        }
        return CGRect(origin: origin, size: size)
    }
}
