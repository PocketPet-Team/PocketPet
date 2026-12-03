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
      .tint(workspace == 0 ? PetStyle.tint : ResearchStyle.tint)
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
  @Environment(\.colorScheme) private var colorScheme

  var body: some View {
    let total = scenario.events.count
    List {
      Section {
        Picker("Scenario", selection: $scenario) {
          ForEach(Scenario.allCases) { Text($0.title).tag($0) }
        }
        .disabled(!recorder.events.isEmpty)
        ProgressView(value: Double(recorder.events.count), total: Double(total)) {
          Text("Events replayed")
        } currentValueLabel: {
          Text("\(recorder.events.count) of \(total)").monospacedDigit()
        }
        .padding(.vertical, 4)
        LabeledContent("Link", value: recorder.linkLabel)
        LabeledContent("Virtual clock", value: "\(recorder.events.last?.ms ?? 0) ms")
        if let params = recorder.parameters {
          LabeledContent("Requested interval", value: "\(params.requestedUs) µs")
          LabeledContent("Active interval", value: "\(params.activeUs) µs")
        }
        if let mood = recorder.mood { LabeledContent("Received mood", value: "\(mood)") }
      } header: {
        Text("Simulated BLE trial")
      }
      .monospacedDigit()

      if !recorder.isFinished {
        Section {
          PadRow {
            Button {
              advance(all: false)
            } label: {
              PadLabel("Step one event", symbol: "forward.frame")
            }.buttonStyle(.bordered)
            Button {
              advance(all: true)
            } label: {
              PadLabel("Run to end", symbol: "forward.end")
                .foregroundStyle(colorScheme == .dark ? Color.black : Color.white)
            }.buttonStyle(.borderedProminent)
          }
        }
      }

      if !recorder.events.isEmpty || message != nil {
        Section {
          if recorder.isFinished {
            LabeledContent("Reconnection timeouts", value: "\(recorder.reconnectTimeouts)")
            LabeledContent("Find timeouts", value: "\(recorder.findTimeouts)")
            Button(action: prepareExport) {
              Label("Export trial files", systemImage: "square.and.arrow.up")
            }
          }
          if !recorder.events.isEmpty {
            Button {
              withAnimation(.easeOut(duration: 0.25)) {
                recorder = TrialRecorder()
                message = nil
              }
            } label: {
              Label("New trial", systemImage: "arrow.counterclockwise")
            }
          }
          if let message { Label(message, systemImage: "info.circle").font(.callout) }
        } header: {
          if recorder.isFinished { Text("Result") }
        }
        .monospacedDigit()
      }

      if !recorder.events.isEmpty {
        Section("Event log") {
          ForEach(recorder.events.indices.reversed(), id: \.self) { index in
            let event = recorder.events[index]
            LabeledContent {
              Text("\(event.ms) ms").monospacedDigit()
            } label: {
              Label(event.input.title, systemImage: event.input.symbol)
            }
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
    withAnimation(.easeOut(duration: 0.25)) {
      do {
        repeat { try recorder.record(rows[recorder.events.count]) } while all
          && !recorder.isFinished
      } catch { message = error.localizedDescription }
    }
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

  fileprivate var symbol: String {
    switch self {
    case .connected: return "checkmark.circle"
    case .disconnected: return "xmark.circle"
    case .depart: return "arrow.up.right"
    case .phoneReturn: return "arrow.down.left"
    case .slowAdvertising: return "tortoise"
    case .parameters: return "slider.horizontal.3"
    case .updateDue: return "clock"
    case .transferStart: return "arrow.up.circle"
    case .transferEnd: return "arrow.up.circle.fill"
    case .stateReceived: return "tray.and.arrow.down"
    case .find: return "wave.3.right"
    case .hapticOn: return "iphone.radiowaves.left.and.right"
    case .hapticOff: return "iphone"
    case .end: return "flag.checkered"
    }
  }
}
