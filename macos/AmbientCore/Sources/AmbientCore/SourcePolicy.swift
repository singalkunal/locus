import Foundation

public struct CapturePolicy: Sendable {
    public let revision: Int
    public let defaultEligibility: CaptureEligibility
    public let locusBundleIdentifiers: Set<String>
    public let deniedBundleIdentifiers: Set<String>
    public let deniedWindowIdentifiers: Set<UInt32>
    public let lockAndLoginBundleIdentifiers: Set<String>
    public let perBundleEligibility: [String: CaptureEligibility]
    public let selfProcessIdentifier: Int32?

    public init(
        revision: Int,
        defaultEligibility: CaptureEligibility = .temporaryRecall,
        locusBundleIdentifiers: Set<String> = [
            "com.locus.app",
            "dev.locus.app",
            "local.locus.app",
        ],
        deniedBundleIdentifiers: Set<String> = [],
        deniedWindowIdentifiers: Set<UInt32> = [],
        lockAndLoginBundleIdentifiers: Set<String> = [
            "com.apple.loginwindow",
            "com.apple.screensaver",
            "com.apple.screensaver.engine",
            "com.apple.securityagent",
        ],
        perBundleEligibility: [String: CaptureEligibility] = [:],
        selfProcessIdentifier: Int32? = nil
    ) {
        precondition(revision >= 1, "capture policy revisions start at one")
        self.revision = revision
        self.defaultEligibility = defaultEligibility
        let mandatoryLocusBundleIdentifiers: Set<String> = [
            "com.locus.app",
            "dev.locus.app",
            "local.locus.app",
        ]
        self.locusBundleIdentifiers = Set(
            mandatoryLocusBundleIdentifiers.union(locusBundleIdentifiers).map(Self.normalizeBundleID)
        )
        self.deniedBundleIdentifiers = Set(deniedBundleIdentifiers.map(Self.normalizeBundleID))
        self.deniedWindowIdentifiers = deniedWindowIdentifiers
        let mandatorySensitiveBundleIdentifiers: Set<String> = [
            "com.apple.loginwindow",
            "com.apple.screensaver",
            "com.apple.screensaver.engine",
            "com.apple.securityagent",
        ]
        self.lockAndLoginBundleIdentifiers = Set(
            mandatorySensitiveBundleIdentifiers
                .union(lockAndLoginBundleIdentifiers)
                .map(Self.normalizeBundleID)
        )
        self.perBundleEligibility = Dictionary(
            uniqueKeysWithValues: perBundleEligibility.map { (Self.normalizeBundleID($0.key), $0.value) }
        )
        self.selfProcessIdentifier = selfProcessIdentifier
    }

    public func evaluate(_ source: SourceIdentity) -> EvaluatedCapturePolicy {
        if source.surface == .lockScreen || source.surface == .loginScreen {
            return decision(source: source, eligibility: .neverCapture, ruleID: "sensitive-surface")
        }
        guard let application = source.application else {
            return decision(source: source, eligibility: .neverCapture, ruleID: "unknown-source")
        }
        let applicationEvaluation = evaluateApplication(application)
        guard applicationEvaluation.eligibility != .neverCapture else {
            return decision(
                source: source,
                eligibility: .neverCapture,
                ruleID: applicationEvaluation.ruleID
            )
        }
        guard source.isCompleteFrameIdentity else {
            return decision(source: source, eligibility: .neverCapture, ruleID: "incomplete-source")
        }
        guard let window = source.window else {
            return decision(source: source, eligibility: .neverCapture, ruleID: "incomplete-source")
        }
        if deniedWindowIdentifiers.contains(window.windowIdentifier) {
            return decision(source: source, eligibility: .neverCapture, ruleID: "denied-window")
        }
        return decision(
            source: source,
            eligibility: applicationEvaluation.eligibility,
            ruleID: applicationEvaluation.ruleID
        )
    }

    public func evaluateApplication(_ application: ApplicationIdentity) -> ApplicationPolicyEvaluation {
        let bundleID = Self.normalizeBundleID(application.bundleIdentifier)
        guard !bundleID.isEmpty, application.processIdentifier > 0 else {
            return ApplicationPolicyEvaluation(eligibility: .neverCapture, ruleID: "unknown-source")
        }
        if selfProcessIdentifier == application.processIdentifier {
            return ApplicationPolicyEvaluation(eligibility: .neverCapture, ruleID: "locus-self")
        }
        if locusBundleIdentifiers.contains(bundleID) {
            return ApplicationPolicyEvaluation(eligibility: .neverCapture, ruleID: "locus-self")
        }
        if lockAndLoginBundleIdentifiers.contains(bundleID) {
            return ApplicationPolicyEvaluation(eligibility: .neverCapture, ruleID: "sensitive-surface")
        }
        if deniedBundleIdentifiers.contains(bundleID) {
            return ApplicationPolicyEvaluation(eligibility: .neverCapture, ruleID: "denied-bundle")
        }
        let eligibility = perBundleEligibility[bundleID] ?? defaultEligibility
        if eligibility == .neverCapture {
            return ApplicationPolicyEvaluation(eligibility: .neverCapture, ruleID: "bundle-never-capture")
        }
        let rule = eligibility == .durableEligible ? "durable-eligible" : "temporary-recall"
        return ApplicationPolicyEvaluation(eligibility: eligibility, ruleID: rule)
    }

    private func decision(
        source: SourceIdentity,
        eligibility: CaptureEligibility,
        ruleID: String
    ) -> EvaluatedCapturePolicy {
        let verdict: CaptureVerdict = eligibility == .neverCapture ? .excluded : .admitted
        let sourceRef = source.sourceReference
        let token = AmbientHash.stableToken("\(revision)|\(sourceRef)|\(ruleID)")
        let releasedClasses = verdict == .admitted
            ? ["visual_checkpoint", "workspace_metadata"]
            : []
        return EvaluatedCapturePolicy(
            decision: CapturePolicyDecisionV1(
                decisionID: "locus:policy_decision:\(token)",
                policyRevision: revision,
                sourceRef: sourceRef,
                verdict: verdict,
                ruleID: ruleID,
                releasedDataClasses: releasedClasses
            ),
            eligibility: eligibility
        )
    }

    private static func normalizeBundleID(_ value: String) -> String {
        value.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    }
}

public struct ApplicationPolicyEvaluation: Equatable, Sendable {
    public let eligibility: CaptureEligibility
    public let ruleID: String

    public init(eligibility: CaptureEligibility, ruleID: String) {
        self.eligibility = eligibility
        self.ruleID = ruleID
    }
}

public struct ShareableApplicationDescriptor: Equatable, Sendable {
    public let bundleIdentifier: String?
    public let processIdentifier: Int32

    public init(bundleIdentifier: String?, processIdentifier: Int32) {
        self.bundleIdentifier = bundleIdentifier
        self.processIdentifier = processIdentifier
    }
}

public struct ShareableWindowDescriptor: Equatable, Sendable {
    public let windowIdentifier: UInt32
    public let ownerProcessIdentifier: Int32?

    public init(windowIdentifier: UInt32, ownerProcessIdentifier: Int32?) {
        self.windowIdentifier = windowIdentifier
        self.ownerProcessIdentifier = ownerProcessIdentifier
    }
}

public struct ShareableSourceCatalog: Equatable, Sendable {
    public let applications: [ShareableApplicationDescriptor]
    public let windows: [ShareableWindowDescriptor]

    public init(
        applications: [ShareableApplicationDescriptor],
        windows: [ShareableWindowDescriptor]
    ) {
        self.applications = applications
        self.windows = windows
    }
}

/// A pure proof object used by both synthetic tests and the ScreenCaptureKit adapter.
/// The live adapter constructs an including-applications filter from this allowlist.
public struct CaptureFilterPlan: Equatable, Sendable {
    public let policyRevision: Int
    public let includedApplicationProcessIdentifiers: Set<Int32>
    public let includedWindowIdentifiers: Set<UInt32>
    public let excludedWindowIdentifiers: Set<UInt32>
    public let excludedApplicationCount: Int
    public let unknownApplicationCount: Int
    public let preDeliveryExclusionProven: Bool

    public init(
        policyRevision: Int,
        includedApplicationProcessIdentifiers: Set<Int32>,
        includedWindowIdentifiers: Set<UInt32>,
        excludedWindowIdentifiers: Set<UInt32>,
        excludedApplicationCount: Int,
        unknownApplicationCount: Int,
        preDeliveryExclusionProven: Bool
    ) {
        self.policyRevision = policyRevision
        self.includedApplicationProcessIdentifiers = includedApplicationProcessIdentifiers
        self.includedWindowIdentifiers = includedWindowIdentifiers
        self.excludedWindowIdentifiers = excludedWindowIdentifiers
        self.excludedApplicationCount = excludedApplicationCount
        self.unknownApplicationCount = unknownApplicationCount
        self.preDeliveryExclusionProven = preDeliveryExclusionProven
    }
}

public enum SourceExclusionCompiler {
    public static func compile(
        catalog: ShareableSourceCatalog,
        policy: CapturePolicy
    ) -> CaptureFilterPlan {
        var includedPIDs = Set<Int32>()
        var excludedApplications = 0
        var unknownApplications = 0

        for descriptor in catalog.applications {
            guard let bundleIdentifier = descriptor.bundleIdentifier,
                  !bundleIdentifier.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
                  descriptor.processIdentifier > 0
            else {
                unknownApplications += 1
                continue
            }
            let result = policy.evaluateApplication(
                ApplicationIdentity(
                    bundleIdentifier: bundleIdentifier,
                    processIdentifier: descriptor.processIdentifier
                )
            )
            if result.eligibility == .neverCapture {
                excludedApplications += 1
            } else {
                includedPIDs.insert(descriptor.processIdentifier)
            }
        }

        let excludedWindows = Set(catalog.windows.compactMap { window -> UInt32? in
            guard let ownerPID = window.ownerProcessIdentifier,
                  includedPIDs.contains(ownerPID),
                  policy.deniedWindowIdentifiers.contains(window.windowIdentifier)
            else {
                return nil
            }
            return window.windowIdentifier
        })
        let includedWindows = Set(catalog.windows.compactMap { window -> UInt32? in
            guard let ownerPID = window.ownerProcessIdentifier,
                  includedPIDs.contains(ownerPID),
                  !policy.deniedWindowIdentifiers.contains(window.windowIdentifier)
            else {
                return nil
            }
            return window.windowIdentifier
        })

        return CaptureFilterPlan(
            policyRevision: policy.revision,
            includedApplicationProcessIdentifiers: includedPIDs,
            includedWindowIdentifiers: includedWindows,
            excludedWindowIdentifiers: excludedWindows,
            excludedApplicationCount: excludedApplications,
            unknownApplicationCount: unknownApplications,
            // An including-only application filter fails closed for every unclassified application.
            preDeliveryExclusionProven: true
        )
    }
}
