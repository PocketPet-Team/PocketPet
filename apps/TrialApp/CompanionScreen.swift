import MapKit
import SwiftUI

struct CompanionScreen: View {
  @ObservedObject var pet: CompanionModel
  @Environment(\.dynamicTypeSize) private var typeSize

  var body: some View {
    NavigationStack {
      ScrollView {
        VStack(alignment: .leading, spacing: 16) {
          VStack(alignment: .leading, spacing: 0) {
            clearing
            summary.padding(20).frame(maxWidth: .infinity, alignment: .leading)
          }
          .background(PetStyle.surface, in: RoundedRectangle(cornerRadius: 22))
          .clipShape(RoundedRectangle(cornerRadius: 22))

          if let tag = pet.tag {
            let actions =
              typeSize.isAccessibilitySize
              ? AnyLayout(VStackLayout(spacing: 10)) : AnyLayout(HStackLayout(spacing: 10))
            actions {
              Button(action: pet.feed) {
                Label(
                  pet.waitingForMeal
                    ? "Waiting…" : tag.pendingMeal == nil ? "Feed a bite" : "Retry meal",
                  systemImage: "carrot.fill"
                ).foregroundStyle(PetStyle.onTint).frame(maxWidth: .infinity)
              }
              .buttonStyle(.borderedProminent)
              .disabled(
                !pet.linked || pet.reading == nil || pet.reading?.phase == .attentive
                  || pet.waitingForMeal)
              Button(action: pet.findKeys) {
                Label("Find keys", systemImage: "wave.3.right").frame(maxWidth: .infinity)
              }
              .buttonStyle(.bordered).disabled(!pet.canFind)
            }
            .font(.headline).controlSize(.large)

            if let message = pet.message {
              Notice(
                text: message.text,
                symbol: message.problem ? "exclamationmark.triangle" : "info.circle",
                color: message.problem ? Color(uiColor: .systemOrange) : PetStyle.secondaryText
              ).transition(.opacity)
            }
            if pet.batteryLow {
              Notice(
                text: "Low battery · vibration paused", symbol: lowBatterySymbol,
                color: Color(uiColor: .systemOrange)
              ).transition(.opacity)
            }
            if pet.haptics == .powerCycle {
              Text(HapticAvailability.recoveryInstructions)
                .font(.subheadline)
            } else if pet.haptics == .subscribing || pet.haptics == .checking {
              Text("Checking vibration availability…").font(.subheadline)
            } else if pet.haptics == .unavailable || pet.haptics == .subscriptionFailed {
              Text("Reconnect to check vibration availability.").font(.subheadline)
            }

            VStack(alignment: .leading, spacing: 0) {
              NavigationLink {
                BagWatchScreen(pet: pet)
              } label: {
                NavRow(title: "Bag watch", detail: pet.bagStatusText, symbol: pet.bagSymbol)
              }
              Divider().padding(.leading, 66)
              NavigationLink {
                KeychainSettings(pet: pet, trace: pet.trace)
              } label: {
                NavRow(
                  title: "Keychain settings", detail: "Alerts and last iPhone location",
                  symbol: "key")
              }
              Divider().padding(.leading, 66)
              NavigationLink {
                GestureGuide()
              } label: {
                NavRow(
                  title: "Keychain gestures", detail: "Pet, feed and play", symbol: "hand.tap")
              }
            }
            .buttonStyle(.plain)
            .background(PetStyle.surface, in: RoundedRectangle(cornerRadius: 18))

            if pet.linked && !pet.careAvailable {
              Button(action: pet.rediscover) {
                Label("Retry discovery", systemImage: "arrow.triangle.2.circlepath")
                  .frame(maxWidth: .infinity)
              }.buttonStyle(.bordered).controlSize(.large)
            }
          }
        }
        .frame(maxWidth: 560).padding(.horizontal, 18).padding(.vertical, 12)
        .frame(maxWidth: .infinity)
        .animation(.easeOut(duration: 0.25), value: pet.message)
        .animation(.easeOut(duration: 0.25), value: pet.batteryLow)
        .animation(.easeOut(duration: 0.3), value: pet.reading == nil)
      }
      .background(PetStyle.page.ignoresSafeArea())
      .navigationTitle("PocketPet")
      .toolbar {
        if pet.careAvailable {
          ToolbarItem(placement: .navigationBarTrailing) {
            Button {
              pet.refresh()
            } label: {
              Label("Refresh pet", systemImage: "arrow.clockwise")
            }
          }
        }
      }
    }.tint(PetStyle.tint)
  }

  private var lowBatterySymbol: String {
    if #available(iOS 17, *) { return "battery.25percent" }
    return "battery.25"
  }

  private var clearing: some View {
    Color.clear.frame(height: 172).overlay {
      Image("woodland").interpolation(.none).resizable().scaledToFill()
    }.overlay(alignment: .bottom) {
      if pet.tag == nil || pet.reading != nil {
        let pose = pet.reading?.phase.assetName ?? "content"
        Image("inky-" + pose)
          .interpolation(.none).resizable().scaledToFit()
          .frame(width: 160, height: 120).padding(.bottom, 10)
          .id(pose).transition(.opacity)
      }
    }
    .clipped()
    .animation(.easeOut(duration: 0.3), value: pet.reading?.phase)
    .accessibilityHidden(true)
  }

  private var summary: some View {
    VStack(alignment: .leading, spacing: 8) {
      let name = Text(pet.tag == nil ? "Meet Inky" : "Inky")
        .font(.system(.largeTitle, design: .rounded).bold())
      if pet.tag == nil {
        name
        Text("Keep your PocketPet keychain close to connect with Inky.")
          .foregroundStyle(PetStyle.secondaryText)
        pairing
      } else {
        let link = StatusBadge(text: pet.status, tone: pet.linkTone)
          .font(.subheadline.weight(.medium)).foregroundStyle(PetStyle.secondaryText)
        ViewThatFits(in: .horizontal) {
          HStack(alignment: .firstTextBaseline) {
            name
            Spacer(minLength: 12)
            link
          }
          VStack(alignment: .leading, spacing: 4) {
            name
            link
          }
        }
        let metadata = typeSize.isAccessibilitySize
          ? AnyLayout(VStackLayout(alignment: .leading, spacing: 4))
          : AnyLayout(HStackLayout(alignment: .firstTextBaseline))
        metadata {
          if let reading = pet.reading {
            Text(reading.phase.title).font(.headline).foregroundStyle(PetStyle.tint)
          } else if !pet.linked, let last = pet.tag?.lastSeen {
            Text("Last seen \(last.formatted(date: .abbreviated, time: .shortened))")
              .font(.subheadline).foregroundStyle(PetStyle.secondaryText)
          }
          if !typeSize.isAccessibilitySize { Spacer(minLength: 4) }
          if pet.simulated {
            Label("Simulator", systemImage: "iphone").font(.subheadline)
              .foregroundStyle(PetStyle.secondaryText)
          }
        }
        if let reading = pet.reading {
          Divider().padding(.vertical, 5)
          let layout =
            typeSize.isAccessibilitySize
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 14))
            : AnyLayout(HStackLayout(spacing: 24))
          layout {
            Meter(label: "Fullness", icon: "leaf", value: reading.fullness, color: PetStyle.tint)
            Meter(
              label: "Mood", icon: "heart", value: reading.mood,
              color: Color(uiColor: .systemOrange))
          }
        }
      }
    }
  }

  @ViewBuilder private var pairing: some View {
    if pet.searching {
      StatusBadge(text: pet.status, tone: pet.linkTone).font(.subheadline).padding(.top, 8)
      Text(
        "Press the button on the keychain, then choose it here. If the keychain shows a code, enter it on your iPhone."
      )
      .font(.subheadline).foregroundStyle(PetStyle.secondaryText)
      ForEach(pet.candidates, id: \.self) { id in
        Button {
          pet.remember(id)
        } label: {
          Label("Connect PocketPet · " + id.uuidString.prefix(6), systemImage: "key.fill")
            .frame(maxWidth: .infinity, alignment: .leading)
        }.buttonStyle(.bordered).controlSize(.large)
      }
      Button(action: pet.stopSearch) {
        Text("Stop searching")
          .frame(maxWidth: .infinity, minHeight: 44)
          .contentShape(Rectangle())
      }
    } else {
      if pet.link != .unpaired {
        StatusBadge(text: pet.status, tone: pet.linkTone)
          .foregroundStyle(PetStyle.secondaryText).font(.subheadline)
      }
      Button(action: pet.search) {
        Label("Search for a keychain", systemImage: "magnifyingglass")
          .font(.headline).foregroundStyle(PetStyle.onTint).frame(maxWidth: .infinity)
      }
      .buttonStyle(.borderedProminent).controlSize(.large)
      .disabled(pet.benchPaused).padding(.top, 8)
      #if targetEnvironment(simulator)
        Button(action: pet.useSimulatedKeychain) {
          Text("Try a simulated keychain")
            .frame(maxWidth: .infinity, minHeight: 44)
            .contentShape(Rectangle())
        }.disabled(pet.benchPaused)
      #endif
    }
  }
}

private struct Meter: View {
  let label: String
  let icon: String
  let value: UInt8
  let color: Color

  var body: some View {
    VStack(spacing: 8) {
      let title = Label(label, systemImage: icon)
      let number = Text("\(value)").monospacedDigit().bold().contentTransition(.numericText())
      ViewThatFits(in: .horizontal) {
        HStack {
          title
          Spacer(minLength: 3)
          number
        }
        VStack(alignment: .leading, spacing: 4) {
          title
          number
        }.frame(maxWidth: .infinity, alignment: .leading)
      }
      .font(.subheadline)
      GeometryReader { track in
        Capsule().fill(Color(uiColor: .tertiarySystemFill))
        Capsule().fill(color)
          .frame(width: track.size.width * CGFloat(value) / 100)
      }.frame(height: 8)
    }
    .animation(.easeOut(duration: 0.45), value: value)
    .accessibilityElement(children: .ignore)
    .accessibilityLabel(label).accessibilityValue("\(value) out of 100")
  }
}

extension PetPhase {
  fileprivate var assetName: String {
    switch self {
    case .content: return "content"
    case .hungry: return "hungry"
    case .asleep: return "asleep"
    case .attentive: return "attentive"
    case .petted: return "petted"
    case .eating: return "eating"
    case .full: return "full"
    case .exploring: return "exploring"
    case .playing: return "playing"
    }
  }
}

extension CompanionModel {
  fileprivate var bagStatusText: String {
    guard linked else { return "Reconnect to start a watch" }
    if let bag, bag.phase != .off, tag?.monitors(bag) != true {
      return "Alerts inactive on this iPhone"
    }
    switch bag?.phase {
    case .off:
      return notificationPermission == .denied
        ? "Notifications are off" : "Alert me if my bag moves"
    case .settling: return "Waiting for the bag to settle"
    case .watching: return "Watching for movement"
    case .moved: return "Movement detected"
    case nil: return bagMessage == nil ? "Checking keychain…" : "Unavailable"
    }
  }

  fileprivate var bagSymbol: String {
    guard linked, let bag, tag?.monitors(bag) == true else { return "bag" }
    switch bag.phase {
    case .off: return "bag"
    case .settling: return "hourglass"
    case .watching: return "eye"
    case .moved: return "exclamationmark.triangle"
    }
  }
}

private struct BagWatchScreen: View {
  @ObservedObject var pet: CompanionModel
  @AppStorage("companion.bagQuietSeconds") private var quietSeconds = 5

  var body: some View {
    Form {
      Section {
        Label(pet.bagStatusText, systemImage: pet.bagSymbol).font(.headline)
        if let bag = pet.bag {
          if bag.phase != .off && pet.tag?.monitors(bag) != true {
            Text("Stop the existing watch and start a new one to receive alerts here.")
          } else if bag.phase == .settling {
            Text(
              "Set the bag down. Watching starts after \(bag.quietSeconds) seconds without movement."
            )
          } else if bag.phase == .watching && pet.notificationPermission != .denied {
            Text("You’ll get one alert if the keychain senses the bag being moved.")
          }
          if bag.phase == .off || bag.phase == .moved {
            Picker("Time to settle", selection: $quietSeconds) {
              ForEach([3, 5, 10, 15, 30, 60], id: \.self) { Text("\($0) seconds").tag($0) }
            }
            .disabled(pet.bagBusy)
            if pet.notificationPermission != .denied {
              Button {
                pet.startBagWatch(quietSeconds: UInt8(clamping: quietSeconds))
              } label: {
                Label(
                  bag.phase == .moved ? "Watch again" : "Start bag watch", systemImage: "play.fill")
              }.disabled(pet.bagBusy)
            }
          }
          if bag.phase != .off {
            Button(action: pet.stopBagWatch) {
              Label("Stop bag watch", systemImage: "stop.fill")
            }.disabled(pet.bagBusy)
          }
        }
        if let message = pet.bagMessage {
          Label(message, systemImage: "info.circle").font(.subheadline)
        }
        if pet.canRetryBag {
          Button(action: pet.rediscover) {
            Label("Retry bag watch connection", systemImage: "arrow.triangle.2.circlepath")
          }
        }
        if pet.bag != nil && pet.notificationPermission == .denied { NotificationSettingsLink() }
      } footer: {
        Text(
          "Attach PocketPet to the bag and keep your iPhone in Bluetooth range. Disconnecting ends the watch."
        )
      }
      Section("On your wrist") {
        Text(
          "Allow PocketPet notifications in the Watch app. Lock your iPhone and wear your unlocked Apple Watch to receive mirrored alerts."
        )
      }
    }
    .navigationTitle("Bag watch").navigationBarTitleDisplayMode(.inline)
    .animation(.easeOut(duration: 0.25), value: pet.bag?.phase)
  }
}

private struct GestureGuide: View {
  var body: some View {
    List {
      Section("Button") {
        gesture("Tap", result: "Pet", symbol: "hand.tap")
        gesture("Hold, then release", result: "Feed", symbol: "hand.point.up.left")
      }
      Section("With motion sensing") {
        gesture("Pick up", result: "Look around", symbol: "arrow.up")
        gesture("Tilt left, then right", result: "Play", symbol: "arrow.left.arrow.right")
      }
    }.navigationTitle("Keychain gestures").navigationBarTitleDisplayMode(.inline)
  }

  private func gesture(_ input: String, result: String, symbol: String) -> some View {
    LabeledContent {
      Text(result)
    } label: {
      Label(input, systemImage: symbol)
    }
  }
}

private struct KeychainSettings: View {
  @ObservedObject var pet: CompanionModel
  @ObservedObject var trace: CompanionTrace
  @State private var confirming = false
  @Environment(\.dismiss) private var dismiss

  var body: some View {
    Form {
      Section("Connection") {
        LabeledContent("Keychain") { StatusBadge(text: pet.status, tone: pet.linkTone) }
        if !pet.linked, let last = pet.tag?.lastSeen {
          LabeledContent("Last seen", value: last.formatted(date: .abbreviated, time: .shortened))
        }
      }
      Section {
        Toggle("Separation alerts", isOn: Binding(get: { pet.alerts }, set: pet.setAlerts))
          .disabled(trace.recording)
        if pet.notificationPermission == .denied { NotificationSettingsLink() }
      } footer: {
        Text(
          "Notify this iPhone if the keychain stays out of range for \(pet.tuning.graceSeconds) seconds."
        )
      }
      Section {
        Toggle(
          "Remember last iPhone location", isOn: Binding(get: { pet.places }, set: pet.setPlaces)
        )
        .disabled(trace.recording)
        if let place = pet.tag?.place {
          Button {
            let point = CLLocationCoordinate2D(latitude: place.latitude, longitude: place.longitude)
            let item = MKMapItem(placemark: MKPlacemark(coordinate: point))
            item.name = "Last connected iPhone location"
            item.openInMaps()
          } label: {
            Label(
              "Open iPhone location · "
                + place.measured.formatted(date: .abbreviated, time: .shortened),
              systemImage: "map")
          }
        }
      } footer: {
        Text("Save the iPhone’s position when connected. The sample stays on this iPhone.")
      }
      Section {
        Button("Forget keychain", role: .destructive) { confirming = true }
          .disabled(trace.recording)
      } footer: {
        if trace.recording {
          Text("Finish the companion recording in Research to change settings.")
        }
      }
    }
    .navigationTitle("Keychain settings").navigationBarTitleDisplayMode(.inline)
    .confirmationDialog(
      "Forget this keychain and its last place?", isPresented: $confirming,
      titleVisibility: .visible
    ) {
      Button("Forget keychain", role: .destructive) {
        pet.forget()
        dismiss()
      }
    }
  }
}

private struct NotificationSettingsLink: View {
  @Environment(\.openURL) private var openURL
  var body: some View {
    Button {
      if let url = URL(string: UIApplication.openSettingsURLString) { openURL(url) }
    } label: {
      Label("Allow notifications in Settings", systemImage: "bell.badge")
    }
  }
}

struct CompanionSettings: View {
  @ObservedObject var pet: CompanionModel
  @ObservedObject var trace: CompanionTrace
  var body: some View {
    Form {
      Section {
        Picker(
          "Foreground polling",
          selection: Binding(
            get: { pet.tuning.pollSeconds },
            set: { pet.configure(poll: $0, grace: pet.tuning.graceSeconds) })
        ) {
          ForEach(CompanionTuning.pollChoices, id: \.self) { seconds in
            Text(seconds == 0 ? "Off" : "\(seconds) s").tag(seconds)
          }
          if !CompanionTuning.pollChoices.contains(pet.tuning.pollSeconds) {
            Text("\(pet.tuning.pollSeconds) s").tag(pet.tuning.pollSeconds)
          }
        }
        Picker(
          "Separation delay",
          selection: Binding(
            get: { pet.tuning.graceSeconds },
            set: { pet.configure(poll: pet.tuning.pollSeconds, grace: $0) })
        ) {
          ForEach(CompanionTuning.graceChoices, id: \.self) { Text("\($0) s").tag($0) }
          if !CompanionTuning.graceChoices.contains(pet.tuning.graceSeconds) {
            Text("\(pet.tuning.graceSeconds) s").tag(pet.tuning.graceSeconds)
          }
        }
        NavigationLink("Enter exact intervals") { TimingEditor(pet: pet) }
      } header: {
        Text("Timing")
      } footer: {
        Text(
          "Pet interactions send updates even with polling off. Reconnecting during the delay cancels the alert."
        )
      }
      .disabled(trace.recording)
      if let profile = pet.profile {
        Section("Connected firmware") {
          LabeledContent("Motion sensing", value: profile.motion)
          if let ms = profile.values["sensor_poll_ms"], ms > 0 {
            LabeledContent("Sensor polling", value: "\(ms) ms")
          }
          if let ms = profile.values["hold_ms"] {
            LabeledContent("Hold to feed", value: "\(ms) ms")
          }
        }.monospacedDigit()
      }
      Section {
        LabeledContent("Source", value: pet.measurementSource)
        LabeledContent("Trace") {
          StatusBadge(
            text: trace.recording ? "Recording" : "Idle", tone: trace.recording ? .recording : .idle)
        }
        if trace.recording {
          Button {
            trace.stop()
          } label: {
            Label("Finish recording", systemImage: "stop.circle")
          }
        } else {
          Button {
            trace.start(
              tuning: pet.tuning, alerts: pet.alerts, places: pet.places,
              simulated: pet.simulated, foreground: pet.foreground, linked: pet.linked)
            if let profile = pet.profile { trace.note("tagConfiguration", profile.values) }
          } label: {
            Label("Record companion run", systemImage: "record.circle")
          }.disabled(pet.tag == nil || pet.benchPaused)
          if let file = trace.file {
            ShareLink(item: file) {
              Label(
                trace.fileIsSimulated ? "Export simulator log" : "Export physical tag log",
                systemImage: "square.and.arrow.up")
            }
          }
        }
        if let error = trace.error {
          Label(error, systemImage: "exclamationmark.triangle.fill")
            .foregroundStyle(Color(uiColor: .systemRed))
        }
      } header: {
        Text("Recording")
      } footer: {
        if pet.tag == nil { Text("Pair a keychain in My pet to record a companion run.") }
        Text(
          "Logs settings, read requests, meal receipts and link events against the phone clock. Measure battery charge separately with the PPK2."
        )
      }
    }
    .navigationTitle("Companion measurements")
    .navigationBarTitleDisplayMode(.inline)
    .animation(.easeOut(duration: 0.25), value: trace.recording)
  }
}

private struct TimingEditor: View {
  @ObservedObject var pet: CompanionModel
  @Environment(\.dismiss) private var dismiss
  @State private var poll: String
  @State private var grace: String

  init(pet: CompanionModel) {
    self.pet = pet
    _poll = State(initialValue: String(pet.tuning.pollSeconds))
    _grace = State(initialValue: String(pet.tuning.graceSeconds))
  }

  private var proposal: CompanionTuning? {
    guard let p = Int(poll), let g = Int(grace) else { return nil }
    let tuning = CompanionTuning(pollSeconds: p, graceSeconds: g)
    return tuning.valid ? tuning : nil
  }

  var body: some View {
    Form {
      Section {
        LabeledContent("Poll interval (s)") {
          TextField("0–3600", text: $poll).accessibilityLabel("Poll interval in seconds")
        }
        LabeledContent("Separation delay (s)") {
          TextField("1–3600", text: $grace).accessibilityLabel("Separation delay in seconds")
        }
      } footer: {
        Text("Use whole seconds up to 3600. Set polling to 0 for event-driven updates.")
      }
      .multilineTextAlignment(.trailing).keyboardType(.numberPad)
      Button("Apply intervals") {
        if let proposal {
          pet.configure(poll: proposal.pollSeconds, grace: proposal.graceSeconds)
          dismiss()
        }
      }.disabled(proposal == nil)
    }.navigationTitle("Exact intervals").navigationBarTitleDisplayMode(.inline)
  }
}
