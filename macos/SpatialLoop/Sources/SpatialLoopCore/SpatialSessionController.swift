import CoreGraphics
import Foundation

/// Focus restoration bookkeeping for Escape dismissal without Dock activation theft.
public struct FocusReturnState: Equatable, Sendable {
    public var previousBundleIdentifier: String?
    public var previousPID: pid_t?
    public var overlayWasActive: Bool

    public static let empty = FocusReturnState(
        previousBundleIdentifier: nil,
        previousPID: nil,
        overlayWasActive: false
    )

    public init(previousBundleIdentifier: String?, previousPID: pid_t?, overlayWasActive: Bool) {
        self.previousBundleIdentifier = previousBundleIdentifier
        self.previousPID = previousPID
        self.overlayWasActive = overlayWasActive
    }
}

/// Coordinates pure session logic used by the AppKit shell and unit tests.
public final class SpatialSessionController: @unchecked Sendable {
    public private(set) var machine: InteractionStateMachine
    public private(set) var ink: InkDocument
    public private(set) var graph: ReferentGraph?
    public private(set) var receipt: ContextReceiptSummary?
    public private(set) var disclosure: DispatchDisclosure?
    public private(set) var actionPreview: ActionPreview?
    public private(set) var streamChunks: [MockStreamChunk]
    public private(set) var focusReturn: FocusReturnState
    public private(set) var silentMockListening: Bool
    public private(set) var lastGateDecision: DispatchGate.Decision?
    public private(set) var availableDestinations: [AgentDestination]
    public private(set) var selectedDestination: AgentDestination?
    public private(set) var didMockDispatch: Bool
    public private(set) var awaitingWriteConfirm: Bool
    public private(set) var awaitingShareConfirm: Bool
    public var instructionText: String
    public var developerMode: Bool
    public private(set) var acceptsTextEntry: Bool

    public let classifier: ShortcutClassifier
    public let dispatchGate: DispatchGate
    public var preferWriteDemo: Bool
    /// Optional mock default applied when an interaction arms; still requires disclosure confirmation.
    public var defaultAgentKind: CodingAgentKind?

    private var shortcutDownAt: Date?
    private var holdEngaged = false

    public init(
        classifier: ShortcutClassifier = ShortcutClassifier(),
        dispatchGate: DispatchGate = DispatchGate(),
        preferWriteDemo: Bool = false,
        defaultAgentKind: CodingAgentKind? = SyntheticFixtures.optionalDefaultKind(),
        developerMode: Bool = false
    ) {
        self.machine = InteractionStateMachine()
        self.ink = InkDocument()
        self.graph = nil
        self.receipt = nil
        self.disclosure = nil
        self.actionPreview = nil
        self.streamChunks = []
        self.focusReturn = .empty
        self.silentMockListening = false
        self.lastGateDecision = nil
        self.availableDestinations = SyntheticFixtures.allAgentDestinations
        self.selectedDestination = nil
        self.didMockDispatch = false
        self.awaitingWriteConfirm = false
        self.awaitingShareConfirm = false
        self.instructionText = ""
        self.developerMode = developerMode
        self.acceptsTextEntry = false
        self.classifier = classifier
        self.dispatchGate = dispatchGate
        self.preferWriteDemo = preferWriteDemo
        self.defaultAgentKind = defaultAgentKind
    }

    public var phase: InteractionPhase { machine.snapshot.phase }
    public var mode: InteractionMode? { machine.snapshot.mode }
    public var snapshot: InteractionSnapshot { machine.snapshot }

    public var isAmbiguous: Bool {
        (graph?.referents.first?.candidates.count ?? 0) > 1
    }

    public var primaryMarkBounds: CGRect? {
        ink.marks.last?.bounds
    }

    /// Synthetic related-memory count for the Shared link (not live retrieval).
    public var sharedMemoryCount: Int {
        // Demo package: selection + two related memories from fixtures.
        graph == nil ? 0 : 2
    }

    public func presentation(displayWidth: CGFloat = ComposerPresentation.standardDisplayWidth) -> ComposerPresentation {
        ComposerPresentation.forSession(
            phase: phase,
            silentListening: silentMockListening,
            didMockDispatch: didMockDispatch,
            isAmbiguous: isAmbiguous,
            isWrite: actionPreview?.isWrite == true,
            awaitingWriteConfirm: awaitingWriteConfirm,
            awaitingShareConfirm: awaitingShareConfirm,
            hasDestination: selectedDestination != nil,
            selectedAgentName: selectedDestination?.kind.displayName,
            referentLabel: graph?.referents.first?.locator,
            memoryCount: sharedMemoryCount,
            developerMode: developerMode,
            displayWidth: displayWidth
        )
    }

    public func notePriorFocus(bundleID: String?, pid: pid_t?) {
        focusReturn = FocusReturnState(
            previousBundleIdentifier: bundleID,
            previousPID: pid,
            overlayWasActive: true
        )
    }

    public func beginShortcut(at date: Date = Date()) {
        // Every Attention Session starts with zero prior marks/layers from session state.
        clearTransientGeometry(keepFocusReturn: true)
        shortcutDownAt = date
        holdEngaged = false
        silentMockListening = false
        streamChunks = []
        didMockDispatch = false
        awaitingShareConfirm = false
        awaitingWriteConfirm = false
        acceptsTextEntry = false
        machine.send(.shortcutDown(at: date))
        applyOptionalDefaultDestination()
        lastGateDecision = nil
    }

    public func pollHoldEngagement(now: Date = Date(), pointerTravel: Double = 0) {
        guard let down = shortcutDownAt, machine.snapshot.phase == .armed, !holdEngaged else { return }
        if classifier.shouldEngageHold(downAt: down, now: now, pointerTravelPoints: pointerTravel) {
            holdEngaged = true
            machine.applyClassifiedMode(.holdToTalk)
            silentMockListening = true
            machine.send(.instructionReady)
        }
    }

    public func endShortcut(at date: Date = Date(), pointerTravel: Double = 0, cancelled: Bool = false) {
        defer { shortcutDownAt = nil }
        guard let down = shortcutDownAt else { return }
        let outcome = classifier.classify(
            downAt: down,
            upAt: date,
            pointerTravelPoints: pointerTravel,
            cancelled: cancelled
        )
        switch outcome {
        case .cancelled:
            clearTransientGeometry(keepFocusReturn: true)
            machine.send(.escape)
            silentMockListening = false
            holdEngaged = false
            acceptsTextEntry = false
        case .tap:
            holdEngaged = false
            silentMockListening = false
            machine.applyClassifiedMode(.latchedDrawType)
            machine.send(.shortcutUp(at: date))
            acceptsTextEntry = true
        case .hold:
            if !holdEngaged {
                machine.applyClassifiedMode(.holdToTalk)
                silentMockListening = true
            }
            silentMockListening = false
            holdEngaged = false
            if machine.snapshot.markCount == 0 {
                seedDemoMarkIfNeeded()
            }
            prepareReadyForDisclosure()
            acceptsTextEntry = true
        }
    }

    public func addMark(_ mark: InkMark) {
        ink.append(mark)
        machine.send(.firstMark)
        if machine.snapshot.mode == nil {
            machine.applyClassifiedMode(.latchedDrawType)
        }
        acceptsTextEntry = true
    }

    public func handleReturn() {
        guard machine.snapshot.mode == .latchedDrawType else { return }
        if machine.snapshot.markCount == 0 {
            seedDemoMarkIfNeeded()
        }
        if machine.snapshot.phase == .attending || machine.snapshot.phase == .resolving {
            prepareReadyForDisclosure()
        }
        machine.send(.returnKey)
        _ = requestSend()
    }

    public func handleEscape() {
        silentMockListening = false
        holdEngaged = false
        shortcutDownAt = nil
        awaitingWriteConfirm = false
        awaitingShareConfirm = false
        acceptsTextEntry = false
        clearTransientGeometry(keepFocusReturn: true)
        machine.send(.escape)
        actionPreview = nil
        streamChunks = []
        disclosure = nil
        receipt = nil
        didMockDispatch = false
        instructionText = ""
        lastGateDecision = nil
        selectedDestination = nil
    }

    public func selectCandidate(index: Int) {
        machine.send(.selectCandidate(index: index))
        rebuildGraph()
        refreshDisclosureMaterials()
    }

    public func selectDestination(_ kind: CodingAgentKind) {
        guard let match = availableDestinations.first(where: { $0.kind == kind }) else { return }
        selectedDestination = match
        machine.setDisclosureConfirmed(false)
        awaitingShareConfirm = false
        refreshDisclosureMaterials()
        lastGateDecision = currentGateDecision()
    }

    public func clearDestination() {
        selectedDestination = nil
        machine.setDisclosureConfirmed(false)
        awaitingShareConfirm = false
        disclosure = nil
        receipt = nil
        lastGateDecision = currentGateDecision()
    }

    public func markSelectedStale() {
        machine.send(.markStale)
        rebuildGraph(staleFirst: true)
        refreshDisclosureMaterials()
    }

    public func confirmDisclosure() {
        guard selectedDestination != nil, disclosure != nil else {
            lastGateDecision = currentGateDecision()
            return
        }
        machine.setDisclosureConfirmed(true)
        if var disclosure {
            disclosure.confirmed = true
            self.disclosure = disclosure
        }
        awaitingShareConfirm = false
        lastGateDecision = currentGateDecision()
    }

    public func denyDisclosure() {
        machine.setDisclosureConfirmed(false)
        awaitingShareConfirm = false
        if var disclosure {
            disclosure.confirmed = false
            self.disclosure = disclosure
        }
        streamChunks = []
        didMockDispatch = false
        lastGateDecision = currentGateDecision()
        if phase == .dispatched {
            machine.send(.previewDenied)
        }
    }

    public func approvePreview() {
        machine.presentActionPreview()
        machine.approveActionPreview()
        awaitingWriteConfirm = false
        lastGateDecision = currentGateDecision()
    }

    public func denyPreview() {
        awaitingWriteConfirm = false
        lastGateDecision = DispatchGate.Decision(
            mayProceed: false,
            reason: ActionPreviewGate().evaluate(preview: actionPreview, approved: false).reason
        )
        machine.send(.previewDenied)
        streamChunks = []
        didMockDispatch = false
    }

    /// User-facing Send: never leaves a hidden disclosure prerequisite.
    /// If share not confirmed, opens inline confirmation; confirming continues send.
    @discardableResult
    public func requestSend() -> Bool {
        if phase == .attending || phase == .resolving || (phase == .armed && !ink.marks.isEmpty) {
            prepareReadyForDisclosure()
        }
        guard selectedDestination != nil else {
            lastGateDecision = DispatchGate.Decision(
                mayProceed: false,
                reason: "Choose an agent, then tap Send."
            )
            awaitingShareConfirm = false
            return false
        }
        if !machine.snapshot.disclosureConfirmed {
            awaitingShareConfirm = true
            refreshDisclosureMaterials()
            lastGateDecision = DispatchGate.Decision(
                mayProceed: false,
                reason: "Review what will be shared, then confirm."
            )
            return false
        }
        return continueSendAfterShareConfirmed()
    }

    @discardableResult
    public func confirmShareAndSend() -> Bool {
        confirmDisclosure()
        return continueSendAfterShareConfirmed()
    }

    public func cancelShareConfirm() {
        awaitingShareConfirm = false
        lastGateDecision = currentGateDecision()
    }

    public func confirmWriteAndSend() -> Bool {
        approvePreview()
        confirmDisclosure()
        return attemptMockDispatch()
    }

    public func stopStreaming() {
        handleEscape()
    }

    public func setTextEntry(_ text: String) {
        guard acceptsTextEntry || phase == .ready || phase == .attending else { return }
        instructionText = text
    }

    /// Explicit mock dispatch after destination + disclosure (+ write preview when required).
    @discardableResult
    public func attemptMockDispatch() -> Bool {
        let decision = currentGateDecision()
        lastGateDecision = decision
        guard decision.mayProceed else {
            if phase == .dispatched {
                machine.send(.previewDenied)
            }
            streamChunks = []
            didMockDispatch = false
            return false
        }
        awaitingWriteConfirm = false
        awaitingShareConfirm = false
        machine.send(.dispatchStarted)
        if let destination = selectedDestination {
            streamChunks = SyntheticFixtures.mockStream(
                for: destination,
                isWrite: actionPreview?.isWrite == true
            )
        }
        machine.send(.dispatchFinished)
        didMockDispatch = true
        acceptsTextEntry = false
        return true
    }

    public func consumeFocusReturn() -> FocusReturnState {
        let current = focusReturn
        focusReturn = .empty
        return current
    }

    public func reset() {
        machine.send(.reset)
        clearTransientGeometry(keepFocusReturn: false)
        focusReturn = .empty
        actionPreview = nil
        streamChunks = []
        silentMockListening = false
        holdEngaged = false
        shortcutDownAt = nil
        lastGateDecision = nil
        selectedDestination = nil
        didMockDispatch = false
        awaitingWriteConfirm = false
        awaitingShareConfirm = false
        instructionText = ""
        acceptsTextEntry = false
        availableDestinations = SyntheticFixtures.allAgentDestinations
    }

    private func continueSendAfterShareConfirmed() -> Bool {
        awaitingShareConfirm = false
        if actionPreview?.isWrite == true, !machine.snapshot.actionApproved {
            awaitingWriteConfirm = true
            machine.presentActionPreview()
            lastGateDecision = DispatchGate.Decision(
                mayProceed: false,
                reason: "Confirm the write preview before sending."
            )
            return false
        }
        awaitingWriteConfirm = false
        confirmDisclosure()
        return attemptMockDispatch()
    }

    private func clearTransientGeometry(keepFocusReturn: Bool) {
        ink = InkDocument()
        graph = nil
        receipt = nil
        disclosure = nil
        if !keepFocusReturn {
            focusReturn = .empty
        }
    }

    private func applyOptionalDefaultDestination() {
        if let kind = defaultAgentKind ?? SyntheticFixtures.optionalDefaultKind() {
            selectedDestination = availableDestinations.first(where: { $0.kind == kind })
        } else {
            selectedDestination = nil
        }
        machine.setDisclosureConfirmed(false)
    }

    private func prepareReadyForDisclosure() {
        machine.send(.resolveStarted)
        rebuildGraph()
        machine.send(.resolveFinished(ambiguous: (graph?.referents.first?.candidates.count ?? 0) > 1))
        refreshDisclosureMaterials()
        streamChunks = []
        didMockDispatch = false
        lastGateDecision = currentGateDecision()
    }

    /// Public entry used by the guided deterministic demo.
    public func prepareForComposer() {
        prepareReadyForDisclosure()
    }

    /// Lets demos latch draw/type without replaying a tap classifier.
    public func latchDrawTypeForDemo() {
        machine.applyClassifiedMode(.latchedDrawType)
    }

    private func refreshDisclosureMaterials() {
        guard let graph else { return }
        if let destination = selectedDestination {
            disclosure = SyntheticFixtures.disclosure(
                for: graph,
                destination: destination,
                confirmed: machine.snapshot.disclosureConfirmed
            )
            receipt = disclosure?.receipt
            if let label = graph.referents.first?.locator {
                actionPreview = preferWriteDemo
                    ? SyntheticFixtures.writeActionPreview(targetLabel: label, destination: destination)
                    : SyntheticFixtures.readActionPreview(targetLabel: label, destination: destination)
                // Do not surface write confirmation until Send — keep model ready for gates.
                if preferWriteDemo == false {
                    machine.presentActionPreview()
                }
            }
        } else {
            disclosure = nil
            receipt = nil
            if let label = graph.referents.first?.locator {
                let placeholder = SyntheticFixtures.destination(for: .codex)
                actionPreview = preferWriteDemo
                    ? SyntheticFixtures.writeActionPreview(targetLabel: label, destination: placeholder)
                    : SyntheticFixtures.readActionPreview(targetLabel: label, destination: placeholder)
                if var preview = actionPreview {
                    preview.destination = "mock://(unselected)"
                    actionPreview = preview
                }
            }
        }
    }

    private func currentGateDecision() -> DispatchGate.Decision {
        dispatchGate.evaluate(
            destination: selectedDestination,
            disclosureConfirmed: machine.snapshot.disclosureConfirmed,
            actionPreview: actionPreview,
            actionApproved: machine.snapshot.actionApproved
        )
    }

    private func rebuildGraph(staleFirst: Bool = false) {
        graph = SyntheticFixtures.graph(
            from: ink.marks,
            selectedIndex: machine.snapshot.selectedCandidateIndex,
            staleFirst: staleFirst || machine.snapshot.isStale
        )
    }

    private func seedDemoMarkIfNeeded() {
        guard ink.marks.isEmpty else { return }
        addMark(SyntheticFixtures.sampleMark())
    }
}
