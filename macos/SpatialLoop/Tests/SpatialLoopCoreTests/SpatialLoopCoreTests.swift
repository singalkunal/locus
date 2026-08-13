import XCTest
@testable import SpatialLoopCore

final class InteractionStateTests: XCTestCase {
    func testArmedAttendingResolvingReadyDispatched() {
        var machine = InteractionStateMachine()
        machine.send(.shortcutDown(at: Date()))
        XCTAssertEqual(machine.snapshot.phase, .armed)

        machine.applyClassifiedMode(.latchedDrawType)
        machine.send(.firstMark)
        XCTAssertEqual(machine.snapshot.phase, .attending)
        XCTAssertEqual(machine.snapshot.markCount, 1)

        machine.send(.resolveStarted)
        XCTAssertEqual(machine.snapshot.phase, .resolving)

        machine.send(.resolveFinished(ambiguous: true))
        XCTAssertEqual(machine.snapshot.phase, .ready)

        machine.send(.dispatchStarted)
        machine.send(.dispatchFinished)
        XCTAssertEqual(machine.snapshot.phase, .dispatched)
    }

    func testEscapeDismissesFromArmed() {
        var machine = InteractionStateMachine()
        machine.send(.shortcutDown(at: Date()))
        machine.send(.escape)
        XCTAssertEqual(machine.snapshot.phase, .dismissed)
    }

    func testFailureSetsError() {
        var machine = InteractionStateMachine()
        machine.send(.shortcutDown(at: Date()))
        machine.send(.failure(message: "fixture"))
        XCTAssertEqual(machine.snapshot.phase, .error)
        XCTAssertEqual(machine.snapshot.lastError, "fixture")
    }

    func testResetReturnsIdle() {
        var machine = InteractionStateMachine()
        machine.send(.shortcutDown(at: Date()))
        machine.send(.firstMark)
        machine.send(.reset)
        XCTAssertEqual(machine.snapshot, .initial)
    }
}

final class ShortcutClassifierTests: XCTestCase {
    func testTapBelowThreshold() {
        let classifier = ShortcutClassifier(holdThreshold: 0.22, movementSlopPoints: 4)
        let down = Date(timeIntervalSince1970: 100)
        let up = down.addingTimeInterval(0.1)
        XCTAssertEqual(classifier.classify(downAt: down, upAt: up, pointerTravelPoints: 0), .tap)
    }

    func testHoldByDuration() {
        let classifier = ShortcutClassifier(holdThreshold: 0.22, movementSlopPoints: 4)
        let down = Date(timeIntervalSince1970: 100)
        let up = down.addingTimeInterval(0.3)
        XCTAssertEqual(classifier.classify(downAt: down, upAt: up, pointerTravelPoints: 0), .hold)
    }

    func testHoldByPointerTravel() {
        let classifier = ShortcutClassifier(holdThreshold: 0.22, movementSlopPoints: 4)
        let down = Date(timeIntervalSince1970: 100)
        let up = down.addingTimeInterval(0.05)
        XCTAssertEqual(classifier.classify(downAt: down, upAt: up, pointerTravelPoints: 12), .hold)
    }

    func testSessionTapLatchesDrawType() {
        let session = SpatialSessionController()
        let down = Date(timeIntervalSince1970: 50)
        session.beginShortcut(at: down)
        session.endShortcut(at: down.addingTimeInterval(0.05), pointerTravel: 0)
        XCTAssertEqual(session.mode, .latchedDrawType)
        XCTAssertEqual(session.phase, .armed)
    }

    func testSessionHoldEngagesSilentMockThenDispatchPath() {
        let session = SpatialSessionController(preferWriteDemo: false, defaultAgentKind: nil)
        let down = Date(timeIntervalSince1970: 50)
        session.beginShortcut(at: down)
        session.pollHoldEngagement(now: down.addingTimeInterval(0.3), pointerTravel: 0)
        XCTAssertEqual(session.mode, .holdToTalk)
        XCTAssertTrue(session.silentMockListening)
        session.endShortcut(at: down.addingTimeInterval(0.35), pointerTravel: 0)
        XCTAssertFalse(session.silentMockListening)
        XCTAssertEqual(session.phase, .ready)
        XCTAssertFalse(session.ink.marks.isEmpty)
        XCTAssertFalse(session.didMockDispatch)
        XCTAssertTrue(session.streamChunks.isEmpty)
    }
}

final class EscapeFocusTests: XCTestCase {
    func testEscapeClearsOverlayBookkeepingAndReturnsPriorFocus() {
        let session = SpatialSessionController()
        session.notePriorFocus(bundleID: "com.apple.finder", pid: 4242)
        session.beginShortcut()
        session.handleEscape()
        XCTAssertEqual(session.phase, .dismissed)
        let focus = session.consumeFocusReturn()
        XCTAssertEqual(focus.previousBundleIdentifier, "com.apple.finder")
        XCTAssertEqual(focus.previousPID, 4242)
        XCTAssertEqual(session.consumeFocusReturn(), .empty)
    }
}

final class MultiMarkOrderingTests: XCTestCase {
    func testMarksPreserveInsertionOrder() {
        var document = InkDocument()
        let a = SyntheticFixtures.sampleMark(id: "a", order: 99)
        let b = SyntheticFixtures.sampleMark(id: "b", order: 0)
        document.append(a)
        document.append(b)
        XCTAssertEqual(document.orderedIDs, ["a", "b"])
        XCTAssertEqual(document.marks.map(\.order), [0, 1])
    }

    func testGraphRelationsFollowMarkOrder() {
        let marks = [
            SyntheticFixtures.sampleMark(id: "first", order: 0),
            SyntheticFixtures.sampleMark(id: "second", order: 1)
        ]
        let graph = SyntheticFixtures.graph(from: marks)
        XCTAssertEqual(graph.referents.map(\.markOrder), [0, 1])
        XCTAssertEqual(graph.relations.first?.relation, .apply_to)
        XCTAssertTrue(graph.relations.first?.fromReferentId.contains("first") == true)
    }
}

final class GeometryConversionTests: XCTestCase {
    func testRetinaAndMixedDisplayRoundTrip() throws {
        let transform = SyntheticFixtures.mixedScaleTransform
        let globalOnPrimary = CGPoint(x: 200, y: 300)
        XCTAssertTrue(try transform.roundTripPreservesGlobal(globalOnPrimary, displayID: 1))

        let globalOnSecondary = CGPoint(x: 1600, y: 100)
        XCTAssertTrue(try transform.roundTripPreservesGlobal(globalOnSecondary, displayID: 2))

        let local = try transform.globalToDisplayPoints(globalOnSecondary, displayID: 2)
        let pixels = try transform.displayPointsToPixels(local, displayID: 2)
        XCTAssertEqual(pixels.x, local.x * 1, accuracy: 0.0001)

        let primaryLocal = try transform.globalToDisplayPoints(globalOnPrimary, displayID: 1)
        let primaryPixels = try transform.displayPointsToPixels(primaryLocal, displayID: 1)
        XCTAssertEqual(primaryPixels.x, primaryLocal.x * 2, accuracy: 0.0001)
    }

    func testNormalizedOriginTopLeft() throws {
        let transform = SyntheticFixtures.mixedScaleTransform
        let topLeft = try transform.displayPointsToNormalized(
            CGPoint(x: 0, y: SyntheticFixtures.primaryDisplay.frameGlobalPoints.height),
            displayID: 1
        )
        XCTAssertEqual(topLeft.x, 0, accuracy: 0.0001)
        XCTAssertEqual(topLeft.y, 0, accuracy: 0.0001)
    }

    func testClosedStrokeClassificationPreservesSamples() {
        let mark = SyntheticFixtures.sampleMark(kind: .closedStroke)
        XCTAssertEqual(mark.kind, .closedStroke)
        XCTAssertEqual(mark.samples.count, 6)
        XCTAssertEqual(mark.samples.first?.relativeSeconds, 0)
    }
}

final class ActionPreviewGatingTests: XCTestCase {
    func testWriteDeniedWithoutApproval() {
        let gate = ActionPreviewGate()
        let preview = SyntheticFixtures.writeActionPreview(
            targetLabel: "fn",
            destination: SyntheticFixtures.destination(for: .codex)
        )
        let decision = gate.evaluate(preview: preview, approved: false)
        XCTAssertFalse(decision.mayProceed)
        XCTAssertTrue(decision.reason.contains("preview"))
    }

    func testWriteAllowedOnlyAfterApprovalStillNonExecuting() {
        let gate = ActionPreviewGate()
        let preview = SyntheticFixtures.writeActionPreview(
            targetLabel: "fn",
            destination: SyntheticFixtures.destination(for: .cursor)
        )
        let decision = gate.evaluate(preview: preview, approved: true)
        XCTAssertTrue(decision.mayProceed)
        XCTAssertTrue(decision.reason.contains("execution remains disabled"))
    }

    func testSessionDenyKeepsReadyWithoutExecutionFlag() {
        let session = SpatialSessionController(preferWriteDemo: true, defaultAgentKind: .codex)
        session.beginShortcut(at: Date(timeIntervalSince1970: 1))
        session.pollHoldEngagement(now: Date(timeIntervalSince1970: 1.3), pointerTravel: 0)
        session.endShortcut(at: Date(timeIntervalSince1970: 1.35), pointerTravel: 0)
        XCTAssertNotNil(session.actionPreview)
        XCTAssertTrue(session.actionPreview?.isWrite == true)
        XCTAssertFalse(session.requestSend())
        XCTAssertTrue(session.awaitingShareConfirm)
        XCTAssertFalse(session.confirmShareAndSend())
        XCTAssertTrue(session.awaitingWriteConfirm)
        session.denyPreview()
        XCTAssertEqual(session.phase, .ready)
        XCTAssertFalse(session.snapshot.actionApproved)
        XCTAssertFalse(session.didMockDispatch)
    }

    func testReadOnlyMayProceedWithoutApproval() {
        let gate = ActionPreviewGate()
        let preview = SyntheticFixtures.readActionPreview(
            targetLabel: "box",
            destination: SyntheticFixtures.destination(for: .hermes)
        )
        XCTAssertTrue(gate.evaluate(preview: preview, approved: false).mayProceed)
    }
}

final class AgentDestinationGateTests: XCTestCase {
    func testExplicitTargetSelectionIsChangeablePerInteraction() {
        let session = SpatialSessionController(preferWriteDemo: false, defaultAgentKind: .codex)
        session.beginShortcut(at: Date(timeIntervalSince1970: 10))
        XCTAssertEqual(session.selectedDestination?.kind, .codex)

        session.pollHoldEngagement(now: Date(timeIntervalSince1970: 10.3), pointerTravel: 0)
        session.endShortcut(at: Date(timeIntervalSince1970: 10.35), pointerTravel: 0)
        session.selectDestination(.cursor)
        XCTAssertEqual(session.selectedDestination?.kind, .cursor)
        XCTAssertEqual(session.selectedDestination?.workspaceLabel, CodingAgentKind.cursor.mockWorkspaceLabel)
        XCTAssertFalse(session.snapshot.disclosureConfirmed)

        session.selectDestination(.claudeCode)
        XCTAssertEqual(session.selectedDestination?.kind, .claudeCode)
        XCTAssertEqual(session.disclosure?.destination.kind, .claudeCode)
    }

    func testNoDispatchWithoutTarget() {
        let session = SpatialSessionController(preferWriteDemo: false, defaultAgentKind: nil)
        session.beginShortcut(at: Date(timeIntervalSince1970: 20))
        session.pollHoldEngagement(now: Date(timeIntervalSince1970: 20.3), pointerTravel: 0)
        session.endShortcut(at: Date(timeIntervalSince1970: 20.35), pointerTravel: 0)
        XCTAssertNil(session.selectedDestination)
        session.confirmDisclosure()
        XCTAssertFalse(session.attemptMockDispatch())
        XCTAssertFalse(session.didMockDispatch)
        XCTAssertTrue(session.streamChunks.isEmpty)
        XCTAssertTrue(session.lastGateDecision?.reason.contains("Select a coding agent") == true)
    }

    func testNoDispatchWithoutDisclosureConfirmation() {
        let session = SpatialSessionController(preferWriteDemo: false, defaultAgentKind: nil)
        session.beginShortcut(at: Date(timeIntervalSince1970: 30))
        session.pollHoldEngagement(now: Date(timeIntervalSince1970: 30.3), pointerTravel: 0)
        session.endShortcut(at: Date(timeIntervalSince1970: 30.35), pointerTravel: 0)
        session.selectDestination(.hermes)
        XCTAssertFalse(session.snapshot.disclosureConfirmed)
        XCTAssertFalse(session.attemptMockDispatch())
        XCTAssertFalse(session.didMockDispatch)
        XCTAssertTrue(session.lastGateDecision?.reason.contains("Share confirmation") == true)
    }

    func testDispatchAfterTargetAndDisclosureShowsAnchoredStream() {
        let session = SpatialSessionController(preferWriteDemo: false, defaultAgentKind: nil)
        session.beginShortcut(at: Date(timeIntervalSince1970: 40))
        session.pollHoldEngagement(now: Date(timeIntervalSince1970: 40.3), pointerTravel: 0)
        session.endShortcut(at: Date(timeIntervalSince1970: 40.35), pointerTravel: 0)
        session.selectDestination(.codex)
        session.confirmDisclosure()
        XCTAssertTrue(session.attemptMockDispatch())
        XCTAssertTrue(session.didMockDispatch)
        XCTAssertEqual(session.phase, .dispatched)
        XCTAssertFalse(session.streamChunks.isEmpty)
        XCTAssertTrue(session.streamChunks[0].text.contains("Codex"))
        XCTAssertEqual(session.receipt?.destination, "mock://codex")
    }

    func testWriteStillRequiresPreviewEvenWithDisclosure() {
        let session = SpatialSessionController(preferWriteDemo: true, defaultAgentKind: .cursor)
        session.beginShortcut(at: Date(timeIntervalSince1970: 50))
        session.pollHoldEngagement(now: Date(timeIntervalSince1970: 50.3), pointerTravel: 0)
        session.endShortcut(at: Date(timeIntervalSince1970: 50.35), pointerTravel: 0)
        XCTAssertFalse(session.requestSend())
        XCTAssertTrue(session.awaitingShareConfirm)
        XCTAssertTrue(session.presentation().showShareConfirmation)
        XCTAssertFalse(session.confirmShareAndSend())
        XCTAssertTrue(session.awaitingWriteConfirm)
        XCTAssertTrue(session.presentation().showWriteConfirmation)
        XCTAssertTrue(session.confirmWriteAndSend())
        XCTAssertTrue(session.streamChunks.contains { $0.text.contains("Cursor") })
    }

    func testOptionalDefaultDoesNotAutoConfirmDisclosure() {
        let session = SpatialSessionController(preferWriteDemo: false, defaultAgentKind: .hermes)
        session.beginShortcut(at: Date(timeIntervalSince1970: 60))
        XCTAssertEqual(session.selectedDestination?.kind, .hermes)
        XCTAssertFalse(session.snapshot.disclosureConfirmed)
    }

    func testAllFourAgentsAreListed() {
        XCTAssertEqual(
            SyntheticFixtures.allAgentDestinations.map(\.kind),
            [.codex, .claudeCode, .cursor, .hermes]
        )
        for destination in SyntheticFixtures.allAgentDestinations {
            XCTAssertTrue(destination.routeNote.contains("not connected"))
            XCTAssertEqual(destination.connection, .simulatedAvailable)
        }
    }
}

final class ComposerPresentationTests: XCTestCase {
    func testGuidedPrimarySurfaceHidesInspectorByDefault() {
        let session = SpatialSessionController(preferWriteDemo: false, defaultAgentKind: .codex, developerMode: false)
        session.beginShortcut(at: Date(timeIntervalSince1970: 80))
        session.pollHoldEngagement(now: Date(timeIntervalSince1970: 80.3), pointerTravel: 0)
        session.endShortcut(at: Date(timeIntervalSince1970: 80.35), pointerTravel: 0)
        let ui = session.presentation(displayWidth: 1440)
        XCTAssertFalse(ui.showPracticeWindow)
        XCTAssertFalse(ui.showDebugInspector)
        XCTAssertTrue(ui.showAnchoredComposer)
        XCTAssertTrue(ui.showAgentChip)
        XCTAssertFalse(ui.showWriteConfirmation)
        XCTAssertFalse(ui.showRawInkStroke)
        XCTAssertEqual(ui.preferredCardWidth, 400)
        XCTAssertLessThanOrEqual(ui.maxCardHeight, 280)
        XCTAssertTrue(ui.sharingSummary?.text.hasPrefix("Shared:") == true)
    }

    func testSmallDisplayUsesTighterCard() {
        let ui = ComposerPresentation.forSession(
            phase: .ready,
            silentListening: false,
            didMockDispatch: false,
            isAmbiguous: true,
            isWrite: false,
            awaitingWriteConfirm: false,
            awaitingShareConfirm: false,
            hasDestination: true,
            selectedAgentName: "Codex",
            referentLabel: "Rate-limit diagram box",
            memoryCount: 2,
            developerMode: false,
            displayWidth: 1280
        )
        XCTAssertEqual(ui.preferredCardWidth, 360)
        XCTAssertGreaterThanOrEqual(ui.preferredCardWidth, 360)
        XCTAssertLessThanOrEqual(ui.preferredCardWidth, 440)
        XCTAssertEqual(ui.maxCardHeight, 240)
        XCTAssertTrue(ui.showAlternativeChips)
        XCTAssertTrue(ui.showSharingSummary)
        XCTAssertEqual(ui.nextAction, .send)
        XCTAssertEqual(ui.inkOpacity, 0.42, accuracy: 0.001)
        XCTAssertFalse(ui.showRawInkStroke)
    }

    func testStreamingReplacesComposer() {
        let session = SpatialSessionController(preferWriteDemo: false, defaultAgentKind: .codex)
        session.beginShortcut(at: Date(timeIntervalSince1970: 90))
        session.pollHoldEngagement(now: Date(timeIntervalSince1970: 90.3), pointerTravel: 0)
        session.endShortcut(at: Date(timeIntervalSince1970: 90.35), pointerTravel: 0)
        XCTAssertFalse(session.requestSend())
        XCTAssertTrue(session.confirmShareAndSend())
        let ui = session.presentation()
        XCTAssertTrue(ui.showStreamCard)
        XCTAssertFalse(ui.showSendButton)
        XCTAssertEqual(ui.nextAction, .stop)
        XCTAssertEqual(ui.stage, .streaming)
        XCTAssertLessThan(ui.inkOpacity, 0.25)
    }

    func testReadOnlySendDoesNotShowWriteSheet() {
        let session = SpatialSessionController(preferWriteDemo: false, defaultAgentKind: .codex)
        session.beginShortcut(at: Date(timeIntervalSince1970: 100))
        session.addMark(SyntheticFixtures.sampleMark())
        session.latchDrawTypeForDemo()
        session.prepareForComposer()
        let before = session.presentation()
        XCTAssertFalse(before.showWriteConfirmation)
        XCTAssertEqual(before.nextAction, .send)
        XCTAssertFalse(session.requestSend())
        XCTAssertTrue(session.awaitingShareConfirm)
        XCTAssertTrue(session.presentation().showShareConfirmation)
        XCTAssertTrue(session.confirmShareAndSend())
        XCTAssertFalse(session.awaitingWriteConfirm)
        XCTAssertTrue(session.didMockDispatch)
    }

    func testFreshSessionAndEscapeClearMarks() {
        let session = SpatialSessionController(preferWriteDemo: false, defaultAgentKind: .codex)
        session.beginShortcut(at: Date(timeIntervalSince1970: 110))
        session.addMark(SyntheticFixtures.sampleMark(id: "old"))
        session.handleEscape()
        XCTAssertTrue(session.ink.marks.isEmpty)
        session.beginShortcut(at: Date(timeIntervalSince1970: 111))
        XCTAssertTrue(session.ink.marks.isEmpty)
        session.addMark(SyntheticFixtures.sampleMark(id: "new"))
        XCTAssertEqual(session.ink.orderedIDs, ["new"])
        session.stopStreaming()
        XCTAssertTrue(session.ink.marks.isEmpty)
    }

    func testVisibleShareConfirmIsNextAction() {
        let session = SpatialSessionController(preferWriteDemo: false, defaultAgentKind: .codex)
        session.beginShortcut(at: Date(timeIntervalSince1970: 120))
        session.pollHoldEngagement(now: Date(timeIntervalSince1970: 120.3), pointerTravel: 0)
        session.endShortcut(at: Date(timeIntervalSince1970: 120.35), pointerTravel: 0)
        XCTAssertEqual(session.presentation().nextAction, .send)
        XCTAssertFalse(session.requestSend())
        let ui = session.presentation(displayWidth: 1280)
        XCTAssertEqual(ui.nextAction, .confirmShare)
        XCTAssertTrue(ui.showShareConfirmation)
        XCTAssertFalse(ui.showSendButton)
        XCTAssertTrue(ConfirmShareLayoutContract.assertInvariants(ui).isEmpty)
        XCTAssertLessThanOrEqual(ui.preferredCardWidth, 440)
        XCTAssertEqual(ui.maxCardHeight, ConfirmShareLayoutContract.expandedHostHeight)
        XCTAssertFalse(ui.showRawInkStroke)
        XCTAssertFalse(ui.showAmbiguityOutlines)
        XCTAssertTrue(ui.showReferentHighlight)
        XCTAssertFalse(ui.whatIsSharedExpandedByDefault)
        XCTAssertFalse(ui.technicalDetailsExpandedByDefault)
        XCTAssertEqual(ComposerPlacement.hostSize(for: ui).height, ConfirmShareLayoutContract.expandedHostHeight)
    }

    func testRetargetResetsShareConfirm() {
        let session = SpatialSessionController(preferWriteDemo: false, defaultAgentKind: .codex)
        session.beginShortcut(at: Date(timeIntervalSince1970: 130))
        session.addMark(SyntheticFixtures.sampleMark())
        session.latchDrawTypeForDemo()
        session.prepareForComposer()
        _ = session.requestSend()
        XCTAssertTrue(session.awaitingShareConfirm)
        session.selectDestination(.hermes)
        XCTAssertFalse(session.awaitingShareConfirm)
        XCTAssertFalse(session.snapshot.disclosureConfirmed)
        XCTAssertEqual(session.presentation().nextAction, .send)
    }

    func testTextEntryAcceptedAfterMark() {
        let session = SpatialSessionController(preferWriteDemo: false, defaultAgentKind: .codex)
        session.beginShortcut(at: Date(timeIntervalSince1970: 140))
        XCTAssertFalse(session.acceptsTextEntry)
        session.addMark(SyntheticFixtures.sampleMark())
        XCTAssertTrue(session.acceptsTextEntry)
        XCTAssertTrue(session.presentation().needsKeyFocus)
        session.setTextEntry("what does this do?")
        XCTAssertEqual(session.instructionText, "what does this do?")
    }

    func testComposerPlacementClampsToDisplay() {
        let display = CGRect(x: 0, y: 0, width: 1280, height: 800)
        let origin = ComposerPlacement.origin(
            markBounds: CGRect(x: 1100, y: 100, width: 120, height: 40),
            cardSize: CGSize(width: 300, height: 220),
            displayBounds: display
        )
        XCTAssertGreaterThanOrEqual(origin.x, 16)
        XCTAssertLessThanOrEqual(origin.x + 300, 1280 - 16)
        XCTAssertGreaterThanOrEqual(origin.y, 16)
        XCTAssertLessThanOrEqual(origin.y + 220, 800 - 16)
    }
}
