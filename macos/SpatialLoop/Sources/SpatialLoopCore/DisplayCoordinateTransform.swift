import CoreGraphics
import Foundation

/// Deterministic display coordinate transforms for Retina and mixed-scale layouts.
///
/// Coordinate spaces:
/// - `displayPoints`: AppKit points on one display (origin bottom-left of that display frame).
/// - `globalPoints`: AppKit global points (`NSEvent.mouseLocation` space).
/// - `pixelSpace`: physical pixels on that display (`points * scaleFactor`).
/// - `normalized`: Vision-style [0,1] × [0,1] with origin top-left of the display.
public struct DisplayDescriptor: Codable, Sendable, Equatable, Identifiable {
    public var id: UInt32
    public var frameGlobalPoints: CGRect
    public var scaleFactor: CGFloat
    public var name: String

    public init(id: UInt32, frameGlobalPoints: CGRect, scaleFactor: CGFloat, name: String) {
        self.id = id
        self.frameGlobalPoints = frameGlobalPoints
        self.scaleFactor = scaleFactor
        self.name = name
    }
}

public enum GeometryConversionError: Error, Equatable, Sendable {
    case pointOutsideDisplay
    case unknownDisplay
}

public struct DisplayCoordinateTransform: Sendable {
    public var displays: [DisplayDescriptor]

    public init(displays: [DisplayDescriptor]) {
        self.displays = displays
    }

    public func display(containingGlobalPoint point: CGPoint) -> DisplayDescriptor? {
        displays.first { $0.frameGlobalPoints.contains(point) }
            ?? displays.min(by: { distance($0.frameGlobalPoints, point) < distance($1.frameGlobalPoints, point) })
    }

    public func display(id: UInt32) throws -> DisplayDescriptor {
        guard let found = displays.first(where: { $0.id == id }) else {
            throw GeometryConversionError.unknownDisplay
        }
        return found
    }

    public func globalToDisplayPoints(_ global: CGPoint, displayID: UInt32) throws -> CGPoint {
        let display = try display(id: displayID)
        return CGPoint(
            x: global.x - display.frameGlobalPoints.origin.x,
            y: global.y - display.frameGlobalPoints.origin.y
        )
    }

    public func displayPointsToGlobal(_ local: CGPoint, displayID: UInt32) throws -> CGPoint {
        let display = try display(id: displayID)
        return CGPoint(
            x: local.x + display.frameGlobalPoints.origin.x,
            y: local.y + display.frameGlobalPoints.origin.y
        )
    }

    public func displayPointsToPixels(_ local: CGPoint, displayID: UInt32) throws -> CGPoint {
        let display = try display(id: displayID)
        return CGPoint(x: local.x * display.scaleFactor, y: local.y * display.scaleFactor)
    }

    public func pixelsToDisplayPoints(_ pixels: CGPoint, displayID: UInt32) throws -> CGPoint {
        let display = try display(id: displayID)
        guard display.scaleFactor > 0 else { return pixels }
        return CGPoint(x: pixels.x / display.scaleFactor, y: pixels.y / display.scaleFactor)
    }

    /// Normalized Vision-like coordinates: origin top-left, y down, unit square of the display.
    public func displayPointsToNormalized(_ local: CGPoint, displayID: UInt32) throws -> CGPoint {
        let display = try display(id: displayID)
        let width = max(display.frameGlobalPoints.width, 1)
        let height = max(display.frameGlobalPoints.height, 1)
        return CGPoint(
            x: local.x / width,
            y: 1 - (local.y / height)
        )
    }

    public func normalizedToDisplayPoints(_ normalized: CGPoint, displayID: UInt32) throws -> CGPoint {
        let display = try display(id: displayID)
        return CGPoint(
            x: normalized.x * display.frameGlobalPoints.width,
            y: (1 - normalized.y) * display.frameGlobalPoints.height
        )
    }

    public func roundTripPreservesGlobal(
        _ global: CGPoint,
        displayID: UInt32,
        tolerance: CGFloat = 0.001
    ) throws -> Bool {
        let local = try globalToDisplayPoints(global, displayID: displayID)
        let pixels = try displayPointsToPixels(local, displayID: displayID)
        let backLocal = try pixelsToDisplayPoints(pixels, displayID: displayID)
        let normalized = try displayPointsToNormalized(backLocal, displayID: displayID)
        let fromNormalized = try normalizedToDisplayPoints(normalized, displayID: displayID)
        let backGlobal = try displayPointsToGlobal(fromNormalized, displayID: displayID)
        return abs(backGlobal.x - global.x) <= tolerance && abs(backGlobal.y - global.y) <= tolerance
    }

    private func distance(_ rect: CGRect, _ point: CGPoint) -> CGFloat {
        let dx = max(0, max(rect.minX - point.x, point.x - rect.maxX))
        let dy = max(0, max(rect.minY - point.y, point.y - rect.maxY))
        return hypot(dx, dy)
    }
}
