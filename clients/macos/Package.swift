// swift-tools-version: 6.0
import PackageDescription

let package = Package(
  name: "AgnesDesktop",
  platforms: [
    .macOS(.v14)
  ],
  products: [
    .executable(name: "AgnesDesktop", targets: ["AgnesDesktop"])
  ],
  targets: [
    .executableTarget(
      name: "AgnesDesktop",
      resources: [
        .process("Resources")
      ],
      swiftSettings: [
        .swiftLanguageMode(.v5),
        // Ruling 6: the language mode stays v5 so reviewed files are not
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
      dependencies: ["AgnesDesktop", "ChatFakeChild"],
      resources: [
        .copy("Fixtures")
      ],
      swiftSettings: [
        .swiftLanguageMode(.v5)
      ]
    ),
  ]
)
