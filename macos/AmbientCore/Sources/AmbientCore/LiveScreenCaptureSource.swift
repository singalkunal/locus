import AppKit
import CoreImage
import CoreMedia
import CoreVideo
import CryptoKit
import Foundation
import ScreenCaptureKit

public struct LiveCaptureAcknowledgement: Sendable {
    fileprivate init() {}

    /// Call only after presenting the Screen Recording explanation to the user.
    public static func afterScreenRecordingExplanation() -> LiveCaptureAcknowledgement {
        LiveCaptureAcknowledgement()
    }
}

public struct LiveCaptureConfiguration: Equatable, Sendable {
    public let maximumFramesPerSecond: Int32
    public let maximumPixelDimension: Int
    public let streamQueueDepth: Int

    public init(
        maximumFramesPerSecond: Int32 = 2,
        maximumPixelDimension: Int = 1_920,
        streamQueueDepth: Int = 3
    ) {
        self.maximumFramesPerSecond = max(1, maximumFramesPerSecond)
        self.maximumPixelDimension = max(320, maximumPixelDimension)
        self.streamQueueDepth = max(1, min(8, streamQueueDepth))
    }
}

public struct CompiledScreenCaptureFilter {
    public let filter: SCContentFilter
    public let plan: CaptureFilterPlan
    let knownIncludedApplicationWindows: [LiveWindowRecord]
}

enum ScreenCaptureFilterCompiler {
    static func compile(
        shareableContent: SCShareableContent,
        display: SCDisplay,
        policy: CapturePolicy
    ) throws -> CompiledScreenCaptureFilter {
        let catalog = ShareableSourceCatalog(
            applications: shareableContent.applications.map {
                ShareableApplicationDescriptor(
                    bundleIdentifier: $0.bundleIdentifier,
                    processIdentifier: $0.processID
                )
            },
            windows: shareableContent.windows.map {
                ShareableWindowDescriptor(
                    windowIdentifier: $0.windowID,
                    ownerProcessIdentifier: $0.owningApplication?.processID
                )
            }
        )
        let catalogPlan = SourceExclusionCompiler.compile(catalog: catalog, policy: policy)
        let includedWindows = shareableContent.windows.filter {
            catalogPlan.includedWindowIdentifiers.contains($0.windowID)
                && $0.frame.intersects(display.frame)
        }
        let plan = CaptureFilterPlan(
            policyRevision: catalogPlan.policyRevision,
            includedApplicationProcessIdentifiers: catalogPlan.includedApplicationProcessIdentifiers,
            includedWindowIdentifiers: Set(includedWindows.map(\.windowID)),
            excludedWindowIdentifiers: catalogPlan.excludedWindowIdentifiers,
            excludedApplicationCount: catalogPlan.excludedApplicationCount,
            unknownApplicationCount: catalogPlan.unknownApplicationCount,
            preDeliveryExclusionProven: catalogPlan.preDeliveryExclusionProven
        )
        guard plan.preDeliveryExclusionProven, !includedWindows.isEmpty
        else {
            throw AmbientCoreError.noEligibleCaptureSources
        }

        let filter = SCContentFilter(
            display: display,
            including: includedWindows
        )
        if #available(macOS 14.2, *) {
            filter.includeMenuBar = false
        }

        let knownIncludedApplicationWindows = shareableContent.windows.compactMap { window -> LiveWindowRecord? in
            guard let owner = window.owningApplication,
                  plan.includedApplicationProcessIdentifiers.contains(owner.processID)
            else {
                return nil
            }
            return LiveWindowRecord(
                windowIdentifier: window.windowID,
                ownerProcessIdentifier: owner.processID,
                isActive: window.isActive,
                isOnScreen: window.isOnScreen,
                layer: window.windowLayer
            )
        }
        return CompiledScreenCaptureFilter(
            filter: filter,
            plan: plan,
            knownIncludedApplicationWindows: knownIncludedApplicationWindows
        )
    }
}

struct LiveWindowRecord: Sendable {
    let windowIdentifier: UInt32
    let ownerProcessIdentifier: Int32
    let isActive: Bool
    let isOnScreen: Bool
    let layer: Int
}

final class LiveWorkspaceResolver: @unchecked Sendable {
    private let activeApplicationProvider: any ActiveApplicationMetadataProviding
    private let activeWindowProvider: any ActiveWindowMetadataProviding
    private let windowsByPID: [Int32: [LiveWindowRecord]]
    private let includedWindowIdentifiers: Set<UInt32>
    private let displayIdentifier: UInt32
    private let lock = NSLock()
    private var locked = false
    private var previousSource: SourceIdentity?
    private var observers: [NSObjectProtocol] = []

    init(
        activeApplicationProvider: any ActiveApplicationMetadataProviding,
        activeWindowProvider: any ActiveWindowMetadataProviding,
        windows: [LiveWindowRecord],
        includedWindowIdentifiers: Set<UInt32>,
        displayIdentifier: UInt32
    ) {
        self.activeApplicationProvider = activeApplicationProvider
        self.activeWindowProvider = activeWindowProvider
        self.windowsByPID = Dictionary(grouping: windows, by: \LiveWindowRecord.ownerProcessIdentifier)
        self.includedWindowIdentifiers = includedWindowIdentifiers
        self.displayIdentifier = displayIdentifier
    }

    func start() {
        let center = DistributedNotificationCenter.default()
        observers.append(
            center.addObserver(
                forName: Notification.Name("com.apple.screenIsLocked"),
                object: nil,
                queue: nil
            ) { [weak self] _ in self?.setLocked(true) }
        )
        observers.append(
            center.addObserver(
                forName: Notification.Name("com.apple.screenIsUnlocked"),
                object: nil,
                queue: nil
            ) { [weak self] _ in self?.setLocked(false) }
        )
    }

    func stop() {
        let center = DistributedNotificationCenter.default()
        observers.forEach(center.removeObserver)
        observers.removeAll()
    }

    func resolve(at instant: CaptureInstant) -> (SourceIdentity, WorkspaceTransition?) {
        lock.lock()
        defer { lock.unlock() }
        guard let application = activeApplicationProvider.activeApplication() else {
            let source = SourceIdentity.unknown(displayIdentifier: displayIdentifier)
            return (source, transitionIfNeeded(to: source, at: instant))
        }

        let surface: SourceSurface = locked ? .lockScreen : .ordinary
        let currentWindowID = activeWindowProvider.activeWindowIdentifier(
            for: application.processIdentifier
        )
        let windowRecord: LiveWindowRecord?
        if let currentWindowID,
           includedWindowIdentifiers.contains(currentWindowID) {
            windowRecord = windowsByPID[application.processIdentifier]?
                .first(where: { $0.windowIdentifier == currentWindowID })
        } else if currentWindowID == nil {
            windowRecord = windowsByPID[application.processIdentifier]?
                .filter { includedWindowIdentifiers.contains($0.windowIdentifier) }
                .sorted { lhs, rhs in
                    if lhs.isActive != rhs.isActive { return lhs.isActive && !rhs.isActive }
                    if lhs.isOnScreen != rhs.isOnScreen { return lhs.isOnScreen && !rhs.isOnScreen }
                    return lhs.layer < rhs.layer
                }
                .first
        } else {
            // The active window was not in the pre-delivery allowlist. Fail closed until the filter
            // is deliberately recompiled rather than attaching the frame to a different window.
            windowRecord = nil
        }
        let window = windowRecord.map {
                WindowIdentity(
                    windowIdentifier: $0.windowIdentifier,
                    ownerProcessIdentifier: $0.ownerProcessIdentifier
                )
        }
        let source = SourceIdentity(
            application: application,
            window: window,
            displayIdentifier: displayIdentifier,
            surface: surface
        )
        return (source, transitionIfNeeded(to: source, at: instant))
    }

    private func setLocked(_ value: Bool) {
        lock.lock()
        locked = value
        lock.unlock()
    }

    private func transitionIfNeeded(
        to source: SourceIdentity,
        at instant: CaptureInstant
    ) -> WorkspaceTransition? {
        defer { previousSource = source }
        guard let previousSource else {
            return WorkspaceTransition(
                transitionID: "locus:transition:\(instant.sequence)",
                kind: source.surface == .lockScreen ? .screenLocked : .applicationActivated,
                previousSource: nil,
                source: source,
                instant: instant
            )
        }
        guard previousSource != source else { return nil }
        let kind: WorkspaceTransitionKind
        if source.surface == .lockScreen {
            kind = .screenLocked
        } else if previousSource.surface == .lockScreen {
            kind = .screenUnlocked
        } else if previousSource.application != source.application {
            kind = .applicationActivated
        } else {
            kind = .windowChanged
        }
        return WorkspaceTransition(
            transitionID: "locus:transition:\(instant.sequence)",
            kind: kind,
            previousSource: previousSource,
            source: source,
            instant: instant
        )
    }
}

final class PixelBufferPNGEncoder: @unchecked Sendable {
    private let context = CIContext(options: [.cacheIntermediates: false])
    private let colorSpace = CGColorSpace(name: CGColorSpace.sRGB)!

    func encode(_ pixelBuffer: CVPixelBuffer) throws -> Data {
        let image = CIImage(cvPixelBuffer: pixelBuffer)
        guard let data = context.pngRepresentation(
            of: image,
            format: .RGBA8,
            colorSpace: colorSpace,
            options: [:]
        ) else {
            throw AmbientCoreError.payloadUnavailable
        }
        return data
    }
}

final class SendablePixelBuffer: @unchecked Sendable {
    let value: CVPixelBuffer

    init(_ value: CVPixelBuffer) {
        self.value = value
    }
}

enum PixelBufferFingerprinter {
    static func fingerprint(_ pixelBuffer: CVPixelBuffer) -> FrameFingerprint? {
        guard CVPixelBufferGetPixelFormatType(pixelBuffer) == kCVPixelFormatType_32BGRA else {
            return nil
        }
        CVPixelBufferLockBaseAddress(pixelBuffer, .readOnly)
        defer { CVPixelBufferUnlockBaseAddress(pixelBuffer, .readOnly) }
        guard let baseAddress = CVPixelBufferGetBaseAddress(pixelBuffer) else { return nil }

        let width = CVPixelBufferGetWidth(pixelBuffer)
        let height = CVPixelBufferGetHeight(pixelBuffer)
        let bytesPerRow = CVPixelBufferGetBytesPerRow(pixelBuffer)
        guard width > 0, height > 0, bytesPerRow >= width * 4 else { return nil }

        var hasher = SHA256()
        for row in 0..<height {
            let rowStart = baseAddress.advanced(by: row * bytesPerRow)
            hasher.update(bufferPointer: UnsafeRawBufferPointer(start: rowStart, count: width * 4))
        }
        let exactDigest = "sha256:" + hasher.finalize().map { String(format: "%02x", $0) }.joined()

        let columns = 16
        let rows = 9
        var samples: [UInt8] = []
        samples.reserveCapacity(columns * rows)
        for sampleRow in 0..<rows {
            let y = rows == 1 ? 0 : sampleRow * (height - 1) / (rows - 1)
            let rowStart = baseAddress.advanced(by: y * bytesPerRow).assumingMemoryBound(to: UInt8.self)
            for sampleColumn in 0..<columns {
                let x = columns == 1 ? 0 : sampleColumn * (width - 1) / (columns - 1)
                let pixel = rowStart.advanced(by: x * 4)
                let blue = Int(pixel[0])
                let green = Int(pixel[1])
                let red = Int(pixel[2])
                samples.append(UInt8((red * 77 + green * 150 + blue * 29) >> 8))
            }
        }
        return FrameFingerprint(exactDigest: exactDigest, luminanceSamples: samples)
    }
}

final class LiveStreamOutput: NSObject, SCStreamOutput, SCStreamDelegate, @unchecked Sendable {
    private let pipeline: AmbientCapturePipeline
    private let clock: any CaptureClock
    private let workspaceResolver: LiveWorkspaceResolver
    private let encoder = PixelBufferPNGEncoder()
    private let lock = NSLock()
    private var stoppedError: Error?
    private var submissionTail: Task<Void, Never>?

    init(
        pipeline: AmbientCapturePipeline,
        clock: any CaptureClock,
        workspaceResolver: LiveWorkspaceResolver
    ) {
        self.pipeline = pipeline
        self.clock = clock
        self.workspaceResolver = workspaceResolver
    }

    func stream(
        _ stream: SCStream,
        didOutputSampleBuffer sampleBuffer: CMSampleBuffer,
        of outputType: SCStreamOutputType
    ) {
        guard outputType == .screen,
              sampleBuffer.isValid,
              isCompleteFrame(sampleBuffer),
              let pixelBuffer = CMSampleBufferGetImageBuffer(sampleBuffer),
              let fingerprint = PixelBufferFingerprinter.fingerprint(pixelBuffer)
        else {
            enqueue { [pipeline] in await pipeline.recordSourceDrop(.incompleteFrame) }
            return
        }

        let instant = clock.now()
        let (source, transition) = workspaceResolver.resolve(at: instant)
        let sendablePixelBuffer = SendablePixelBuffer(pixelBuffer)
        let payload = FramePayload(
            declaredByteCount: CVPixelBufferGetDataSize(pixelBuffer),
            mimeType: .imagePNG
        ) { [encoder, sendablePixelBuffer] in
            try encoder.encode(sendablePixelBuffer.value)
        }
        let candidate = FrameCandidate(
            candidateID: "locus:frame:\(instant.sequence)",
            source: source,
            instant: instant,
            workspaceTransition: transition,
            fingerprint: fingerprint,
            payload: payload
        )
        enqueue { [pipeline] in await pipeline.submit(candidate) }
    }

    func stream(_ stream: SCStream, didStopWithError error: Error) {
        lock.lock()
        stoppedError = error
        lock.unlock()
    }

    func streamError() -> Error? {
        lock.lock()
        defer { lock.unlock() }
        return stoppedError
    }

    func flushSubmissions() async {
        await submissionTailSnapshot()?.value
    }

    private func enqueue(_ operation: @escaping @Sendable () async -> Void) {
        lock.lock()
        let previous = submissionTail
        let next = Task {
            await previous?.value
            await operation()
        }
        submissionTail = next
        lock.unlock()
    }

    private func submissionTailSnapshot() -> Task<Void, Never>? {
        lock.lock()
        defer { lock.unlock() }
        return submissionTail
    }

    private func isCompleteFrame(_ sampleBuffer: CMSampleBuffer) -> Bool {
        guard let attachments = CMSampleBufferGetSampleAttachmentsArray(
            sampleBuffer,
            createIfNecessary: false
        ) as? [[SCStreamFrameInfo: Any]],
        let rawStatus = attachments.first?[.status] as? Int,
        let status = SCFrameStatus(rawValue: rawStatus)
        else {
            return false
        }
        return status == .complete
    }
}

public final class LiveScreenCaptureSource: @unchecked Sendable {
    private let policy: CapturePolicy
    private let configuration: LiveCaptureConfiguration
    private let clock: any CaptureClock
    private let activeApplicationProvider: any ActiveApplicationMetadataProviding
    private let activeWindowProvider: any ActiveWindowMetadataProviding
    private let accessibilityProbe: any AccessibilityCapabilityProbing
    private let outputQueue = DispatchQueue(label: "local.locus.ambient.screen-output")

    public init(
        policy: CapturePolicy,
        configuration: LiveCaptureConfiguration = LiveCaptureConfiguration(),
        clock: any CaptureClock = SystemCaptureClock(),
        activeApplicationProvider: any ActiveApplicationMetadataProviding = NSWorkspaceActiveApplicationProvider(),
        activeWindowProvider: any ActiveWindowMetadataProviding = CoreGraphicsActiveWindowProvider(),
        accessibilityProbe: any AccessibilityCapabilityProbing = SystemAccessibilityCapabilityProbe()
    ) {
        self.policy = policy
        self.configuration = configuration
        self.clock = clock
        self.activeApplicationProvider = activeApplicationProvider
        self.activeWindowProvider = activeWindowProvider
        self.accessibilityProbe = accessibilityProbe
    }

    /// Runs a short, memory-only capture. Calling this method may invoke macOS Screen Recording TCC.
    public func run(
        for duration: Duration,
        acknowledgement: LiveCaptureAcknowledgement,
        pipeline: AmbientCapturePipeline
    ) async throws -> CaptureFilterPlan {
        _ = acknowledgement
        _ = accessibilityProbe.capability()

        // This is the first ScreenCaptureKit call and therefore happens only after acknowledgement.
        let content = try await SCShareableContent.excludingDesktopWindows(
            false,
            onScreenWindowsOnly: true
        )
        guard let display = content.displays.first(where: { $0.displayID == CGMainDisplayID() })
            ?? content.displays.first
        else {
            throw AmbientCoreError.noDisplayAvailable
        }
        let compiled = try ScreenCaptureFilterCompiler.compile(
            shareableContent: content,
            display: display,
            policy: policy
        )
        let resolver = LiveWorkspaceResolver(
            activeApplicationProvider: activeApplicationProvider,
            activeWindowProvider: activeWindowProvider,
            windows: compiled.knownIncludedApplicationWindows,
            includedWindowIdentifiers: compiled.plan.includedWindowIdentifiers,
            displayIdentifier: display.displayID
        )
        let output = LiveStreamOutput(pipeline: pipeline, clock: clock, workspaceResolver: resolver)
        let streamConfiguration = makeStreamConfiguration(display: display)
        let stream = SCStream(
            filter: compiled.filter,
            configuration: streamConfiguration,
            delegate: output
        )
        try stream.addStreamOutput(output, type: .screen, sampleHandlerQueue: outputQueue)

        await pipeline.start()
        resolver.start()
        do {
            try await stream.startCapture()
            try await Task.sleep(for: duration)
            try await stream.stopCapture()
            await output.flushSubmissions()
            resolver.stop()
            if output.streamError() != nil {
                await pipeline.cancel()
                throw AmbientCoreError.liveCaptureUnavailable
            }
            await pipeline.finish()
            return compiled.plan
        } catch {
            try? await stream.stopCapture()
            await output.flushSubmissions()
            resolver.stop()
            await pipeline.cancel()
            throw error
        }
    }

    private func makeStreamConfiguration(display: SCDisplay) -> SCStreamConfiguration {
        let streamConfiguration = SCStreamConfiguration()
        let sourceWidth = max(1, display.width)
        let sourceHeight = max(1, display.height)
        let scale = min(1.0, Double(configuration.maximumPixelDimension) / Double(max(sourceWidth, sourceHeight)))
        streamConfiguration.width = max(1, Int(Double(sourceWidth) * scale))
        streamConfiguration.height = max(1, Int(Double(sourceHeight) * scale))
        streamConfiguration.minimumFrameInterval = CMTime(
            value: 1,
            timescale: configuration.maximumFramesPerSecond
        )
        streamConfiguration.pixelFormat = kCVPixelFormatType_32BGRA
        streamConfiguration.queueDepth = configuration.streamQueueDepth
        streamConfiguration.showsCursor = false
        streamConfiguration.capturesAudio = false
        return streamConfiguration
    }
}
