// swift-tools-version:6.2
// AgentsOneQ.app: Herdr in a window of its own, with its own Dock icon and the number of agents that need you
// on it. Build and install with ./build.sh (needs Xcode or its command line tools).
import PackageDescription

let package = Package(
    name: "AgentsOneQ",
    platforms: [.macOS(.v14)],
    dependencies: [
        .package(url: "https://github.com/migueldeicaza/SwiftTerm", exact: "1.99.6"),
    ],
    targets: [
        .executableTarget(name: "AgentsOneQ", dependencies: ["SwiftTerm"], path: "Sources"),
    ],
    swiftLanguageModes: [.v5]
)
