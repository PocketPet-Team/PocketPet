import Combine
import CoreBluetooth
import CoreLocation
import Foundation
import UserNotifications

final class CompanionModel: NSObject, ObservableObject, UNUserNotificationCenterDelegate,
  CLLocationManagerDelegate
{
  @Published private(set) var tag: RememberedKeychain?
  @Published private(set) var tuning: CompanionTuning
  @Published private(set) var alerts: Bool
  @Published private(set) var places: Bool
  @Published private(set) var notificationPermission = UNAuthorizationStatus.notDetermined
  @Published private(set) var candidates: [UUID] = []
  @Published private(set) var link = CompanionLink.unpaired
  var status: String { link.title }
  @Published private(set) var message: CompanionMessage?
  @Published private var readings = CareReadings()
  var reading: CareReading? { readings.current }
  @Published private(set) var profile: FirmwareProfile?
  @Published private(set) var linked = false
  @Published private(set) var careAvailable = false
  @Published private var findWritable = false
  var batteryLow: Bool { readings.batteryLow }
  @Published private(set) var haptics = HapticAvailability.legacy
  var canFind: Bool { linked && findWritable && !batteryLow && haptics.permitsFind }
  @Published private(set) var waitingForMeal = false
  @Published private(set) var searching = false
  @Published private(set) var bag: BagWatchReading?
  @Published private(set) var bagMessage: String?
  @Published private(set) var bagBusy = false
  @Published private(set) var canRetryBag = false
  private var bagPermissionRequest: UUID?
  private var pendingBagCommand: BagWatchCommand?
  private var bagWriteAccepted = false
  let trace = CompanionTrace()
  private(set) var foreground = false
  private(set) var benchPaused = false
  private var awaitingRead = false
  private var pollTimer: Timer?
  private var receiptCheck: DispatchWorkItem?
  private var location: CLLocationManager?
  private var requestedLocation = false
  private var placeTarget: UUID?
  private var linkedSince: Date?
  private var radio: CompanionTransport!
  private let defaults = UserDefaults.standard
  private let notifications = UNUserNotificationCenter.current()
  private var alertPreferenceVersion = 0
  private static let readFailureMessage = "Could not read the pet. Tap Refresh to try again."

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
      link = .looking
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
    link = .searching
    radio.search()
  }

  func stopSearch() {
    guard tag == nil else { return }
    radio.stop()
    candidates = []
    searching = false
    link = .unpaired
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
    link = .connecting
    message = nil
    radio.resume(id)
  }

  func forget() {
    guard !trace.recording else { return }
    clearBagNotification()
    cancelAlert()
    radio.stop()
    resetLink()
    tag = nil
    saveTag()
    message = nil
    candidates = []
    searching = false
    link = .unpaired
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
    link = .paused
  }

  func resumeAfterBench() {
    guard benchPaused else { return }
    benchPaused = false
    link = tag == nil ? .unpaired : .looking
    if let tag { radio.resume(tag.id) }
  }

  func radioAvailable() {
    link = tag == nil ? .searching : .looking
  }

  func radioUnavailable(_ reason: String) {
    message = nil
    cancelAlert()
    tag?.unavailable()
    saveTag()
    resetLink()
    candidates = []
    link = .unavailable(reason)
    trace.note("radioUnavailable")
  }

  func pairingCleared() {
    radioUnavailable("Pairing was cleared on the keychain")
    report(
      "Forget PocketPet in iPhone Settings under Bluetooth, then forget the keychain here. Press its button and pair again."
    )
    trace.note("pairingCleared")
  }

  func connected(_ id: UUID) {
    guard tag?.id == id, !benchPaused, !linked else { return }
    cancelAlert()
    let now = Date()
    linkedSince = now
    tag?.connected(at: now)
    saveTag()
    linked = true
    link = .connected
    message = nil
    trace.note("connected")
    capturePlace()
  }

  func disconnected() {
    guard tag != nil, !benchPaused else { return }
    message = nil
    resetLink()
    link = .reconnecting
    if tag?.disconnected(at: Date()) == true {
      saveTag()
      trace.note("linkLost")
      scheduleAlert()
    }
  }

  private func resetLink() {
    linked = false
    haptics = .legacy
    readings = CareReadings()
    linkedSince = nil
    location?.delegate = nil
    location = nil
    placeTarget = nil
    servicesLost()
  }

  func servicesLost() {
    bagUnavailable(nil)
    profile = nil
    findWritable = false
    careSubscriptionLost()
  }

  func careSubscriptionLost() {
    receiptCheck?.cancel()
    waitingForMeal = false
    awaitingRead = false
    readings.invalidate()
    careAvailable = false
    restartPolling()
  }

  func findReady(_ ready: Bool) { findWritable = ready }
  func hapticSupport(_ supported: Bool) { haptics.discovered(supported: supported) }
  func hapticSubscription(enabled: Bool) -> Bool { haptics.subscriptionChanged(enabled: enabled) }
  func hapticStatus(_ bytes: [UInt8], notifying: Bool) {
    haptics.receive(bytes, notifying: notifying)
    trace.note("hapticStatus", ["bytes": bytes, "powerCycleRequired": haptics == .powerCycle])
  }
  func careReady() {
    careAvailable = true
    refresh(reason: "discovery")
    restartPolling()
  }
  func report(_ text: String, problem: Bool = true) {
    message = CompanionMessage(text: text, problem: problem)
  }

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
      if bag?.phase != .off { radio.readBagWatch() }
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
    if graceChanged, tag?.loss != nil {
      report("The new delay applies to the next separation.", problem: false)
    }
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
    readings.invalidate()
    report(Self.readFailureMessage)
    trace.note("careValueFailed", ["source": source.rawValue])
  }

  func received(_ data: Data, source: CareDelivery) {
    if source == .read { awaitingRead = false }
    guard linked, careAvailable else { return }
    guard let value = try? CareReading(bytes: Array(data)) else {
      readFailed(source)
      return
    }
    guard readings.receive(value) else {
      trace.note("staleCareValue", ["revision": value.revision, "source": source.rawValue])
      return
    }
    if message?.text == Self.readFailureMessage { message = nil }
    trace.note("careValue", value.traceFields(source: source))
    switch tag?.reconcile(value) {
    case .confirmed:
      waitingForMeal = false
      receiptCheck?.cancel()
      report(
        value.result == .ate ? "Your pet ate a bite." : "Your pet is already full.",
        problem: false)
      trace.note("mealConfirmed", ["sequence": value.sequence, "result": value.result.rawValue])
      saveTag()
    case .changed:
      waitingForMeal = false
      receiptCheck?.cancel()
      report("The pet's meal history changed. Check its fullness before feeding again.")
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
    report("Waiting for the keychain…", problem: false)
    trace.note("feedRequested", ["sequence": sequence])
    startReceiptCheck(sequence)
    radio.feed(sequence)
  }

  private func startReceiptCheck(_ sequence: UInt32) {
    receiptCheck?.cancel()
    let work = DispatchWorkItem { [weak self] in
      guard let self, self.tag?.pendingMeal == sequence else { return }
      self.waitingForMeal = false
      self.report("Meal unconfirmed. Retry uses the same meal number.")
      self.refresh(reason: "receipt")
    }
    receiptCheck = work
    DispatchQueue.main.asyncAfter(deadline: .now() + 3, execute: work)
  }

  func feedAcknowledged(_ error: Error?) {
    trace.note(error == nil ? "feedWriteAcknowledged" : "feedWriteFailed")
    if error != nil, tag?.pendingMeal != nil {
      waitingForMeal = false
      report("Feed write failed. Refresh or retry the same meal.")
      refresh(reason: "reconcile")
    }
  }

  func findKeys() {
    guard canFind else { return }
    findWritable = false
    trace.note("findRequested")
    radio.findKeys()
  }

  func findAcknowledged(_ error: Error?) {
    findWritable = linked
    if let error = error as NSError?, error.domain == CBATTErrorDomain,
      error.code == HapticAvailability.inhibitATTCode {
      haptics = .powerCycle
    }
    if haptics == .powerCycle {
      message = nil
    } else if error == nil {
      report("Find request accepted.", problem: false)
    } else {
      report("Find request failed. Try again nearby.")
    }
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

  func bagUnavailable(_ reason: String?, retryable: Bool = false) {
    bagPermissionRequest = nil
    pendingBagCommand = nil
    bagWriteAccepted = false
    bagBusy = false
    bag = nil
    bagMessage = reason
    canRetryBag = retryable
  }

  func startBagWatch(quietSeconds: UInt8) {
    guard linked, let phase = bag?.phase, phase == .off || phase == .moved,
      !bagBusy, (1...60).contains(quietSeconds)
    else { return }
    let request = UUID()
    bagPermissionRequest = request
    bagBusy = true
    bagMessage = nil
    notifications.requestAuthorization(options: [.alert, .sound]) { granted, error in
      DispatchQueue.main.async {
        guard self.bagPermissionRequest == request, self.linked else { return }
        self.bagPermissionRequest = nil
        guard granted else {
          self.bagBusy = false
          self.notificationPermission = error == nil ? .denied : .notDetermined
          self.bagMessage = error?.localizedDescription
          return
        }
        self.notificationPermission = .authorized
        var session: UInt32
        repeat {
          session = UInt32.random(in: 1...UInt32.max)
        } while session == self.bag?.session || session == self.tag?.alertedBagSession
        self.sendBagCommand(BagWatchCommand(session: session, quietSeconds: quietSeconds))
      }
    }
  }

  func stopBagWatch() {
    guard linked, !bagBusy, let bag, bag.phase != .off else { return }
    sendBagCommand(BagWatchCommand(session: bag.session, quietSeconds: 0))
  }

  private func sendBagCommand(_ command: BagWatchCommand) {
    bagBusy = true
    bagMessage = nil
    pendingBagCommand = command
    bagWriteAccepted = false
    if command.quietSeconds > 0 {
      tag?.bagSession = command.session
      saveTag()
    }
    trace.note(
      command.quietSeconds == 0 ? "bagStopRequested" : "bagStartRequested",
      ["quiet_s": Int(command.quietSeconds)])
    radio.writeBagWatch(command)
  }

  func bagWriteAcknowledged(_ error: Error?) {
    guard linked, pendingBagCommand != nil else { return }
    if error != nil {
      pendingBagCommand = nil
      bagBusy = false
      bagWriteAccepted = false
      // A failed response can follow an applied write. Reconcile from the tag.
      bag = nil
      bagMessage = "Could not confirm the change. Check the keychain status before trying again."
    } else {
      bagWriteAccepted = true
    }
    radio.readBagWatch()
  }

  func receivedBag(_ data: Data) {
    guard linked else { return }
    guard let value = BagWatchReading(Array(data)) else {
      bagUnavailable("This bag watch firmware version is unsupported.")
      return
    }
    if let pending = pendingBagCommand {
      let matches =
        pending.quietSeconds == 0 ? value.phase == .off : value.session == pending.session
      guard matches else { return }
      if bagWriteAccepted {
        bagBusy = false
        pendingBagCommand = nil
        if pending.quietSeconds == 0 { clearBagNotification() }
      }
    } else if let bag, value.phase != .off, value.session != tag?.bagSession,
      value.session != bag.session
    {
      return  // A notification for a session that has already ended.
    }
    if value.session == bag?.session, let previous = bag?.phase,
      value.phase.rawValue < previous.rawValue
    {
      return
    }
    if value != bag {
      trace.note(
        "bagState", ["phase": Int(value.phase.rawValue), "quiet_s": Int(value.quietSeconds)])
    }
    if bag == nil { bagMessage = nil }
    canRetryBag = false
    bag = value
    if value.phase == .off, tag?.bagSession != nil {
      tag?.bagSession = nil
      saveTag()
    }
    if tag?.monitors(value) == true, let previous = tag?.alertedBagSession,
      previous != value.session
    {
      clearBagNotification()
    }
    if tag?.claimBagAlert(value) == true {
      saveTag()
      notifyBagMoved(session: value.session)
    }
  }

  private func bagNotificationID(_ session: UInt32) -> String? {
    tag.map { "pocketpet.bag.\($0.id.uuidString).\(session)" }
  }

  private func clearBagNotification() {
    guard let session = tag?.alertedBagSession, let id = bagNotificationID(session) else { return }
    notifications.removePendingNotificationRequests(withIdentifiers: [id])
    notifications.removeDeliveredNotifications(withIdentifiers: [id])
    tag?.alertedBagSession = nil
    saveTag()
  }

  private func notifyBagMoved(session: UInt32) {
    guard let id = bagNotificationID(session) else { return }
    let content = UNMutableNotificationContent()
    content.title = "Your bag moved"
    content.body = "PocketPet detected movement after your bag was resting."
    content.sound = .default
    trace.note("bagAlertRequested")
    notifications.add(UNNotificationRequest(identifier: id, content: content, trigger: nil)) {
      error in
      DispatchQueue.main.async {
        guard let current = self.tag?.alertedBagSession, self.bagNotificationID(current) == id
        else {
          self.notifications.removePendingNotificationRequests(withIdentifiers: [id])
          self.notifications.removeDeliveredNotifications(withIdentifiers: [id])
          return
        }
        if let error {
          self.tag?.alertedBagSession = nil
          self.saveTag()
          self.bagMessage = "Could not post the movement alert: " + error.localizedDescription
          self.trace.note("bagAlertFailed")
        } else {
          self.trace.note("bagAlertAccepted")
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
          self.notifications.removeDeliveredNotifications(withIdentifiers: [id])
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
      let bagAlert =
        self.tag?.alertedBagSession.flatMap { self.bagNotificationID($0) }
        == notification.request.identifier
      if active { self.trace.note("alertWillPresentForeground") }
      if bagAlert { self.trace.note("bagAlertWillPresentForeground") }
      completion(active || bagAlert ? [.banner, .sound, .list] : [])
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
    guard places, linked, foreground, !simulated else { return }
    if let location {
      // The permission sheet can resolve while the scene is inactive.
      updateLocationRequest(location)
      return
    }
    placeTarget = tag?.id
    let manager = CLLocationManager()
    location = manager
    requestedLocation = false
    manager.desiredAccuracy = kCLLocationAccuracyHundredMeters
    manager.delegate = self
    // Assigning the delegate delivers the initial authorization state.
  }

  func locationManagerDidChangeAuthorization(_ manager: CLLocationManager) {
    guard manager === location else { return }
    updateLocationRequest(manager)
  }

  private func updateLocationRequest(_ manager: CLLocationManager) {
    guard foreground, linked else { return }
    switch manager.authorizationStatus {
    case .notDetermined: manager.requestWhenInUseAuthorization()
    case .authorizedAlways, .authorizedWhenInUse:
      guard !requestedLocation else { return }
      requestedLocation = true
      manager.requestLocation()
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
    func simulateBagLift() {
      if linked { (radio as? SimulatedKeychain)?.liftBag() }
    }
  #endif
}
