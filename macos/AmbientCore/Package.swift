// swift-tools-version: 5.10

import PackageDescription

let package = Package(
    name: "AmbientCore",
    platforms: [
        .macOS(.v14),
    ],
    products: [
        .library(name: "AmbientCore", targets: ["AmbientCore"]),
        .executable(name: "AmbientProbe", targets: ["AmbientProbe"]),
    ],
    targets: [
        .target(
            name: "AmbientCore",
            linkerSettings: [
                .linkedFramework("AppKit"),
                .linkedFramework("ApplicationServices"),
                .linkedFramework("CoreImage"),
                .linkedFramework("ScreenCaptureKit"),
            ]
        ),
        .executableTarget(
            name: "AmbientProbe",
            dependencies: ["AmbientCore"]
        ),
        .testTarget(
            name: "AmbientCoreTests",
            dependencies: ["AmbientCore"]
        ),
    ]
)
