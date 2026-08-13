import AmbientCore
import Foundation

func testInstant(_ sequence: UInt64, step: UInt64 = 1_000_000_000) -> CaptureInstant {
    CaptureInstant(
        wallTime: Date(timeIntervalSince1970: 1_700_000_000 + Double(sequence)),
        monotonicNanoseconds: 1_000_000_000 + sequence * step,
        sequence: sequence
    )
}

func testSource(
    bundleID: String = "com.example.allowed",
    pid: Int32 = 100,
    windowID: UInt32 = 200,
    surface: SourceSurface = .ordinary
) -> SourceIdentity {
    SourceIdentity(
        application: ApplicationIdentity(bundleIdentifier: bundleID, processIdentifier: pid),
        window: WindowIdentity(windowIdentifier: windowID, ownerProcessIdentifier: pid),
        displayIdentifier: 1,
        surface: surface
    )
}

func testFrame(
    id: String,
    source: SourceIdentity = testSource(),
    instant: CaptureInstant,
    content: Data,
    samples: [UInt8]? = nil,
    noise: MechanicalNoiseHint = .none,
    transition: WorkspaceTransition? = nil,
    probe: PayloadMaterializationProbe? = nil
) -> FrameCandidate {
    FrameCandidate(
        candidateID: "locus:frame:\(id)",
        source: source,
        instant: instant,
        workspaceTransition: transition,
        fingerprint: FrameFingerprint(
            exactDigest: AmbientHash.sha256(content),
            luminanceSamples: samples ?? Array(content.prefix(64))
        ),
        noiseHint: noise,
        payload: FramePayload(declaredByteCount: content.count) {
            probe?.record()
            return content
        }
    )
}
