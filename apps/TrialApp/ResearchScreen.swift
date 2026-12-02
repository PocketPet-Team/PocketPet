import SwiftUI

struct ResearchScreen: View {
  @ObservedObject var pet: CompanionModel
  @ObservedObject var trace: CompanionTrace
  let openPairing: () -> Void
  @State private var scenario = Scenario.recovered
  @State private var recorder = TrialRecorder()
  @Environment(\.dynamicTypeSize) private var typeSize

  var body: some View {
    NavigationStack {
      ScrollView {
        VStack(alignment: .leading, spacing: 20) {
          instrumentPanel
          VStack(alignment: .leading, spacing: 0) {
            Text("Experiments").font(.title2.bold()).padding(.bottom, 8)
            NavigationLink {
              CompanionSettings(pet: pet, trace: trace)
            } label: {
              tool("Companion measurements", "Tune intervals and record a phone log.", "timer")
            }
            Divider()
            NavigationLink {
              BenchScreen()
            } label: {
              tool(
                "Live bench session", "Scan a physical tag and mark link events.",
                "antenna.radiowaves.left.and.right")
            }
            Divider()
            NavigationLink {
              RecorderScreen(scenario: $scenario, recorder: $recorder)
            } label: {
              tool(
                "Simulated BLE trial", "Replay a scenario and export its events.", "play.rectangle")
            }
            #if targetEnvironment(simulator)
              if pet.simulated {
                Divider()
                NavigationLink {
                  SimulatorControls(pet: pet)
                } label: {
                  tool("Simulator controls", "Exercise range, button and tilt inputs.", "switch.2")
                }
              }
            #endif
          }.buttonStyle(.plain)
        }
        .frame(maxWidth: 560).padding(.horizontal, 20).padding(.vertical, 12)
        .frame(maxWidth: .infinity)
      }
      .navigationTitle("Research")
    }.tint(.blue)
  }

  private var instrumentPanel: some View {
    VStack(alignment: .leading, spacing: 12) {
      Label("Companion link", systemImage: "point.3.connected.trianglepath.dotted")
        .font(.subheadline.weight(.medium)).foregroundStyle(
          Color(red: 0.67, green: 0.81, blue: 0.99))
      Text(pet.tag == nil && !pet.benchPaused ? "No paired keychain" : pet.status)
        .font(.system(.title, design: .monospaced).weight(.semibold)).foregroundStyle(.white)
      Rectangle().fill(.white.opacity(0.25)).frame(height: 1)
      let layout =
        typeSize.isAccessibilitySize
        ? AnyLayout(VStackLayout(alignment: .leading, spacing: 12))
        : AnyLayout(HStackLayout(spacing: 12))
      layout {
        field("Source", pet.measurementSource)
        field("Polling", pet.tuning.pollSeconds == 0 ? "Off" : "\(pet.tuning.pollSeconds) s")
        field("Trace", trace.recording ? "Recording" : "Idle")
      }
      if pet.tag == nil && !pet.benchPaused {
        Button(action: openPairing) {
          Label("Pair a keychain", systemImage: "link").frame(minHeight: 44)
        }.foregroundStyle(.white)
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
    }.clipShape(RoundedRectangle(cornerRadius: 14))
  }

  private func field(_ label: String, _ value: String) -> some View {
    VStack(alignment: .leading, spacing: 4) {
      Text(label).font(.subheadline).foregroundStyle(Color(white: 0.78))
      Text(value).font(.system(.subheadline, design: .monospaced).bold()).foregroundStyle(.white)
    }.frame(maxWidth: .infinity, alignment: .leading).accessibilityElement(children: .combine)
  }

  private func tool(_ title: String, _ detail: String, _ symbol: String) -> some View {
    HStack(spacing: 14) {
      Image(systemName: symbol).font(.title3).foregroundStyle(.blue)
        .frame(width: 40, height: 40).background(
          .blue.opacity(0.09), in: RoundedRectangle(cornerRadius: 10))
      VStack(alignment: .leading, spacing: 3) {
        Text(title).font(.headline)
        Text(detail).font(.subheadline).foregroundStyle(PetStyle.secondaryText)
      }
      Spacer(minLength: 2)
      Image(systemName: "chevron.right").font(.footnote.bold()).foregroundStyle(
        PetStyle.secondaryText)
    }.padding(.vertical, 14).contentShape(Rectangle())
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
          LabeledContent("Connection", value: pet.status)
          Button(
            pet.linked ? "Move keychain out of range" : "Bring keychain back",
            action: pet.simulateRange)
        }
        Section("Button and motion") {
          Button("Tap keychain button") { pet.simulateButton(hold: false) }
          Button("Hold keychain button") { pet.simulateButton(hold: true) }
          Button("Tilt keychain left") { pet.simulateMotion(x: -900) }
          Button("Tilt keychain right") { pet.simulateMotion(x: 900) }
          Button("Lift bag", action: pet.simulateBagLift)
        }.disabled(!pet.linked)
      }.navigationTitle("Simulator controls").navigationBarTitleDisplayMode(.inline)
    }
  }
#endif
