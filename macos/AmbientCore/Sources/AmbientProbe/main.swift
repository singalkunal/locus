import AmbientCore
import Darwin
import Foundation

@main
struct AmbientProbe {
    static func main() async {
        let arguments = Array(CommandLine.arguments.dropFirst())
        if arguments.isEmpty || arguments.contains("--synthetic") {
            await runSynthetic()
            return
        }
        if arguments.contains("--live") {
            await runLive(arguments: arguments)
            return
        }
        print("Usage: AmbientProbe [--synthetic] | --live [--acknowledge-screen-recording]")
        exit(64)
    }

    private static func runSynthetic() async {
        let report = await SyntheticAcceptanceScenario.run()
        report.lines.forEach { print($0) }
        if !report.passed {
            exit(1)
        }
    }

    private static func runLive(arguments: [String]) async {
        print("AmbientProbe live mode needs macOS Screen Recording to inspect eligible display frames.")
        print("It runs for five seconds, disables audio and cursor capture, persists nothing, and prints only content-free metrics.")
        print("Locus, lock/login surfaces, unknown applications, denied applications, and denied windows are filtered before SCStream starts.")

        guard arguments.contains("--acknowledge-screen-recording") else {
            print("PASS live_not_started add --acknowledge-screen-recording only after reviewing the explanation")
            return
        }

        var locusBundleIDs: Set<String> = ["com.locus.app", "dev.locus.app", "local.locus.app"]
        if let currentBundleID = Bundle.main.bundleIdentifier {
            locusBundleIDs.insert(currentBundleID)
        }
        let policy = CapturePolicy(
            revision: 1,
            locusBundleIdentifiers: locusBundleIDs,
            selfProcessIdentifier: ProcessInfo.processInfo.processIdentifier
        )
        let sink = MetadataOnlyFrameSink()
        let pipeline = AmbientCapturePipeline(
            policy: policy,
            sink: sink,
            configuration: AmbientPipelineConfiguration(maximumQueuedCandidates: 4)
        )
        let source = LiveScreenCaptureSource(policy: policy)
        let acknowledgement = LiveCaptureAcknowledgement.afterScreenRecordingExplanation()

        signal(SIGINT, SIG_IGN)
        let task = Task {
            try await source.run(
                for: .seconds(5),
                acknowledgement: acknowledgement,
                pipeline: pipeline
            )
        }
        let interruptSource = DispatchSource.makeSignalSource(signal: SIGINT, queue: .global())
        interruptSource.setEventHandler {
            task.cancel()
        }
        interruptSource.resume()

        do {
            let filterPlan = try await task.value
            interruptSource.cancel()
            let metrics = await pipeline.metricsSnapshot()
            print(
                "PASS live_filter policy_revision=\(filterPlan.policyRevision) "
                    + "included_applications=\(filterPlan.includedApplicationProcessIdentifiers.count) "
                    + "excluded_windows=\(filterPlan.excludedWindowIdentifiers.count)"
            )
            print("PASS live_probe \(metrics.contentFreeSummary)")
        } catch is CancellationError {
            interruptSource.cancel()
            await pipeline.cancel()
            let metrics = await pipeline.metricsSnapshot()
            print("PASS live_cancelled \(metrics.contentFreeSummary)")
        } catch {
            interruptSource.cancel()
            await pipeline.cancel()
            let metrics = await pipeline.metricsSnapshot()
            print("FAIL live_probe_unavailable content_bytes=\(metrics.emittedContentBytes)")
            exit(1)
        }
    }
}
