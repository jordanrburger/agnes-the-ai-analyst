// swift-tools-version: 6.0
import PackageDescription

let package = Package(
  name: "AgnesDesktop",
  platforms: [
    .macOS(.v14),
    .iOS(.v17),
  ],
  products: [
    .executable(name: "AgnesDesktop", targets: ["AgnesDesktop"]),
    .library(name: "AgnesCore", targets: ["AgnesCore"]),
  ],
  targets: [
    .target(
      name: "AgnesCore",
      swiftSettings: [
        .swiftLanguageMode(.v5),
        .enableExperimentalFeature("StrictConcurrency"),
      ]
    ),
    .executableTarget(
      name: "AgnesDesktop",
      dependencies: ["AgnesCore"],
      resources: [
        .process("Resources")
      ],
      swiftSettings: [
        .swiftLanguageMode(.v5),
        // The language mode stays v5 so reviewed files are not
        // churned, but the diagnostic is on so the new transport/model files
        // can be held to complete concurrency checking. See
        // StrictConcurrencyTests.
        .enableExperimentalFeature("StrictConcurrency"),
      ]
    ),
    .executableTarget(
      name: "ChatFakeChild",
      swiftSettings: [
        .swiftLanguageMode(.v5)
      ]
    ),
    .testTarget(
      name: "AgnesDesktopTests",
      dependencies: ["AgnesDesktop", "AgnesCore", "ChatFakeChild"],
      resources: [
        .copy("Fixtures")
      ],
      swiftSettings: [
        .swiftLanguageMode(.v5)
      ]
    ),
  ]
)
