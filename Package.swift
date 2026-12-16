// swift-tools-version: 6.0
import PackageDescription

let package = Package(
  name: "PocketPetTrials",
  platforms: [.iOS(.v16), .macOS(.v13)],
  products: [
    .library(name: "TrialKit", targets: ["TrialKit"]),
    .executable(name: "trial-replay", targets: ["TrialReplay"]),
  ],
  targets: [
    .target(name: "TrialKit", path: "apps/TrialKit"),
    .executableTarget(name: "TrialReplay", dependencies: ["TrialKit"], path: "apps/TrialCLI"),
    .target(name: "FirmwareWire", path: "firmware/core/wire"),
    .target(name: "FirmwareCare", path: "firmware/core/care"),
    .testTarget(
      name: "TrialKitTests", dependencies: ["TrialKit", "FirmwareWire", "FirmwareCare"],
      path: "apps/TrialKitTests", resources: [.copy("Fixtures")]),
  ]
)
