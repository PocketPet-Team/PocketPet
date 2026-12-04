import MapKit
import SwiftUI

enum PetStyle {
  static let tint = Color(
    uiColor: UIColor { trait in
      trait.userInterfaceStyle == .dark
        ? UIColor(red: 0.55, green: 0.86, blue: 0.73, alpha: 1)
        : UIColor(red: 0.10, green: 0.36, blue: 0.27, alpha: 1)
    })
  static let page = Color(
    uiColor: UIColor { trait in
      trait.userInterfaceStyle == .dark
        ? UIColor(red: 0.06, green: 0.09, blue: 0.08, alpha: 1)
        : UIColor(red: 0.95, green: 0.96, blue: 0.93, alpha: 1)
    })
  static let surface = Color(uiColor: .secondarySystemGroupedBackground)
  static let secondaryText = Color(
    uiColor: UIColor { trait in
      trait.userInterfaceStyle == .dark
        ? UIColor(white: 0.74, alpha: 1) : UIColor(white: 0.36, alpha: 1)
    })
  static let onTint = Color(
    uiColor: UIColor { trait in
      trait.userInterfaceStyle == .dark ? .black : .white
    })
}

struct CompanionScreen: View {
  @ObservedObject var pet: CompanionModel
  @Environment(\.dynamicTypeSize) private var typeSize

  var body: some View {
    NavigationStack {
      ScrollView {
        VStack(alignment: .leading, spacing: 18) {
          VStack(alignment: .leading, spacing: 0) {
            clearing
            VStack(alignment: .leading, spacing: 8) {
              HStack(alignment: .firstTextBaseline) {
                Text(pet.tag == nil ? "Meet Inky" : "Inky")
                  .font(.system(.largeTitle, design: .rounded).bold())
                Spacer(minLength: 4)
                if pet.simulated {
                  Label("Simulator", systemImage: "iphone").font(.subheadline)
                    .foregroundStyle(PetStyle.secondaryText)
                }
              }
              if pet.tag == nil {
                Text("Keep your PocketPet keychain close to connect with Inky.")
                  .foregroundStyle(PetStyle.secondaryText)
                pairing
              } else {
                Text(pet.reading?.phase.title ?? pet.status)
                  .font(.headline).foregroundStyle(PetStyle.tint)
                if let reading = pet.reading {
                  Divider().padding(.vertical, 5)
                  let layout =
                    typeSize.isAccessibilitySize
                    ? AnyLayout(VStackLayout(alignment: .leading, spacing: 14))
                    : AnyLayout(HStackLayout(spacing: 24))
                  layout {
                    meter("Fullness", icon: "leaf", value: reading.fullness, color: PetStyle.tint)
                    meter(
                      "Mood", icon: "heart", value: reading.mood,
                      color: Color(uiColor: .systemOrange))
                  }
                } else if let last = pet.tag?.lastSeen, !pet.linked {
                  Text("Last seen \(last.formatted(date: .abbreviated, time: .shortened))")
                    .font(.subheadline).foregroundStyle(PetStyle.secondaryText)
                }
              }
            }.padding(20).frame(maxWidth: .infinity, alignment: .leading)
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
                ).foregroundStyle(PetStyle.onTint).frame(maxWidth: .infinity, minHeight: 32)
              }
              .buttonStyle(.borderedProminent)
              .disabled(
                !pet.linked || pet.reading == nil || pet.reading?.phase == .attentive
                  || pet.waitingForMeal)
              Button(action: pet.findKeys) {
                Label("Find keys", systemImage: "wave.3.right").frame(
                  maxWidth: .infinity, minHeight: 32)
              }
              .buttonStyle(.bordered).disabled(!pet.canFind)
            }
            .font(.headline)
            if let message = pet.message { Text(message).font(.subheadline) }
            if pet.batteryLow {
              Label("Low battery · vibration paused", systemImage: "battery.25percent")
            }
            if pet.haptics == .powerCycle {
              Text("Disconnect and reconnect the keychain battery to restore vibration.")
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
                homeRow("Bag watch", detail: pet.bagStatusText, icon: "bag")
              }
              Divider().padding(.leading, 54)
              NavigationLink {
                KeychainSettings(pet: pet, trace: pet.trace)
              } label: {
                homeRow("Keychain settings", detail: pet.status, icon: "key")
              }
              Divider().padding(.leading, 54)
              NavigationLink {
                GestureGuide()
              } label: {
                homeRow("Keychain gestures", detail: "Pet, feed and play", icon: "hand.tap")
              }
            }
            .buttonStyle(.plain)
            .background(PetStyle.surface, in: RoundedRectangle(cornerRadius: 18))
            if pet.linked && !pet.careAvailable {
              Button("Retry discovery", action: pet.rediscover).frame(minHeight: 44)
            }
          }
        }.frame(maxWidth: 560).padding(.horizontal, 18).padding(.vertical, 12)
          .frame(maxWidth: .infinity)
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

  private var clearing: some View {
    Color.clear.frame(height: 158).overlay {
      Image("woodland").interpolation(.none).resizable().scaledToFill()
    }.overlay(alignment: .bottom) {
      if pet.tag == nil || pet.reading != nil {
        Image("inky-" + (pet.reading?.phase.assetName ?? "content"))
          .interpolation(.none).resizable().scaledToFit()
          .frame(width: 148, height: 111).padding(.bottom, 10)
      }
    }
    .clipped()
    .accessibilityHidden(true)
  }

  @ViewBuilder private var pairing: some View {
    if pet.searching {
      Label(pet.status, systemImage: "antenna.radiowaves.left.and.right").font(.subheadline)
      ForEach(pet.candidates, id: \.self) { id in
        Button("Connect PocketPet · " + id.uuidString.prefix(6)) { pet.remember(id) }
          .frame(minHeight: 44)
      }
      Button("Stop searching", action: pet.stopSearch).frame(minHeight: 44)
    } else {
      if pet.status != "Choose your keychain" {
        Text(pet.status).foregroundStyle(PetStyle.secondaryText).font(.subheadline)
      }
      Button(action: pet.search) {
        Label("Search for a keychain", systemImage: "magnifyingglass")
          .foregroundStyle(PetStyle.onTint)
          .frame(maxWidth: .infinity, minHeight: 32)
      }
      .buttonStyle(.borderedProminent).disabled(pet.benchPaused).padding(.top, 8)
      #if targetEnvironment(simulator)
        Button("Try a simulated keychain", action: pet.useSimulatedKeychain)
          .frame(maxWidth: .infinity, minHeight: 44).disabled(pet.benchPaused)
      #endif
    }
  }

  private func meter(_ label: String, icon: String, value: UInt8, color: Color) -> some View {
    VStack(spacing: 7) {
      HStack {
        Label(label, systemImage: icon)
        Spacer(minLength: 3)
        Text("\(value)").monospacedDigit().bold()
      }.font(.subheadline)
      ProgressView(value: Double(value), total: 100).tint(color)
    }.accessibilityElement(children: .ignore)
      .accessibilityLabel(label).accessibilityValue("\(value) out of 100")
  }

  private func homeRow(_ title: String, detail: String, icon: String) -> some View {
    HStack(spacing: 12) {
      Image(systemName: icon).foregroundStyle(PetStyle.tint).frame(width: 26)
      VStack(alignment: .leading, spacing: 3) {
        Text(title).font(.headline)
        Text(detail).foregroundStyle(PetStyle.secondaryText).font(.subheadline)
      }
      Spacer()
      Image(systemName: "chevron.right").font(.footnote.bold()).foregroundStyle(
        PetStyle.secondaryText)
    }.padding(16).contentShape(Rectangle())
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
}

private struct BagWatchScreen: View {
  @ObservedObject var pet: CompanionModel
  @AppStorage("companion.bagQuietSeconds") private var quietSeconds = 5

  var body: some View {
    Form {
      Section {
        Label(pet.bagStatusText, systemImage: "bag").font(.headline)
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
              Button(bag.phase == .moved ? "Watch again" : "Start bag watch") {
                pet.startBagWatch(quietSeconds: UInt8(clamping: quietSeconds))
              }.disabled(pet.bagBusy)
            }
          }
          if bag.phase != .off {
            Button("Stop bag watch", action: pet.stopBagWatch).disabled(pet.bagBusy)
          }
        }
        if let message = pet.bagMessage { Text(message).font(.subheadline) }
        if pet.canRetryBag { Button("Retry bag watch connection", action: pet.rediscover) }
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
    }.navigationTitle("Bag watch").navigationBarTitleDisplayMode(.inline)
  }
}

private struct GestureGuide: View {
  var body: some View {
    List {
      Section("Button") {
        LabeledContent("Tap", value: "Pet")
        LabeledContent("Hold, then release", value: "Feed")
      }
      Section("With motion sensing") {
        LabeledContent("Pick up", value: "Look around")
        LabeledContent("Tilt left, then right", value: "Play")
      }
    }.navigationTitle("Keychain gestures").navigationBarTitleDisplayMode(.inline)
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
        LabeledContent("Keychain", value: pet.status)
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
      if trace.recording { Text("Finish the companion recording in Research to change settings.") }
      Button("Forget keychain", role: .destructive) { confirming = true }.disabled(trace.recording)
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
    Button("Allow notifications in Settings") {
      if let url = URL(string: UIApplication.openSettingsURLString) { openURL(url) }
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
        }
      }
      Section {
        LabeledContent("Source", value: pet.measurementSource)
        if trace.recording {
          Button("Finish recording") { trace.stop() }
        } else {
          Button("Record companion run") {
            trace.start(
              tuning: pet.tuning, alerts: pet.alerts, places: pet.places,
              simulated: pet.simulated, foreground: pet.foreground, linked: pet.linked)
            if let profile = pet.profile { trace.note("tagConfiguration", profile.values) }
          }.disabled(pet.tag == nil || pet.benchPaused)
          if let file = trace.file {
            ShareLink(
              trace.fileIsSimulated ? "Export simulator log" : "Export physical tag log", item: file
            )
          }
        }
        if let error = trace.error { Text(error) }
      } footer: {
        if pet.tag == nil { Text("Pair a keychain in My pet to record a companion run.") }
        Text(
          "Logs settings, read requests, meal receipts and link events against the phone clock. Measure battery charge separately with the PPK2."
        )
      }
    }
    .navigationTitle("Companion measurements")
    .navigationBarTitleDisplayMode(.inline)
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
