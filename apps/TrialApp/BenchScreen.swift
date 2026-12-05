import SwiftUI

struct BenchScreen: View {
  @StateObject private var bench = BenchCentral()
  @EnvironmentObject private var companion: CompanionModel
  @Environment(\.scenePhase) private var scenePhase
  @State private var distance = 1
  @State private var placement = "Line of sight"

  var body: some View {
    List {
      Section("Session") {
        LabeledContent("Bluetooth", value: bench.status)
        if let preflight = bench.displayPreflight {
          LabeledContent("Display preflight", value: preflight)
        }
        if let issue = bench.powerRunIssue {
          Text(issue)
        }
        if bench.active {
          Button("End session") { endSession() }
        } else {
          Button("Start scanning") {
            guard !companion.trace.recording else { return }
            companion.pauseForBench()
            bench.begin(scene: String(describing: scenePhase))
            if !bench.active { companion.resumeAfterBench() }
          }
          .disabled(companion.trace.recording)
          if companion.tag != nil { Text("A live bench session pauses companion monitoring.") }
          if let file = bench.file { ShareLink("Export phone log", item: file) }
        }
        if let error = bench.logError { Text("Recording error: \(error)") }
      }
      if !bench.candidates.isEmpty {
        Section("Select a tag") {
          ForEach(bench.candidates) { tag in
            Button("PocketPet · \(tag.id.uuidString.prefix(6)) · \(tag.signal) dBm") {
              bench.connect(tag)
            }
          }
        }
      }
      if bench.active {
        Section("Observations") {
          Button("Mark departure") { bench.note("departureMarked") }
          Button("Mark return") { bench.note("returnMarked") }
          Button("Read link parameters") { bench.readParameters() }
            .disabled(!bench.canReadParameters)
        }
        Section("Nearby Find") {
          Picker("Distance", selection: $distance) {
            ForEach([1, 5, 10], id: \.self) { Text("\($0) m").tag($0) }
          }
          Picker("Placement", selection: $placement) {
            ForEach(["Line of sight", "In bag"], id: \.self) { Text($0) }
          }
          Button("Send Find") {
            bench.sendFind(
              distance: distance, placement: placement, scene: String(describing: scenePhase))
          }
          .disabled(!bench.canFind)
        }
        if !bench.lastEvent.isEmpty { Section("Last event") { Text(bench.lastEvent) } }
      }
    }
    .navigationTitle("Bench session")
    .onChange(of: scenePhase) { phase in
      if bench.active { bench.note("scenePhase", details: ["value": String(describing: phase)]) }
    }
    .onDisappear { endSession() }
  }

  private func endSession() {
    bench.stop()
    companion.resumeAfterBench()
  }
}
