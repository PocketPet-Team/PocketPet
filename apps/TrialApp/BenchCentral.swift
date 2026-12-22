import Combine
import CoreBluetooth
import Foundation

/// All callbacks and UI actions run on the main queue. Only an explicitly
/// selected peripheral is eligible for reconnect during this session.
final class BenchCentral: NSObject, ObservableObject, CBCentralManagerDelegate, CBPeripheralDelegate
{
  private static let service = PetUUID.service
  private static let state = PetUUID.state
  private static let find = PetUUID.find
  private static let rq2 = PetUUID.rq2
  private static let rq2Clock = PetUUID.rq2Clock
  private static let sensorSleepUnverifiedATTCode = 0x81
  private static let panelUnavailableATTCode = 0x82
  private static let sensorSleepIssue =
    "Discard this power run. Accelerometer sleep could not be verified."
  private static let panelIssue =
    "Discard this power run. Start a new session after verifying that the display has recovered."

  struct Candidate: Identifiable {
    let peripheral: CBPeripheral
    let signal: Int
    var id: UUID { peripheral.identifier }
  }

  @Published private(set) var candidates: [Candidate] = []
  @Published private(set) var active = false
  /// Where the session stands. The raw value is the text shown to the operator.
  enum Phase: String {
    case ready = "Ready"
    case checking = "Checking Bluetooth"
    case scanning = "Scanning"
    case connecting = "Connecting"
    case reconnecting = "Reconnecting"
    case discovering = "Discovering service"
    case connected = "Connected"
    case ended = "Session ended"
    case unauthorized = "Bluetooth permission required"
    case unavailable = "Bluetooth unavailable"
    case serviceUnavailable = "Service unavailable"
    case discoveryFailed = "Discovery failed"
  }

  @Published private(set) var phase = Phase.ready
  /// The operator-facing status. Once connected, a vibration problem replaces "Connected".
  var status: String {
    guard phase == .connected else { return phase.rawValue }
    switch haptics {
    case .powerCycle: return HapticAvailability.recoveryInstructions
    case .unavailable, .subscriptionFailed: return "Reconnect to check vibration availability"
    default: return phase.rawValue
    }
  }
  struct Entry: Identifiable {
    let id: Int
    let ms: Int64
    let event: String
  }

  /// The newest logged rows, for the operator. The file keeps the full session.
  @Published private(set) var recent: [Entry] = []
  private var logged = 0
  @Published private var findWritable = false
  @Published private var haptics = HapticAvailability.legacy
  var canFind: Bool { findWritable && haptics.permitsFind }
  @Published private(set) var canReadParameters = false
  @Published private(set) var powerRunIssue: String?
  @Published private(set) var displayPreflight: String?
  @Published private(set) var file: URL?
  @Published private(set) var logError: String?
  private var log: FileHandle?
  private var start = ContinuousClock.now
  private var central: CBCentralManager?
  private var peer: CBPeripheral?
  private var find: CBCharacteristic?
  private var hapticStatus: CBCharacteristic?
  private var sensorSleep: CBCharacteristic?
  private var panelStatus: CBCharacteristic?
  private var rq2: CBCharacteristic?
  private var epoch = 0
  private var reconnect = BenchReconnect()
  private var retry: DispatchWorkItem?

  private var linkUp = false
  private var lastLinkLossMs: Int64?
  private var elapsedMs: Int64 {
    let d = start.duration(to: .now).components
    return d.seconds * 1000 + d.attoseconds / 1_000_000_000_000_000
  }

  func begin(scene: String) {
    guard !active else { return }
    let sessionID = UUID().uuidString
    do {
      let directory = try FileManager.default.url(
        for: .documentDirectory, in: .userDomainMask,
        appropriateFor: nil, create: true)
      let url = directory.appendingPathComponent("phone-\(sessionID).jsonl")
      try Data().write(to: url, options: .withoutOverwriting)
      log = try FileHandle(forWritingTo: url)
      file = url
    } catch {
      logError = error.localizedDescription
      return
    }
    logError = nil
    powerRunIssue = nil
    recent = []
    active = true
    epoch = 0
    linkUp = false
    lastLinkLossMs = nil
    start = .now
    phase = .checking
    note("sessionStarted", details: ["scene": scene, "session_id": sessionID])
    central = CBCentralManager(delegate: self, queue: .main)
  }

  func stop() {
    guard active else { return }
    active = false
    cancelRetry()
    reconnect = BenchReconnect()
    central?.stopScan()
    if let peer { central?.cancelPeripheralConnection(peer) }
    central?.delegate = nil
    peer?.delegate = nil
    central = nil
    peer = nil
    candidates.removeAll()
    resetCharacteristics()
    note("sessionEnded")
    do { try log?.close() } catch { logError = error.localizedDescription }
    log = nil
    phase = .ended
  }

  func note(_ event: String, details: [String: Any] = [:]) {
    guard let log else { return }
    let ms = elapsedMs
    let record: [String: Any] = [
      "event": event, "phone_ms": ms, "link_epoch": epoch,
      "details": details,
    ]
    do {
      var row = try JSONSerialization.data(withJSONObject: record, options: .sortedKeys)
      row.append(10)
      try log.write(contentsOf: row)
      logged += 1
      recent.insert(Entry(id: logged, ms: ms, event: event), at: 0)
      if recent.count > 40 { recent.removeLast() }
    } catch {
      logError = error.localizedDescription
    }
  }

  func connect(_ candidate: Candidate) {
    guard active, central?.state == .poweredOn, peer == nil else { return }
    requestConnection(candidate.peripheral)
  }

  private func markLinkLoss() {
    guard linkUp else { return }
    linkUp = false
    lastLinkLossMs = elapsedMs
  }

  private func cancelRetry() {
    retry?.cancel()
    retry = nil
  }

  private func requestConnection(_ peripheral: CBPeripheral) {
    cancelRetry()
    central?.stopScan()
    peer = peripheral
    peripheral.delegate = self
    candidates.removeAll()
    let retrying = reconnect.establishedID == peripheral.identifier
    phase = retrying ? .reconnecting : .connecting
    note(retrying ? "reconnectionRequested" : "connectionRequested")
    central?.connect(peripheral)
  }

  func sendFind(distance: Int, placement: String, scene: String) {
    guard canFind, let find, let peer, peer.state == .connected else { return }
    findWritable = false
    var details: [String: Any] = ["distance_m": distance, "placement": placement, "scene": scene]
    if let lastLinkLossMs { details["since_link_loss_ms"] = elapsedMs - lastLinkLossMs }
    note("findRequested", details: details)
    peer.writeValue(Data(PocketPetWire.findRequest), for: find, type: .withResponse)
  }

  func readParameters() {
    guard canReadParameters, let rq2, let peer, peer.state == .connected else { return }
    canReadParameters = false
    note("parametersRequested")
    peer.readValue(for: rq2)
  }

  private func resetCharacteristics() {
    find = nil
    rq2 = nil
    findWritable = false
    hapticStatus = nil
    sensorSleep = nil
    panelStatus = nil
    displayPreflight = nil
    canReadParameters = false
  }

  func centralManagerDidUpdateState(_ manager: CBCentralManager) {
    guard active, manager === central else { return }
    if manager.state == .poweredOn {
      if let id = reconnect.establishedID,
        let known = manager.retrievePeripherals(withIdentifiers: [id]).first
      {
        requestConnection(known)
      } else {
        phase = .scanning
        manager.scanForPeripherals(withServices: [Self.service])
      }
    } else {
      cancelRetry()
      // Switching the radio off ends the link without a disconnect callback.
      markLinkLoss()
      resetCharacteristics()
      candidates.removeAll()
      peer?.delegate = nil
      peer = nil
      phase = manager.state == .unauthorized ? .unauthorized : .unavailable
    }
    note("bluetoothState", details: ["value": manager.state.rawValue])
  }

  func centralManager(
    _ central: CBCentralManager, didDiscover peripheral: CBPeripheral,
    advertisementData: [String: Any], rssi: NSNumber
  ) {
    guard active, central === self.central, peer == nil,
      !candidates.contains(where: { $0.id == peripheral.identifier })
    else { return }
    switch reconnect.discovery(of: peripheral.identifier) {
    case .offer: candidates.append(Candidate(peripheral: peripheral, signal: rssi.intValue))
    case .reconnect: requestConnection(peripheral)
    case .ignore: break
    }
  }

  func centralManager(_ central: CBCentralManager, didConnect peripheral: CBPeripheral) {
    guard active, central === self.central, peripheral === peer else { return }
    cancelRetry()
    reconnect.connected(peripheral.identifier)
    haptics = .legacy
    epoch += 1
    linkUp = true
    phase = .discovering
    note("connected")
    peripheral.discoverServices([Self.service])
  }

  func centralManager(
    _ central: CBCentralManager, didFailToConnect peripheral: CBPeripheral,
    error: Error?
  ) {
    guard active, central === self.central, peripheral === peer else { return }
    note("connectionFailed", details: ["code": (error as NSError?)?.code ?? 0])
    cancelRetry()
    if let delay = reconnect.retryDelay(for: peripheral.identifier) {
      phase = .reconnecting
      if central.state == .poweredOn {
        let next = DispatchWorkItem { [weak self, weak central, weak peripheral] in
          guard let self, self.active, central === self.central, central?.state == .poweredOn,
            let peripheral, peripheral === self.peer, peripheral.state == .disconnected
          else { return }
          self.requestConnection(peripheral)
        }
        retry = next
        DispatchQueue.main.asyncAfter(deadline: .now() + .seconds(delay), execute: next)
      }
      return
    }
    peripheral.delegate = nil
    peer = nil
    phase = .scanning
    if central.state == .poweredOn { central.scanForPeripherals(withServices: [Self.service]) }
  }

  func centralManager(
    _ central: CBCentralManager, didDisconnectPeripheral peripheral: CBPeripheral,
    error: Error?
  ) {
    guard active, central === self.central, peripheral === peer else { return }
    resetCharacteristics()
    phase = .reconnecting
    markLinkLoss()
    note("disconnected", details: ["code": (error as NSError?)?.code ?? 0])
    if central.state == .poweredOn { requestConnection(peripheral) }
  }

  func peripheral(_ peripheral: CBPeripheral, didModifyServices invalidatedServices: [CBService]) {
    guard active, peripheral === peer,
      invalidatedServices.contains(where: { $0.uuid == Self.service })
    else { return }
    resetCharacteristics()
    note("serviceInvalidated")
    peripheral.discoverServices([Self.service])
  }

  func peripheral(_ peripheral: CBPeripheral, didDiscoverServices error: Error?) {
    guard active, peripheral === peer else { return }
    guard error == nil, let service = peripheral.services?.first(where: { $0.uuid == Self.service })
    else {
      phase = .serviceUnavailable
      note("serviceDiscoveryFailed")
      return
    }
    peripheral.discoverCharacteristics(
      [
        Self.state, Self.find, PetUUID.hapticStatus, PetUUID.sensorSleep, PetUUID.panelStatus,
        Self.rq2Clock, Self.rq2,
      ],
      for: service)
  }

  func peripheral(
    _ peripheral: CBPeripheral, didDiscoverCharacteristicsFor service: CBService,
    error: Error?
  ) {
    guard active, peripheral === peer else { return }
    guard error == nil else {
      phase = .discoveryFailed
      note("characteristicDiscoveryFailed")
      return
    }
    let chars = service.characteristics ?? []
    find = chars.first { $0.uuid == Self.find && $0.properties.contains(.write) }
    rq2 =
      chars.first { $0.uuid == Self.rq2Clock && $0.properties.contains(.read) }
      ?? chars.first { $0.uuid == Self.rq2 && $0.properties.contains(.read) }
    hapticStatus = chars.first { $0.uuid == PetUUID.hapticStatus }
    haptics.discovered(supported: hapticStatus != nil)
    findWritable = find != nil
    canReadParameters = rq2 != nil
    phase = .connected
    sensorSleep = chars.first { $0.uuid == PetUUID.sensorSleep }
    panelStatus = chars.first { $0.uuid == PetUUID.panelStatus }
    displayPreflight = panelStatus == nil ? "Unsupported by firmware" : "Checking"
    if let panelStatus {
      note("panelStatusRequested")
      peripheral.readValue(for: panelStatus)
    }
    if let sensorSleep {
      note("sensorSleepRequested")
      peripheral.readValue(for: sensorSleep)
    }
    if let hapticStatus {
      if hapticStatus.isNotifying {
        hapticSubscription(on: peripheral, characteristic: hapticStatus, enabled: true)
      } else {
        note("hapticSubscriptionRequested")
        peripheral.setNotifyValue(true, for: hapticStatus)
      }
    }
    if let state = chars.first(where: { $0.uuid == Self.state && $0.properties.contains(.notify) })
    {
      note("subscriptionRequested")
      peripheral.setNotifyValue(true, for: state)
    } else {
      note("stateUnavailable")
    }
  }

  private func hapticSubscription(
    on peripheral: CBPeripheral, characteristic: CBCharacteristic, enabled: Bool
  ) {
    note("hapticSubscription", details: ["enabled": enabled])
    if haptics.subscriptionChanged(enabled: enabled) {
      note("hapticStatusRequested")
      peripheral.readValue(for: characteristic)
    }
  }

  func peripheral(
    _ peripheral: CBPeripheral, didUpdateNotificationStateFor characteristic: CBCharacteristic,
    error: Error?
  ) {
    guard active, peripheral === peer else { return }
    if characteristic === hapticStatus {
      hapticSubscription(
        on: peripheral, characteristic: characteristic,
        enabled: error == nil && characteristic.isNotifying)
      return
    }
    note("subscription", details: ["enabled": characteristic.isNotifying && error == nil])
  }

  func peripheral(
    _ peripheral: CBPeripheral, didWriteValueFor characteristic: CBCharacteristic,
    error: Error?
  ) {
    guard active, peripheral === peer, characteristic === find else { return }
    findWritable = true
    if let error = error as NSError? {
      if error.domain == CBATTErrorDomain && error.code == HapticAvailability.inhibitATTCode {
        haptics = .powerCycle
      }
      note("findWriteFailed", details: ["domain": error.domain, "code": error.code])
    } else {
      note("findWriteAcknowledged")
    }
  }

  func peripheral(
    _ peripheral: CBPeripheral, didUpdateValueFor characteristic: CBCharacteristic,
    error: Error?
  ) {
    guard active, peripheral === peer else { return }
    if characteristic.uuid == PetUUID.panelStatus {
      guard characteristic === panelStatus else { return }
      let available = error == nil && characteristic.value == Data([1, 1])
      displayPreflight = available ? "Ready" : "Unavailable"
      if !available { powerRunIssue = Self.panelIssue }
      note("panelStatus", details: ["available": available])
      return
    }
    if characteristic === sensorSleep {
      let verified = error == nil && characteristic.value == Data([1, 1])
      if !verified { powerRunIssue = Self.sensorSleepIssue }
      note("sensorSleep", details: ["verified": verified])
      return
    }
    if characteristic === hapticStatus {
      haptics.receive(
        error == nil ? Array(characteristic.value ?? Data()) : [],
        notifying: characteristic.isNotifying)
      note("hapticStatus", details: ["powerCycleRequired": haptics == .powerCycle])
      return
    }
    if characteristic === rq2 { canReadParameters = true }
    guard error == nil, let bytes = characteristic.value.map(Array.init) else {
      if let error = error as NSError?, error.domain == CBATTErrorDomain {
        switch error.code {
        case Self.sensorSleepUnverifiedATTCode:
          powerRunIssue = Self.sensorSleepIssue
          note("sensorSleepUnverified")
        case Self.panelUnavailableATTCode:
          powerRunIssue = Self.panelIssue
          note("panelUnavailable")
        default: break
        }
      }
      note(characteristic === rq2 ? "parametersReadFailed" : "stateReadFailed")
      return
    }
    do {
      if characteristic === rq2 {
        let params = try PocketPetWire.parameters(bytes)
        let fields = try JSONSerialization.jsonObject(with: JSONEncoder().encode(params))
        note("parametersReceived", details: ["parameters": fields, "bytes": bytes])
      } else if characteristic.uuid == Self.state {
        note("stateReceived", details: ["mood": try PocketPetWire.mood(bytes), "bytes": bytes])
      }
    } catch {
      note(characteristic === rq2 ? "invalidParameters" : "invalidState", details: ["bytes": bytes])
    }
  }
}
