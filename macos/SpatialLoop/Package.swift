// swift-tools-version:5.9
import PackageDescription

let package = Package(
    name: "SpatialLoop",
    platforms: [
        .macOS(.v13)
    ],
    products: [
        .library(name: "SpatialLoopCore", targets: ["SpatialLoopCore"]),
        .library(name: "SpatialLoopUI", targets: ["SpatialLoopUI"]),
        .executable(name: "SpatialLoopApp", targets: ["SpatialLoopApp"]),
        .executable(name: "SpatialLoopVerify", targets: ["SpatialLoopVerify"])
    ],
    targets: [
        .target(
            name: "SpatialLoopCore",
            path: "Sources/SpatialLoopCore"
        ),
        .target(
            name: "SpatialLoopUI",
            dependencies: ["SpatialLoopCore"],
            path: "Sources/SpatialLoopUI"
        ),
        .executableTarget(
            name: "SpatialLoopApp",
            dependencies: ["SpatialLoopCore", "SpatialLoopUI"],
            path: "Sources/SpatialLoopApp"
        ),
        .executableTarget(
            name: "SpatialLoopVerify",
            dependencies: ["SpatialLoopCore", "SpatialLoopUI"],
            path: "Sources/SpatialLoopVerify"
        ),
        .testTarget(
            name: "SpatialLoopCoreTests",
            dependencies: ["SpatialLoopCore", "SpatialLoopUI"],
            path: "Tests/SpatialLoopCoreTests"
        )
    ]
)
