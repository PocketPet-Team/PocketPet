import SwiftUI

struct BenchScreen: View {
  @StateObject private var bench = BenchCentral()
  @EnvironmentObject private var companion: CompanionModel
  @Environment(\.scenePhase) private var scenePhase
  @State private var distance = 1
  @State private var placement = "Line of sight"
  @State private var began: Date?

  var body: some View {
    List {
      Section {
        HStack {
          StatusBadge(text: bench.status, tone: bench.tone).font(.headline)
          Spacer(minLength: 8)
          if bench.active, let began {
            Text(began, style: .timer).monospacedDigit().multilineTextAlignment(.trailing)
              .foregroundStyle(.secondary).fixedSize()
              .accessibilityLabel(Text("Session time ") + Text(began, style: .timer))
          }
        }
        if let preflight = bench.displayPreflight {
          LabeledContent("Display preflight", value: preflight)
        }
        if let issue = bench.powerRunIssue {
          Text(issue)
        }
        if bench.active {
          Button(role: .destructive) {
            endSession()
          } label: {
            Label("End session", systemImage: "stop.circle")
          }
        } else {
          Button {
            guard !companion.trace.recording else { return }
            companion.pauseForBench()
            bench.begin(scene: String(describing: scenePhase))
            if bench.active { began = Date() } else { companion.resumeAfterBench() }
          } label: {
            Label("Start scanning", systemImage: "dot.radiowaves.left.and.right")
          }
          .disabled(companion.trace.recording)
          if let file = bench.file {
            ShareLink(item: file) {
              Label("Export phone log", systemImage: "square.and.arrow.up")
            }
          }
        }
        if let error = bench.logError {
          Label("Recording error: \(error)", systemImage: "exclamationmark.triangle.fill")
            .foregroundStyle(Color(uiColor: .systemRed))
        }
      } header: {
        Text("Session")
      } footer: {
        if !bench.active && companion.tag != nil {
          Text("A live bench session pauses companion monitoring.")
        }
      }

      if bench.phase == .scanning || !bench.candidates.isEmpty {
        Section("Select a tag") {
          if bench.candidates.isEmpty {
            StatusBadge(text: "Looking for PocketPet tags…", tone: .busy)
              .foregroundStyle(.secondary)
          }
          ForEach(bench.candidates) { tag in
            Button {
              bench.connect(tag)
            } label: {
              HStack {
                Label {
                  Text("PocketPet · \(tag.id.uuidString.prefix(6))")
                } icon: {
                  Image(systemName: "cellularbars", variableValue: tag.strength)
                }
                Spacer(minLength: 8)
                Text("\(tag.signal) dBm").monospacedDigit().foregroundStyle(.secondary)
              }
            }
          }
        }
      }

      if bench.active {
        Section {
          PadRow {
            Button {
              bench.note("departureMarked")
            } label: {
              PadLabel("Mark departure", symbol: "figure.walk.departure")
            }
            Button {
              bench.note("returnMarked")
            } label: {
              PadLabel("Mark return", symbol: "figure.walk.arrival")
            }
          }.buttonStyle(.bordered)
        } header: {
          Text("Observations")
        }
        Section {
          Button {
            bench.readParameters()
          } label: {
            Label("Read link parameters", systemImage: "slider.horizontal.3")
          }.disabled(!bench.canReadParameters)
        }
        Section("Nearby Find") {
          choice("Distance") {
            Picker("Distance", selection: $distance) {
              ForEach([1, 5, 10], id: \.self) { Text("\($0) m").tag($0) }
            }
          }
          choice("Placement") {
            Picker("Placement", selection: $placement) {
              ForEach(["Line of sight", "In bag"], id: \.self) { Text($0) }
            }
          }
          Button {
            bench.sendFind(
              distance: distance, placement: placement, scene: String(describing: scenePhase))
          } label: {
            Label("Send Find", systemImage: "wave.3.right")
          }
          .disabled(!bench.canFind)
        }
      }

      if !bench.recent.isEmpty {
        Section {
          ForEach(bench.recent) { entry in
            HStack(alignment: .firstTextBaseline) {
              Text(entry.event).font(.system(.subheadline, design: .monospaced))
              Spacer(minLength: 8)
              Text("\(entry.ms) ms").font(.subheadline).monospacedDigit()
                .foregroundStyle(.secondary)
            }.accessibilityElement(children: .combine)
          }
        } header: {
          Text("Recent events")
        } footer: {
          Text("Newest first. The exported phone log keeps every row.")
        }
      }
    }
    .navigationTitle("Bench session").navigationBarTitleDisplayMode(.inline)
    .animation(.easeOut(duration: 0.25), value: bench.active)
    .animation(.easeOut(duration: 0.25), value: bench.phase)
    .onChange(of: scenePhase) { phase in
      if bench.active { bench.note("scenePhase", details: ["value": String(describing: phase)]) }
    }
    .onDisappear { endSession() }
  }

  private func choice(_ title: String, @ViewBuilder picker: () -> some View) -> some View {
    VStack(alignment: .leading, spacing: 8) {
      Text(title).font(.subheadline).foregroundStyle(.secondary).accessibilityHidden(true)
      picker().pickerStyle(.segmented).controlSize(.large)
    }.padding(.vertical, 4)
  }

  private func endSession() {
    bench.stop()
    companion.resumeAfterBench()
  }
}

extension BenchCentral {
  fileprivate var tone: Tone {
    switch phase {
    // A vibration problem replaces "Connected" in the status text; show it as a fault.
    case .connected: return status == Phase.connected.rawValue ? .good : .bad
    case .ready, .ended: return .idle
    case .checking, .scanning, .connecting, .reconnecting, .discovering: return .busy
    case .unauthorized, .unavailable, .serviceUnavailable, .discoveryFailed: return .bad
    }
  }
}

extension BenchCentral.Candidate {
  /// Map the usable RSSI span onto the four signal bars.
  fileprivate var strength: Double { min(1, max(0, Double(signal + 100) / 55)) }
}
