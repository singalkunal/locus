import AppKit
import OSLog
import QuartzCore
import SpatialLoopCore

final class OverlayCanvasView: NSView {
    let displayID: UInt32
    var scaleFactor: CGFloat
    var onMarkCommitted: (InkMark) -> Void
    var onEscape: () -> Void
    var onTab: () -> Void
    var onReturn: () -> Void

    private let inkLayer = CAShapeLayer()
    private let outlineLayer = CAShapeLayer()
    private let alternateLayer = CAShapeLayer()
    private var activeSamples: [InkSample] = []
    private var activeStartedAt: Date?
    private var committedMarks: [InkMark] = []
    private var inkSignpost: OSSignpostIntervalState?

    init(
        displayID: UInt32,
        scaleFactor: CGFloat,
        onMarkCommitted: @escaping (InkMark) -> Void,
        onEscape: @escaping () -> Void,
        onTab: @escaping () -> Void,
        onReturn: @escaping () -> Void
    ) {
        self.displayID = displayID
        self.scaleFactor = scaleFactor
        self.onMarkCommitted = onMarkCommitted
        self.onEscape = onEscape
        self.onTab = onTab
        self.onReturn = onReturn
        super.init(frame: .zero)
        wantsLayer = true
        layer?.backgroundColor = NSColor.clear.cgColor

        inkLayer.strokeColor = NSColor.systemBlue.withAlphaComponent(0.5).cgColor
        inkLayer.fillColor = NSColor.clear.cgColor
        inkLayer.lineWidth = 2.0
        inkLayer.lineCap = .round
        inkLayer.lineJoin = .round

        outlineLayer.strokeColor = NSColor.systemBlue.withAlphaComponent(0.65).cgColor
        outlineLayer.fillColor = NSColor.systemBlue.withAlphaComponent(0.05).cgColor
        outlineLayer.lineWidth = 1.25

        alternateLayer.strokeColor = NSColor.secondaryLabelColor.withAlphaComponent(0.4).cgColor
        alternateLayer.fillColor = NSColor.clear.cgColor
        alternateLayer.lineWidth = 1.0
        alternateLayer.lineDashPattern = [4, 3]

        layer?.addSublayer(alternateLayer)
        layer?.addSublayer(outlineLayer)
        layer?.addSublayer(inkLayer)
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) { fatalError("init(coder:) has not been implemented") }

    override var acceptsFirstResponder: Bool { true }
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }

    func becomeFirstResponderProxy() {
        window?.makeFirstResponder(self)
    }

    func resetTransientInk() {
        activeSamples = []
        activeStartedAt = nil
        committedMarks = []
        clearInkPath()
        outlineLayer.path = nil
        alternateLayer.path = nil
        outlineLayer.opacity = 0
        alternateLayer.opacity = 0
    }

    func render(
        marks: [InkMark],
        graph: ReferentGraph?,
        selectedIndex: Int,
        isStale: Bool,
        phase: InteractionPhase,
        inkOpacity: Double = 1,
        showRawInkStroke: Bool = true,
        showReferentHighlight: Bool = false,
        showAmbiguityOutlines: Bool = false
    ) {
        committedMarks = marks

        // Resolved / confirm UI must never paint InkDocument freehand geometry.
        let allowStroke = showRawInkStroke
            && (phase == .armed || phase == .attending)
            && !showReferentHighlight
        if allowStroke {
            redrawInk(opacity: inkOpacity, includeCommitted: true, includeActive: true)
        } else if !activeSamples.isEmpty && (phase == .armed || phase == .attending) {
            // In-progress gesture only.
            redrawInk(opacity: inkOpacity, includeCommitted: false, includeActive: true)
        } else {
            clearInkPath()
        }

        let candidates = graph?.referents.first?.candidates ?? []
        let selected = candidates.indices.contains(selectedIndex) ? candidates[selectedIndex] : candidates.first

        if showReferentHighlight, let selected {
            let tight = selected.outline.insetBy(dx: 1, dy: 1)
            let path = CGPath(
                roundedRect: tight,
                cornerWidth: 5,
                cornerHeight: 5,
                transform: nil
            )
            outlineLayer.path = path
            let stroke = isStale ? NSColor.systemOrange : NSColor.systemBlue
            outlineLayer.strokeColor = stroke.withAlphaComponent(0.55).cgColor
            outlineLayer.fillColor = stroke.withAlphaComponent(0.05).cgColor
            outlineLayer.lineWidth = 1.25
            outlineLayer.opacity = Float(max(0.25, min(inkOpacity, 0.55)))
        } else {
            outlineLayer.path = nil
            outlineLayer.opacity = 0
        }

        if showAmbiguityOutlines, candidates.count > 1 {
            let alt = CGMutablePath()
            for (index, candidate) in candidates.enumerated() where index != selectedIndex {
                alt.addRoundedRect(
                    in: candidate.outline.insetBy(dx: 1, dy: 1),
                    cornerWidth: 5,
                    cornerHeight: 5
                )
            }
            alternateLayer.path = alt
            alternateLayer.opacity = Float(max(0.2, min(inkOpacity, 0.35)))
        } else {
            alternateLayer.path = nil
            alternateLayer.opacity = 0
        }
    }

    override func mouseDown(with event: NSEvent) {
        let point = convert(event.locationInWindow, from: nil)
        activeStartedAt = Date()
        activeSamples = [InkSample(displayPoint: point, relativeSeconds: 0, pressure: Double(event.pressure))]
        inkSignpost = SpatialSignpost.beginInkWork()
        redrawInk(opacity: 0.85, includeCommitted: false, includeActive: true)
    }

    override func mouseDragged(with event: NSEvent) {
        guard let started = activeStartedAt else { return }
        let point = convert(event.locationInWindow, from: nil)
        activeSamples.append(
            InkSample(
                displayPoint: point,
                relativeSeconds: Date().timeIntervalSince(started),
                pressure: Double(event.pressure)
            )
        )
        redrawInk(opacity: 0.85, includeCommitted: false, includeActive: true)
    }

    override func mouseUp(with event: NSEvent) {
        defer {
            if let inkSignpost {
                SpatialSignpost.endInkWork(inkSignpost)
                self.inkSignpost = nil
            }
        }
        guard let started = activeStartedAt, !activeSamples.isEmpty else { return }
        if activeSamples.count > 1 {
            let point = convert(event.locationInWindow, from: nil)
            activeSamples.append(
                InkSample(
                    displayPoint: point,
                    relativeSeconds: Date().timeIntervalSince(started),
                    pressure: Double(event.pressure)
                )
            )
        }
        let kind = InkClassifier.classify(samples: activeSamples)
        let mark = InkMark(
            id: "mark-\(UUID().uuidString.prefix(8))",
            order: committedMarks.count,
            kind: kind,
            displayID: displayID,
            scaleFactor: scaleFactor,
            startedAt: started,
            samples: activeSamples,
            bounds: InkClassifier.bounds(of: activeSamples, padding: 4)
        )
        activeSamples = []
        activeStartedAt = nil
        onMarkCommitted(mark)
        // Do not keep painting the freehand after commit — session render decides.
        clearInkPath()
    }

    override func keyDown(with event: NSEvent) {
        switch event.keyCode {
        case 53: onEscape()
        case 48: onTab()
        case 36, 76: onReturn()
        default: break
        }
    }

    override func layout() {
        super.layout()
        inkLayer.frame = bounds
        outlineLayer.frame = bounds
        alternateLayer.frame = bounds
    }

    private func clearInkPath() {
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        inkLayer.path = nil
        inkLayer.opacity = 0
        inkLayer.isHidden = true
        CATransaction.commit()
    }

    private func redrawInk(opacity: Double, includeCommitted: Bool, includeActive: Bool) {
        let path = CGMutablePath()
        if includeCommitted {
            for mark in committedMarks {
                append(mark.samples, to: path, closed: mark.kind == .closedStroke)
            }
        }
        if includeActive, !activeSamples.isEmpty {
            append(activeSamples, to: path, closed: false)
        }
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        if path.isEmpty {
            inkLayer.path = nil
            inkLayer.opacity = 0
            inkLayer.isHidden = true
        } else {
            inkLayer.isHidden = false
            inkLayer.path = path
            inkLayer.opacity = Float(opacity)
        }
        CATransaction.commit()
    }

    private func append(_ samples: [InkSample], to path: CGMutablePath, closed: Bool) {
        guard let first = samples.first else { return }
        if samples.count == 1 {
            let r: CGFloat = 3
            path.addEllipse(in: CGRect(x: first.displayPoint.x - r, y: first.displayPoint.y - r, width: r * 2, height: r * 2))
            return
        }
        path.move(to: first.displayPoint)
        for sample in samples.dropFirst() {
            path.addLine(to: sample.displayPoint)
        }
        if closed {
            path.closeSubpath()
        }
    }
}
