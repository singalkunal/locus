import AmbientCore
import Foundation

/// Gate 5 fail-closed capture policy: Locus + Codex (and peer agent shells) never admit.
public enum Gate5SourcePolicy {
    public static let codexBundleIdentifiers: Set<String> = [
        "com.openai.codex",
        "com.openai.codex-app",
        "dev.codex.app",
        "com.openai.chat",
    ]

    public static let locusBundleIdentifiers: Set<String> = [
        "com.locus.app",
        "dev.locus.app",
        "local.locus.app",
    ]

    /// Builds AmbientCore `CapturePolicy` with mandatory Locus + Codex denial.
    public static func make(
        revision: Int = 1,
        additionalDeniedBundles: Set<String> = [],
        selfProcessIdentifier: Int32? = ProcessInfo.processInfo.processIdentifier
    ) -> CapturePolicy {
        CapturePolicy(
            revision: revision,
            defaultEligibility: .temporaryRecall,
            locusBundleIdentifiers: locusBundleIdentifiers,
            deniedBundleIdentifiers: codexBundleIdentifiers.union(additionalDeniedBundles),
            selfProcessIdentifier: selfProcessIdentifier
        )
    }

    public static func deniesLocus(_ policy: CapturePolicy = make(selfProcessIdentifier: nil)) -> Bool {
        let source = SourceIdentity(
            application: ApplicationIdentity(bundleIdentifier: "com.locus.app", processIdentifier: 42),
            window: WindowIdentity(windowIdentifier: 1, ownerProcessIdentifier: 42),
            displayIdentifier: 1,
            surface: .ordinary
        )
        let result = policy.evaluate(source)
        return !result.isAdmitted && result.decision.ruleID == "locus-self"
    }

    public static func deniesCodex(_ policy: CapturePolicy = make(selfProcessIdentifier: nil)) -> Bool {
        let source = SourceIdentity(
            application: ApplicationIdentity(bundleIdentifier: "com.openai.codex", processIdentifier: 99),
            window: WindowIdentity(windowIdentifier: 2, ownerProcessIdentifier: 99),
            displayIdentifier: 1,
            surface: .ordinary
        )
        let result = policy.evaluate(source)
        return !result.isAdmitted && result.decision.ruleID == "denied-bundle"
    }
}
