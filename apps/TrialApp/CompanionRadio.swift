import CoreBluetooth
import Foundation

enum PetUUID {
  static let snapshot = uuid(10)
  private static func uuid(_ n: Int) -> CBUUID {
    CBUUID(string: String(format: "D0F8%04X-B8BF-4FA6-A92B-FAD4AB69A07D", n))
  }
  static let service = uuid(1), state = uuid(2), find = uuid(3)
  static let rq2 = uuid(4), rq2Clock = uuid(5)
  static let careService = uuid(6), care = uuid(7), feed = uuid(8), profile = uuid(9)
}

protocol CompanionTransport: AnyObject {
  func search()
  func resume(_ id: UUID)
  func stop()
  func readCare()
  func feed(_ sequence: UInt32)
  func findKeys()
}

final class CompanionRadio: NSObject, CompanionTransport, CBCentralManagerDelegate,
  CBPeripheralDelegate
{
  private weak var model: CompanionModel?
  private var central: CBCentralManager?
  private var peer: CBPeripheral?
  private var target: UUID?
  private var candidates: [UUID: CBPeripheral] = [:]
  private var searchRequested = false
  private var care: CBCharacteristic?
  private var snapshot: CBCharacteristic?
  private var feedCommand: CBCharacteristic?
  private var findCommand: CBCharacteristic?
  private var retry: DispatchWorkItem?
  private var backoff = BenchReconnect()
  private var restoredLoss = false

  init(_ model: CompanionModel) { self.model = model }

  private func start() {
    if central == nil {
      central = CBCentralManager(
        delegate: self, queue: .main,
        options: [CBCentralManagerOptionRestoreIdentifierKey: "org.pocketpet.companion"])
    } else if central?.state == .poweredOn {
      seek()
    }
  }

  func search() {
    searchRequested = true
    start()
  }

  func resume(_ id: UUID) {
    target = id
    searchRequested = false
    backoff.connected(id)
    start()
  }

  func stop() {
    restoredLoss = false
    retry?.cancel()
    target = nil
    searchRequested = false
    central?.stopScan()
    if let peer { central?.cancelPeripheralConnection(peer) }
    peer?.delegate = nil
    peer = nil
    candidates.removeAll()
    clearServices()
  }

  private func clearServices() {
    care = nil
    snapshot = nil
    feedCommand = nil
    findCommand = nil
  }

  private func seek() {
    guard let central, central.state == .poweredOn else { return }
    if let target,
      let known = peer ?? candidates[target]
        ?? central.retrievePeripherals(withIdentifiers: [target]).first
    {
      central.stopScan()
      peer = known
      known.delegate = self
      switch known.state {
      case .connected: discover(known)
      case .disconnected: central.connect(known)
      default: break
      }
    } else if target != nil || searchRequested {
      central.scanForPeripherals(withServices: [PetUUID.service])
    }
  }

  func centralManager(_ central: CBCentralManager, willRestoreState dict: [String: Any]) {
    let restored = dict[CBCentralManagerRestoredStatePeripheralsKey] as? [CBPeripheral] ?? []
    for p in restored {
      if p.identifier == target {
        peer = p
        p.delegate = self
        restoredLoss = p.state == .connecting || p.state == .disconnected
      } else {
        central.cancelPeripheralConnection(p)
      }
    }
  }

  func centralManagerDidUpdateState(_ central: CBCentralManager) {
    switch central.state {
    case .poweredOn:
      guard target != nil || searchRequested else { return }
      model?.radioAvailable()
      if restoredLoss {
        restoredLoss = false
        model?.disconnected()
      }
      seek()
    case .unknown: break
    default:
      restoredLoss = false
      retry?.cancel()
      peer?.delegate = nil
      peer = nil
      candidates.removeAll()
      clearServices()
      model?.radioUnavailable(
        central.state == .unauthorized
          ? "Allow Bluetooth in Settings." : "Bluetooth is unavailable.")
    }
  }

  func centralManager(
    _ central: CBCentralManager, didDiscover peripheral: CBPeripheral,
    advertisementData: [String: Any], rssi: NSNumber
  ) {
    let id = peripheral.identifier
    guard target == id || (target == nil && searchRequested) else { return }
    candidates[id] = peripheral
    if target == id { seek() } else { model?.found(id) }
  }

  private func discover(_ p: CBPeripheral) {
    model?.connected(p.identifier)
    p.discoverServices([PetUUID.service, PetUUID.careService])
  }

  func centralManager(_ central: CBCentralManager, didConnect peripheral: CBPeripheral) {
    guard peripheral === peer, peripheral.identifier == target else { return }
    retry?.cancel()
    backoff.connected(peripheral.identifier)
    discover(peripheral)
  }

  func centralManager(
    _ central: CBCentralManager, didDisconnectPeripheral peripheral: CBPeripheral,
    error: Error?
  ) {
    guard peripheral === peer, peripheral.identifier == target else { return }
    clearServices()
    if central.state == .poweredOn {
      model?.disconnected()
      seek()
    } else {
      model?.radioUnavailable("Bluetooth is unavailable.")
    }
  }

  func centralManager(
    _ central: CBCentralManager, didFailToConnect peripheral: CBPeripheral,
    error: Error?
  ) {
    guard peripheral === peer, peripheral.identifier == target,
      let delay = backoff.retryDelay(for: peripheral.identifier)
    else { return }
    retry?.cancel()
    let work = DispatchWorkItem { [weak self, weak peripheral] in
      guard let self, let peripheral, self.peer === peripheral,
        self.target == peripheral.identifier
      else { return }
      self.seek()
    }
    retry = work
    DispatchQueue.main.asyncAfter(deadline: .now() + .seconds(delay), execute: work)
  }

  func peripheral(_ peripheral: CBPeripheral, didModifyServices invalidatedServices: [CBService]) {
    guard peripheral === peer,
      invalidatedServices.contains(where: {
        [PetUUID.service, PetUUID.careService].contains($0.uuid)
      })
    else { return }
    clearServices()
    model?.servicesLost()
    peripheral.discoverServices([PetUUID.service, PetUUID.careService])
  }

  func peripheral(_ peripheral: CBPeripheral, didDiscoverServices error: Error?) {
    guard peripheral === peer else { return }
    guard error == nil, let services = peripheral.services else {
      model?.report("Service discovery failed. Reconnect to retry.")
      return
    }
    if !services.contains(where: { $0.uuid == PetUUID.careService }) {
      model?.report("Install the companion firmware to feed this pet.")
    }
    for s in services where [PetUUID.service, PetUUID.careService].contains(s.uuid) {
      peripheral.discoverCharacteristics(
        s.uuid == PetUUID.service
          ? [PetUUID.find] : [PetUUID.care, PetUUID.feed, PetUUID.profile, PetUUID.snapshot],
        for: s)
    }
  }

  func peripheral(
    _ peripheral: CBPeripheral, didDiscoverCharacteristicsFor service: CBService,
    error: Error?
  ) {
    guard peripheral === peer else { return }
    guard error == nil else {
      model?.report("Could not discover keychain controls.")
      return
    }
    let chars = service.characteristics ?? []
    if service.uuid == PetUUID.service {
      findCommand = chars.first { $0.uuid == PetUUID.find && $0.properties.contains(.write) }
      model?.findReady(findCommand != nil)
    } else if service.uuid == PetUUID.careService {
      if let profile = chars.first(where: {
        $0.uuid == PetUUID.profile && $0.properties.contains(.read)
      }) {
        peripheral.readValue(for: profile)
      }
      care = chars.first { $0.uuid == PetUUID.care && $0.properties.contains(.read) }
      feedCommand = chars.first { $0.uuid == PetUUID.feed && $0.properties.contains(.write) }
      snapshot = chars.first { $0.uuid == PetUUID.snapshot && $0.properties.contains(.read) }
      if let care, feedCommand != nil, snapshot != nil {
        if care.isNotifying {
          model?.careReady()
        } else {
          peripheral.setNotifyValue(true, for: care)
        }
      } else {
        model?.report("This firmware is missing pet care controls.")
      }
    }
  }

  func peripheral(
    _ peripheral: CBPeripheral, didUpdateNotificationStateFor characteristic: CBCharacteristic,
    error: Error?
  ) {
    guard peripheral === peer, characteristic === care else { return }
    if error == nil && characteristic.isNotifying {
      model?.careReady()
    } else {
      model?.report("Cannot subscribe to pet updates. Reconnect to try again.")
    }
  }

  func readCare() {
    guard let peer, peer.identifier == target, peer.state == .connected, let snapshot else {
      model?.readFailed()
      return
    }
    peer.readValue(for: snapshot)
  }
  func feed(_ sequence: UInt32) {
    guard let peer, peer.identifier == target, peer.state == .connected, let feedCommand else {
      model?.feedAcknowledged(CBError(.notConnected))
      return
    }
    peer.writeValue(CareReading.feed(sequence), for: feedCommand, type: .withResponse)
  }
  func findKeys() {
    guard let peer, peer.identifier == target, peer.state == .connected, let findCommand else {
      model?.findAcknowledged(CBError(.notConnected))
      return
    }
    peer.writeValue(Data(PocketPetWire.findRequest), for: findCommand, type: .withResponse)
  }

  func peripheral(
    _ peripheral: CBPeripheral, didUpdateValueFor characteristic: CBCharacteristic,
    error: Error?
  ) {
    guard peripheral === peer else { return }
    if characteristic.uuid == PetUUID.profile {
      if error == nil, let data = characteristic.value { model?.receivedProfile(data) }
      return
    }
    guard characteristic === care || characteristic === snapshot else { return }
    let source: CareDelivery = characteristic === snapshot ? .read : .notification
    guard error == nil, let data = characteristic.value else {
      model?.readFailed(source)
      return
    }
    model?.received(data, source: source)
  }

  func peripheral(
    _ peripheral: CBPeripheral, didWriteValueFor characteristic: CBCharacteristic,
    error: Error?
  ) {
    guard peripheral === peer else { return }
    if characteristic === feedCommand { model?.feedAcknowledged(error) }
    if characteristic === findCommand { model?.findAcknowledged(error) }
  }
}
