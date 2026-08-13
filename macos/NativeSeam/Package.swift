// swift-tools-version: 5.10

import PackageDescription

let package = Package(
    name: "NativeSeam",
    platforms: [
        .macOS(.v14),
    ],
    products: [
        .library(name: "NativeSeam", targets: ["NativeSeam"]),
        .executable(name: "NativeSeamVerify", targets: ["NativeSeamVerify"]),
        .executable(name: "NativeSeamE2EVerify", targets: ["NativeSeamE2EVerify"]),
    ],
    dependencies: [
        .package(path: "../AmbientCore"),
        .package(path: "../SpatialLoop"),
    ],
    targets: [
        .target(
            name: "NativeSeam",
            dependencies: [
                .product(name: "AmbientCore", package: "AmbientCore"),
                .product(name: "SpatialLoopCore", package: "SpatialLoop"),
            ],
            linkerSettings: [
                .linkedFramework("ApplicationServices"),
            ]
        ),
        .executableTarget(
            name: "NativeSeamVerify",
            dependencies: ["NativeSeam"]
        ),
        .executableTarget(
            name: "NativeSeamE2EVerify",
            dependencies: ["NativeSeam"]
        ),
        .testTarget(
            name: "NativeSeamTests",
            dependencies: ["NativeSeam"]
        ),
    ]
)
