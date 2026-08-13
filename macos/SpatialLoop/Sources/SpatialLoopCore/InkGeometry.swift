import CoreGraphics
import Foundation

/// Mark kinds preserved exactly; stroke classification never discards original geometry.
public enum MarkKind: String, Codable, Sendable, Equatable {
    case point
    case openStroke
    case closedStroke
}

public struct InkSample: Codable, Sendable, Equatable {
    /// Point in display-local AppKit points (origin bottom-left of that display).
    public var displayPoint: CGPoint
    /// Monotonic timestamp relative to mark start, seconds.
    public var relativeSeconds: TimeInterval
    public var pressure: Double

    public init(displayPoint: CGPoint, relativeSeconds: TimeInterval, pressure: Double = 1) {
        self.displayPoint = displayPoint
        self.relativeSeconds = relativeSeconds
        self.pressure = pressure
    }
}

public struct InkMark: Codable, Sendable, Equatable, Identifiable {
    public var id: String
    public var order: Int
    public var kind: MarkKind
    public var displayID: UInt32
    public var scaleFactor: CGFloat
    public var startedAt: Date
    public var samples: [InkSample]
    /// Axis-aligned bounds in display points.
    public var bounds: CGRect

    public init(
        id: String,
        order: Int,
        kind: MarkKind,
        displayID: UInt32,
        scaleFactor: CGFloat,
        startedAt: Date,
        samples: [InkSample],
        bounds: CGRect
    ) {
        self.id = id
        self.order = order
        self.kind = kind
        self.displayID = displayID
        self.scaleFactor = scaleFactor
        self.startedAt = startedAt
        self.samples = samples
        self.bounds = bounds
    }
}

public enum InkClassifier {
    /// Closing distance as a fraction of path length (and absolute floor in points).
    public static func classify(samples: [InkSample], closeTolerancePoints: CGFloat = 12) -> MarkKind {
        guard samples.count >= 2 else { return .point }
        if samples.count < 6 { return .openStroke }
        guard let first = samples.first, let last = samples.last else { return .point }
        let dx = last.displayPoint.x - first.displayPoint.x
        let dy = last.displayPoint.y - first.displayPoint.y
        let closeDistance = hypot(dx, dy)
        let pathLength = pathLengthPoints(samples)
        let relativeClose = pathLength > 0 ? closeDistance / pathLength : 1
        if closeDistance <= closeTolerancePoints && relativeClose <= 0.18 && pathLength >= 40 {
            return .closedStroke
        }
        return .openStroke
    }

    public static func pathLengthPoints(_ samples: [InkSample]) -> CGFloat {
        guard samples.count > 1 else { return 0 }
        var length: CGFloat = 0
        for index in 1..<samples.count {
            let a = samples[index - 1].displayPoint
            let b = samples[index].displayPoint
            length += hypot(b.x - a.x, b.y - a.y)
        }
        return length
    }

    public static func bounds(of samples: [InkSample], padding: CGFloat = 0) -> CGRect {
        guard let first = samples.first else { return .null }
        var minX = first.displayPoint.x
        var maxX = first.displayPoint.x
        var minY = first.displayPoint.y
        var maxY = first.displayPoint.y
        for sample in samples.dropFirst() {
            minX = min(minX, sample.displayPoint.x)
            maxX = max(maxX, sample.displayPoint.x)
            minY = min(minY, sample.displayPoint.y)
            maxY = max(maxY, sample.displayPoint.y)
        }
        return CGRect(
            x: minX - padding,
            y: minY - padding,
            width: max(1, maxX - minX) + padding * 2,
            height: max(1, maxY - minY) + padding * 2
        )
    }
}

/// Ordered mark list that preserves insertion order for multi-mark Attention Sessions.
public struct InkDocument: Codable, Sendable, Equatable {
    public private(set) var marks: [InkMark]

    public init(marks: [InkMark] = []) {
        self.marks = marks.sorted { $0.order < $1.order }
    }

    public mutating func append(_ mark: InkMark) {
        var copy = mark
        copy.order = marks.count
        marks.append(copy)
        marks.sort { $0.order < $1.order }
    }

    public var orderedIDs: [String] {
        marks.map(\.id)
    }
}
