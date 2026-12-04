import SwiftUI

struct ResearchScreen: View {
  @ObservedObject var pet: CompanionModel
  @ObservedObject var trace: CompanionTrace
  let openPairing: () -> Void
  @State private var scenario = Scenario.recovered
  @State private var recorder = TrialRecorder()
  @Environment(\.dynamicTypeSize) private var typeSize

  private var unpaired: Bool { pet.tag == nil && !pet.benchPaused }

  var body: some View {
    NavigationStack {
      ScrollView {
        VStack(alignment: .leading, spacing: 24) {
          instrumentPanel
          VStack(alignment: .leading, spacing: 10) {
            Text("Experiments").font(.title3.bold()).padding(.leading, 4)
            VStack(alignment: .leading, spacing: 0) {
              NavigationLink {
                CompanionSettings(pet: pet, trace: trace)
              } label: {
                NavRow(
                  title: "Companion measurements",
                  detail: "Tune intervals and record a phone log.", symbol: "timer",
                  status: trace.recording ? "Recording" : nil, tone: .recording)
              }
              Divider().padding(.leading, 66)
              NavigationLink {
                BenchScreen()
              } label: {
                NavRow(
                  title: "Live bench session",
                  detail: "Scan a physical tag and mark link events.",
                  symbol: "antenna.radiowaves.left.and.right")
              }
              Divider().padding(.leading, 66)
              NavigationLink {
                RecorderScreen(scenario: $scenario, recorder: $recorder)
              } label: {
                NavRow(
                  title: "Simulated BLE trial",
                  detail: "Replay a scenario and export its events.", symbol: "play.rectangle",
                  status: trialProgress)
              }
              #if targetEnvironment(simulator)
                if pet.simulated {
                  Divider().padding(.leading, 66)
                  NavigationLink {
                    SimulatorControls(pet: pet)
                  } label: {
                    NavRow(
                      title: "Simulator controls",
                      detail: "Exercise range, button and tilt inputs.", symbol: "switch.2")
                  }
                }
              #endif
            }
            .buttonStyle(.plain)
            .background(PetStyle.surface, in: RoundedRectangle(cornerRadius: 18))
          }
        }
        .frame(maxWidth: 560).padding(.horizontal, 20).padding(.vertical, 12)
        .frame(maxWidth: .infinity)
      }
      .background(Color(uiColor: .systemGroupedBackground).ignoresSafeArea())
      .navigationTitle("Research")
    }.tint(ResearchStyle.tint)
  }

  private var trialProgress: String? {
    if recorder.events.isEmpty { return nil }
    return recorder.isFinished
      ? "Finished" : "Event \(recorder.events.count) of \(scenario.events.count)"
  }

  private var instrumentPanel: some View {
    VStack(alignment: .leading, spacing: 12) {
      Label("Companion link", systemImage: "point.3.connected.trianglepath.dotted")
        .font(.subheadline.weight(.medium)).foregroundStyle(
          Color(red: 0.67, green: 0.81, blue: 0.99))
      StatusBadge(
        text: unpaired ? "No paired keychain" : pet.status, tone: unpaired ? .idle : pet.linkTone
      )
      .font(
        typeSize.isAccessibilitySize
          ? .subheadline.weight(.semibold) : .system(.title2, design: .monospaced).weight(.semibold)
      )
      .foregroundStyle(.white).tint(.white)
      Rectangle().fill(.white.opacity(0.25)).frame(height: 1)
      let layout =
        typeSize.isAccessibilitySize
        ? AnyLayout(VStackLayout(alignment: .leading, spacing: 12))
        : AnyLayout(HStackLayout(alignment: .top, spacing: 8))
      layout {
        field("Source", pet.measurementSource)
        field("Polling", pet.tuning.pollSeconds == 0 ? "Off" : "\(pet.tuning.pollSeconds) s")
        field(
          "Trace", trace.recording ? "Recording" : "Idle", tone: trace.recording ? .recording : .plain)
      }
      if unpaired {
        Button(action: openPairing) {
          Label("Pair a keychain", systemImage: "link").frame(maxWidth: .infinity)
        }
        .buttonStyle(.bordered).controlSize(.large).tint(.white).padding(.top, 4)
      }
    }
    .padding(20).frame(maxWidth: .infinity, alignment: .leading)
    .background {
      ZStack {
        Color(red: 0.085, green: 0.14, blue: 0.21)
        Canvas { context, size in
          var grid = Path()
          for x in stride(from: 0.0, through: size.width, by: 16) {
            grid.move(to: CGPoint(x: x, y: 0))
            grid.addLine(to: CGPoint(x: x, y: size.height))
          }
          for y in stride(from: 0.0, through: size.height, by: 16) {
            grid.move(to: CGPoint(x: 0, y: y))
            grid.addLine(to: CGPoint(x: size.width, y: y))
          }
          context.stroke(grid, with: .color(.white.opacity(0.09)), lineWidth: 0.6)
        }.accessibilityHidden(true)
      }
    }
    .clipShape(RoundedRectangle(cornerRadius: 14))
    // The panel stays navy in both appearances, so its controls render for dark.
    .environment(\.colorScheme, .dark)
    .animation(.easeOut(duration: 0.25), value: pet.status)
    .animation(.easeOut(duration: 0.25), value: trace.recording)
  }

  private func field(_ label: String, _ value: String, tone: Tone = .plain) -> some View {
    VStack(alignment: .leading, spacing: 4) {
      Text(label).font(.subheadline).foregroundStyle(Color(white: 0.78))
      StatusBadge(text: value, tone: tone)
        .font(.system(.subheadline, design: .monospaced).bold()).foregroundStyle(.white)
    }.frame(maxWidth: .infinity, alignment: .leading).accessibilityElement(children: .combine)
  }
}

extension CompanionModel {
  var measurementSource: String {
    if simulated { return "Simulator" }
    return tag == nil ? "No keychain" : "Physical tag"
  }
}

#if targetEnvironment(simulator)
  private struct SimulatorControls: View {
    @ObservedObject var pet: CompanionModel
    var body: some View {
      List {
        Section("Range") {
          LabeledContent("Connection") { StatusBadge(text: pet.status, tone: pet.linkTone) }
          Button(action: pet.simulateRange) {
            Label(
              pet.linked ? "Move keychain out of range" : "Bring keychain back",
              systemImage: pet.linked ? "arrow.up.right" : "arrow.down.left")
          }
        }
        Section("Button and motion") {
          control("Tap keychain button", "hand.tap") { pet.simulateButton(hold: false) }
          control("Hold keychain button", "hand.point.up.left") { pet.simulateButton(hold: true) }
          control("Tilt keychain left", "arrow.left") { pet.simulateMotion(x: -900) }
          control("Tilt keychain right", "arrow.right") { pet.simulateMotion(x: 900) }
          control("Lift bag", "bag", action: pet.simulateBagLift)
        }.disabled(!pet.linked)
      }.navigationTitle("Simulator controls").navigationBarTitleDisplayMode(.inline)
    }

    private func control(_ title: String, _ symbol: String, action: @escaping () -> Void)
      -> some View
    {
      Button(action: action) { Label(title, systemImage: symbol) }
    }
  }
#endif
