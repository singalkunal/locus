import AmbientCore
import NativeSeam
import SpatialLoopCore
import XCTest

final class NativeSeamTests: XCTestCase {
    func testCodexAndLocusDeniedFailClosed() {
        XCTAssertTrue(Gate5SourcePolicy.deniesCodex())
        XCTAssertTrue(Gate5SourcePolicy.deniesLocus())
    }

    func testTwoAppGraphPreservation() {
        let resolver = SyntheticSelectionEvidenceResolver()
        let a = resolver.resolve(
            bundleID: "com.apple.dt.Xcode",
            preferredBounds: .init(x: 1, y: 2, width: 10, height: 10),
            accessibilityTrusted: true
        )
        let b = resolver.resolve(
            bundleID: "com.apple.Terminal",
            preferredBounds: .init(x: 20, y: 20, width: 10, height: 10),
            accessibilityTrusted: true
        )
        let graph = TwoAppReferentGraphBuilder.build(evidenceA: a, evidenceB: b)
        XCTAssertTrue(TwoAppReferentGraphBuilder.preservesTwoApps(graph))
        XCTAssertEqual(Set(graph.referents.map(\.source.application)).count, 2)
    }

    func testPixelsOnlyHonestFallback() {
        let snap = SyntheticSelectionEvidenceResolver(forcePixelsOnly: true)
            .resolve(bundleID: "com.example.app", preferredBounds: .zero, accessibilityTrusted: false)
        XCTAssertEqual(snap.mode, .pixelsOnlyFallback)
        XCTAssertNotNil(snap.honestLimitation)
        XCTAssertNil(snap.selectedText)
    }

    func testSpatialConfirmInvariantsStillHold() {
        let session = Gate5NativeSession()
        _ = session.buildTwoAppGraph()
        session.spatial.beginShortcut(at: Date(timeIntervalSince1970: 900))
        session.spatial.addMark(SyntheticFixtures.sampleMark())
        session.spatial.latchDrawTypeForDemo()
        session.spatial.prepareForComposer()
        if session.spatial.selectedDestination == nil {
            session.spatial.selectDestination(.codex)
        }
        _ = session.spatial.requestSend()
        let confirm = session.spatial.presentation(displayWidth: 1280)
        XCTAssertTrue(confirm.showShareConfirmation)
        XCTAssertTrue(ConfirmShareLayoutContract.assertInvariants(confirm).isEmpty)
        XCTAssertFalse(confirm.whatIsSharedExpandedByDefault)
        XCTAssertTrue(session.spatial.confirmShareAndSend())
        session.spatial.handleEscape()
        XCTAssertTrue(session.spatial.ink.marks.isEmpty)
    }
}
