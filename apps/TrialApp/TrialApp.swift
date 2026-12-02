import SwiftUI
import UniformTypeIdentifiers

private final class CompanionDelegate: NSObject, UIApplicationDelegate {
  let companion = CompanionModel()
}

@main
struct TrialApp: App {
  @UIApplicationDelegateAdaptor(CompanionDelegate.self) private var delegate
  @Environment(\.scenePhase) private var phase

  @State private var workspace = 0

  var body: some Scene {
    WindowGroup {
      TabView(selection: $workspace) {
        CompanionScreen(pet: delegate.companion)
          .tabItem { Label("My pet", systemImage: "pawprint") }.tag(0)
        ResearchScreen(pet: delegate.companion, trace: delegate.companion.trace) { workspace = 0 }
          .tabItem { Label("Research", systemImage: "waveform.path.ecg") }.tag(1)
      }
      .tint(workspace == 0 ? PetStyle.tint : .blue)
      .environmentObject(delegate.companion)
      .onAppear { delegate.companion.setForeground(phase == .active) }
      .onChange(of: phase) { delegate.companion.setForeground($0 == .active) }
    }
  }
}

private struct ExportFolder: FileDocument {
  static var readableContentTypes: [UTType] { [.folder] }
  let files: [String: Data]

  init(_ trial: TrialExport) { files = trial.files }
  init(configuration: ReadConfiguration) throws { throw CocoaError(.fileReadUnsupportedScheme) }

  func fileWrapper(configuration: WriteConfiguration) throws -> FileWrapper {
    FileWrapper(
      directoryWithFileWrappers: files.mapValues(FileWrapper.init(regularFileWithContents:)))
  }
}

struct RecorderScreen: View {
  @Binding var scenario: Scenario
  @Binding var recorder: TrialRecorder
  @State private var document: ExportFolder?
  @State private var exportName = ""
  @State private var exporting = false
  @State private var message: String?

  var body: some View {
    List {
      Section("Simulated BLE trial") {
        Picker("Scenario", selection: $scenario) {
          ForEach(Scenario.allCases) { Text($0.title).tag($0) }
        }
        .disabled(!recorder.events.isEmpty)
        LabeledContent("Link", value: recorder.linkLabel)
        LabeledContent("Virtual clock", value: "\(recorder.events.last?.ms ?? 0) ms")
        if let params = recorder.parameters {
          LabeledContent("Requested interval", value: "\(params.requestedUs) µs")
          LabeledContent("Active interval", value: "\(params.activeUs) µs")
        }
        if let mood = recorder.mood { LabeledContent("Received mood", value: "\(mood)") }
      }
      Section {
        if recorder.isFinished {
          LabeledContent("Reconnection timeouts", value: "\(recorder.reconnectTimeouts)")
          LabeledContent("Find timeouts", value: "\(recorder.findTimeouts)")
          Button(action: prepareExport) {
            Label("Export trial files", systemImage: "square.and.arrow.up")
          }
        } else {
          Button("Run to end") { advance(all: true) }
          Button("Step one event") { advance(all: false) }
        }
        if !recorder.events.isEmpty {
          Button("New trial") {
            recorder = TrialRecorder()
            message = nil
          }
        }
        if let message { Text(message).font(.callout) }
      }
      if !recorder.events.isEmpty {
        Section("Event log") {
          ForEach(recorder.events.indices.reversed(), id: \.self) { index in
            let event = recorder.events[index]
            LabeledContent(event.input.title, value: "\(event.ms) ms")
          }
        }
      }
    }
    .navigationTitle("Trial recorder")
    .navigationBarTitleDisplayMode(.inline)
    .fileExporter(
      isPresented: $exporting, document: document, contentType: .folder,
      defaultFilename: exportName
    ) { result in
      switch result {
      case .success: message = "Trial files exported."
      case .failure(let error): message = error.localizedDescription
      }
    }
  }

  private func advance(all: Bool) {
    message = nil
    let rows = scenario.events
    do {
      repeat { try recorder.record(rows[recorder.events.count]) } while all && !recorder.isFinished
    } catch { message = error.localizedDescription }
  }

  private func prepareExport() {
    do {
      let result = try recorder.export()
      document = ExportFolder(result)
      exportName = result.runID
      exporting = true
    } catch { message = error.localizedDescription }
  }
}

extension Input {
  fileprivate var title: String {
    switch self {
    case .connected: return "Link restored"
    case .disconnected: return "Link lost"
    case .depart: return "Phone departed"
    case .phoneReturn: return "Phone returned"
    case .slowAdvertising: return "Slow advertising"
    case .parameters: return "Link parameters read"
    case .updateDue: return "State update due"
    case .transferStart: return "Transfer started"
    case .transferEnd: return "Transfer ended"
    case .stateReceived: return "State received"
    case .find: return "Find requested"
    case .hapticOn: return "Haptic onset"
    case .hapticOff: return "Haptic ended"
    case .end: return "Trial ended"
    }
  }
}
