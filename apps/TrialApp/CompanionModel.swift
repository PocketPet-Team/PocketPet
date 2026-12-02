import Combine
import CoreLocation
import Foundation
import UserNotifications

enum CareDelivery: String { case read, notification }

final class CompanionModel: NSObject, ObservableObject, UNUserNotificationCenterDelegate,
  CLLocationManagerDelegate
{
  @Published private(set) var tag: RememberedKeychain?
  @Published private(set) var tuning: CompanionTuning
  @Published private(set) var alerts: Bool
  @Published private(set) var places: Bool
  @Published private(set) var notificationPermission = UNAuthorizationStatus.notDetermined
  @Published private(set) var candidates: [UUID] = []
  @Published private(set) var status = "Choose your keychain"
  @Published private(set) var message: String?
  @Published private(set) var reading: CareReading?
  @Published private(set) var profile: FirmwareProfile?
  @Published private(set) var linked = false
  @Published private(set) var careAvailable = false
  @Published private(set) var canFind = false
  @Published private(set) var waitingForMeal = false
  @Published private(set) var searching = false
  let trace = CompanionTrace()
  private(set) var foreground = false
  private(set) var benchPaused = false
  private var awaitingRead = false
  private var pollTimer: Timer?
  private var receiptCheck: DispatchWorkItem?
  private var location: CLLocationManager?
  private var placeTarget: UUID?
  private var linkedSince: Date?
  private var radio: CompanionTransport!
  private let defaults = UserDefaults.standard
  private let notifications = UNUserNotificationCenter.current()
  private var alertPreferenceVersion = 0

  var simulated: Bool {
    #if targetEnvironment(simulator)
      return tag?.id == SimulatedKeychain.id
    #else
      return false
    #endif
  }

  override init() {
    let defaults = UserDefaults.standard
    if let data = defaults.data(forKey: "companion.tag") {
      tag = try? JSONDecoder().decode(RememberedKeychain.self, from: data)
    }
    let savedTuning =
      defaults.data(forKey: "companion.tuning")
      .flatMap { try? JSONDecoder().decode(CompanionTuning.self, from: $0) } ?? CompanionTuning()
    tuning = savedTuning.valid ? savedTuning : CompanionTuning()
    alerts = defaults.bool(forKey: "companion.alerts")
    places = defaults.bool(forKey: "companion.places")
    super.init()
    notifications.delegate = self
    radio = CompanionRadio(self)
    #if targetEnvironment(simulator)
      if simulated { radio = SimulatedKeychain(self) }
    #endif
    if let tag {
      status = "Looking for your keychain"
      radio.resume(tag.id)
    }
  }

  private func saveTag() {
    if let tag, let bytes = try? JSONEncoder().encode(tag) {
      defaults.set(bytes, forKey: "companion.tag")
    } else {
      defaults.removeObject(forKey: "companion.tag")
    }
  }

  func search() {
    guard tag == nil, !benchPaused else { return }
    searching = true
    candidates = []
    status = "Searching nearby…"
    radio.search()
  }

  func stopSearch() {
    guard tag == nil else { return }
    radio.stop()
    candidates = []
    searching = false
    status = "Choose your keychain"
  }

  func found(_ id: UUID) {
    if searching && !candidates.contains(id) { candidates.append(id) }
  }

  func remember(_ id: UUID) {
    guard tag == nil, !benchPaused else { return }
    tag = RememberedKeychain(id: id)
    saveTag()
    candidates = []
    searching = false
    status = "Connecting…"
    message = nil
    radio.resume(id)
  }

  func forget() {
    guard !trace.recording else { return }
    cancelAlert()
    radio.stop()
    resetLink()
    tag = nil
    saveTag()
    message = nil
    candidates = []
    searching = false
    status = "Choose your keychain"
    trace.note("forgotten")
    #if targetEnvironment(simulator)
      radio = CompanionRadio(self)
    #endif
  }

  func pauseForBench() {
    guard !benchPaused else { return }
    benchPaused = true
    cancelAlert()
    tag?.unavailable()
    saveTag()
    radio.stop()
    resetLink()
    candidates = []
    searching = false
    status = "Paused for live bench session"
  }

  func resumeAfterBench() {
    guard benchPaused else { return }
    benchPaused = false
    status = tag == nil ? "Choose your keychain" : "Looking for your keychain"
    if let tag { radio.resume(tag.id) }
  }

  func radioAvailable() {
    status = tag == nil ? "Searching nearby…" : "Looking for your keychain"
  }

  func radioUnavailable(_ reason: String) {
    message = nil
    cancelAlert()
    tag?.unavailable()
    saveTag()
    resetLink()
    candidates = []
    status = reason
    trace.note("radioUnavailable")
  }

  func connected(_ id: UUID) {
    guard tag?.id == id, !benchPaused, !linked else { return }
    cancelAlert()
    let now = Date()
    linkedSince = now
    tag?.connected(at: now)
    saveTag()
    linked = true
    status = "Connected"
    message = nil
    trace.note("connected")
    capturePlace()
  }

  func disconnected() {
    guard tag != nil, !benchPaused else { return }
    message = nil
    resetLink()
    status = "Reconnecting…"
    if tag?.disconnected(at: Date()) == true {
      saveTag()
      trace.note("linkLost")
      scheduleAlert()
    }
  }

  private func resetLink() {
    linked = false
    linkedSince = nil
    location?.delegate = nil
    location = nil
    placeTarget = nil
    servicesLost()
  }

  func servicesLost() {
    profile = nil
    receiptCheck?.cancel()
    waitingForMeal = false
    awaitingRead = false
    reading = nil
    canFind = false
    careAvailable = false
    restartPolling()
  }

  func findReady(_ ready: Bool) { canFind = ready }
  func careReady() {
    careAvailable = true
    refresh(reason: "discovery")
    restartPolling()
  }
  func report(_ text: String) { message = text }

  func receivedProfile(_ data: Data) {
    guard linked, let value = try? FirmwareProfile(Array(data)) else { return }
    profile = value
    trace.note("tagConfiguration", value.values)
  }

  func rediscover() {
    guard linked, let tag else { return }
    servicesLost()
    message = nil
    radio.resume(tag.id)
  }

  func setForeground(_ active: Bool) {
    guard foreground != active else { return }
    foreground = active
    trace.note(active ? "foreground" : "background")
    restartPolling()
    if active {
      notifications.getNotificationSettings { settings in
        DispatchQueue.main.async { self.notificationPermission = settings.authorizationStatus }
      }
      refresh(reason: "foreground")
      capturePlace()
    }
  }

  func configure(poll: Int, grace: Int) {
    let proposed = CompanionTuning(pollSeconds: poll, graceSeconds: grace)
    guard proposed.valid, !trace.recording else { return }
    let graceChanged = tuning.graceSeconds != grace
    tuning = proposed
    defaults.set(try? JSONEncoder().encode(tuning), forKey: "companion.tuning")
    restartPolling()
    // Keep the grace that was in effect when an existing separation began.
    if graceChanged, tag?.loss != nil { report("The new delay applies to the next separation.") }
  }

  private func restartPolling() {
    pollTimer?.invalidate()
    pollTimer = nil
    guard tuning.shouldPoll(foreground: foreground, ready: careAvailable && linked) else { return }
    let timer = Timer(timeInterval: Double(tuning.pollSeconds), repeats: true) { [weak self] _ in
      self?.refresh(reason: "poll")
    }
    RunLoop.main.add(timer, forMode: .common)
    pollTimer = timer
  }

  func refresh(reason: String = "manual") {
    guard linked, careAvailable, !awaitingRead else { return }
    awaitingRead = true
    trace.note("careReadRequested", ["reason": reason])
    radio.readCare()
  }

  func readFailed(_ source: CareDelivery = .read) {
    if source == .read { awaitingRead = false }
    reading = nil
    report("Could not read the pet. Tap Refresh to try again.")
    trace.note("careValueFailed", ["source": source.rawValue])
  }

  func received(_ data: Data, source: CareDelivery) {
    if source == .read { awaitingRead = false }
    guard linked, careAvailable else { return }
    guard let value = try? CareReading(bytes: Array(data)) else {
      readFailed(source)
      return
    }
    if let previous = reading, !value.follows(previous) {
      trace.note("staleCareValue", ["revision": value.revision, "source": source.rawValue])
      return
    }
    reading = value
    trace.note(
      "careValue",
      [
        "source": source.rawValue, "sequence": value.sequence, "fullness": value.fullness,
        "mood": value.mood, "phase": value.phase.rawValue, "revision": value.revision,
      ])
    switch tag?.reconcile(value) {
    case .confirmed:
      waitingForMeal = false
      receiptCheck?.cancel()
      message = value.result == .ate ? "Your pet ate a bite." : "Your pet is already full."
      trace.note("mealConfirmed", ["sequence": value.sequence, "result": value.result.rawValue])
      saveTag()
    case .changed:
      waitingForMeal = false
      receiptCheck?.cancel()
      message = "The pet's meal history changed. Check its fullness before feeding again."
      saveTag()
    default: break
    }
  }

  func feed() {
    guard linked, careAvailable, reading?.phase != .attentive, !waitingForMeal,
      let sequence = tag?.beginMeal(liveReading: reading)
    else { return }
    saveTag()
    waitingForMeal = true
    message = "Waiting for the keychain…"
    trace.note("feedRequested", ["sequence": sequence])
    startReceiptCheck(sequence)
    radio.feed(sequence)
  }

  private func startReceiptCheck(_ sequence: UInt32) {
    receiptCheck?.cancel()
    let work = DispatchWorkItem { [weak self] in
      guard let self, self.tag?.pendingMeal == sequence else { return }
      self.waitingForMeal = false
      self.message = "Meal unconfirmed. Retry uses the same meal number."
      self.refresh(reason: "receipt")
    }
    receiptCheck = work
    DispatchQueue.main.asyncAfter(deadline: .now() + 3, execute: work)
  }

  func feedAcknowledged(_ error: Error?) {
    trace.note(error == nil ? "feedWriteAcknowledged" : "feedWriteFailed")
    if error != nil, tag?.pendingMeal != nil {
      waitingForMeal = false
      message = "Feed write failed. Refresh or retry the same meal."
      refresh(reason: "reconcile")
    }
  }

  func findKeys() {
    guard linked, canFind, reading?.power != .low else { return }
    canFind = false
    trace.note("findRequested")
    radio.findKeys()
  }

  func findAcknowledged(_ error: Error?) {
    canFind = linked
    message = error == nil ? "Find request accepted." : "Find request failed. Try again nearby."
    trace.note(error == nil ? "findWriteAcknowledged" : "findWriteFailed")
  }

  func setAlerts(_ value: Bool) {
    guard !trace.recording else { return }
    alertPreferenceVersion += 1
    let version = alertPreferenceVersion
    if !value {
      alerts = false
      defaults.set(false, forKey: "companion.alerts")
      cancelAlert()
      return
    }
    notifications.requestAuthorization(options: [.alert, .sound]) { granted, error in
      DispatchQueue.main.async {
        guard self.alertPreferenceVersion == version else { return }
        self.alerts = granted
        self.defaults.set(granted, forKey: "companion.alerts")
        self.notificationPermission = granted ? .authorized : .denied
        if !granted {
          self.report(error?.localizedDescription ?? "Allow notifications in iPhone Settings.")
        }
      }
    }
  }

  private func scheduleAlert() {
    guard alerts, let tag, tag.notificationID == nil,
      let deadline = tag.alertDeadline(graceSeconds: tuning.graceSeconds)
    else { return }
    let id = "pocketpet.separation." + UUID().uuidString
    self.tag?.notificationID = id
    saveTag()
    let content = UNMutableNotificationContent()
    content.title = "Check your keys"
    content.body = "Your iPhone lost its connection to your PocketPet."
    content.sound = .default
    let trigger = UNTimeIntervalNotificationTrigger(
      timeInterval: max(1, deadline.timeIntervalSinceNow), repeats: false)
    let request = UNNotificationRequest(identifier: id, content: content, trigger: trigger)
    trace.note("alertRequested", ["grace_s": tuning.graceSeconds])
    notifications.add(request) { error in
      DispatchQueue.main.async {
        guard self.tag?.notificationID == id else {
          self.notifications.removePendingNotificationRequests(withIdentifiers: [id])
          return
        }
        if let error {
          self.tag?.notificationID = nil
          self.saveTag()
          self.report("Could not schedule a key alert: " + error.localizedDescription)
        } else {
          self.trace.note("alertScheduled")
        }
      }
    }
  }

  private func cancelAlert() {
    guard let id = tag?.notificationID else { return }
    tag?.notificationID = nil
    saveTag()
    notifications.removePendingNotificationRequests(withIdentifiers: [id])
    notifications.removeDeliveredNotifications(withIdentifiers: [id])
    trace.note("alertCleared")
  }

  func userNotificationCenter(
    _ center: UNUserNotificationCenter, willPresent notification: UNNotification,
    withCompletionHandler completion: @escaping (UNNotificationPresentationOptions) -> Void
  ) {
    DispatchQueue.main.async {
      let active = notification.request.identifier == self.tag?.notificationID && self.alerts
      if active { self.trace.note("alertWillPresentForeground") }
      completion(active ? [.banner, .sound, .list] : [])
    }
  }

  func setPlaces(_ value: Bool) {
    guard !trace.recording else { return }
    places = value
    defaults.set(value, forKey: "companion.places")
    if value {
      capturePlace()
    } else {
      location?.delegate = nil
      location = nil
      tag?.place = nil
      saveTag()
    }
  }

  private func capturePlace() {
    guard places, linked, foreground, !simulated, location == nil else { return }
    placeTarget = tag?.id
    let manager = CLLocationManager()
    location = manager
    manager.desiredAccuracy = kCLLocationAccuracyHundredMeters
    manager.delegate = self
    // Assigning the delegate delivers the initial authorization state.
  }

  func locationManagerDidChangeAuthorization(_ manager: CLLocationManager) {
    guard manager === location else { return }
    switch manager.authorizationStatus {
    case .notDetermined: manager.requestWhenInUseAuthorization()
    case .authorizedAlways, .authorizedWhenInUse:
      if foreground && linked { manager.requestLocation() }
    default:
      report("Last place needs location access in iPhone Settings.")
      location = nil
    }
  }

  func locationManager(_ manager: CLLocationManager, didUpdateLocations locations: [CLLocation]) {
    guard manager === location, tag?.id == placeTarget, linked, places else { return }
    defer { self.location = nil }
    guard let fix = locations.last, let linkedSince, fix.timestamp >= linkedSince,
      fix.horizontalAccuracy >= 0,
      abs(fix.timestamp.timeIntervalSinceNow) < 60
    else { return }
    tag?.place = LastPlace(
      latitude: fix.coordinate.latitude, longitude: fix.coordinate.longitude,
      measured: fix.timestamp)
    saveTag()
  }

  func locationManager(_ manager: CLLocationManager, didFailWithError error: Error) {
    if manager === location { location = nil }
  }

  #if targetEnvironment(simulator)
    func useSimulatedKeychain() {
      guard tag == nil else { return }
      radio.stop()
      radio = SimulatedKeychain(self)
      remember(SimulatedKeychain.id)
    }
    func simulateRange() { (radio as? SimulatedKeychain)?.toggleRange() }
    func simulateButton(hold: Bool) {
      if linked { (radio as? SimulatedKeychain)?.pressButton(hold: hold) }
    }
    func simulateMotion(x: Int16) {
      if linked { (radio as? SimulatedKeychain)?.motion(x: x) }
    }
  #endif
}
