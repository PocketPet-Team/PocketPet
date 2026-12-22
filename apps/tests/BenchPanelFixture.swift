// Exercise the recorder's delegate methods with Core Bluetooth value types
// and a peripheral that records GATT requests without opening a radio link.
protocol CBCentralManagerDelegate: AnyObject {}
protocol CBPeripheralDelegate: AnyObject {}

final class CBCentralManager {
  weak var delegate: CBCentralManagerDelegate?
  var state = CBManagerState.poweredOn
  init(delegate: CBCentralManagerDelegate?, queue: DispatchQueue) { self.delegate = delegate }
  func retrievePeripherals(withIdentifiers: [UUID]) -> [CBPeripheral] { [] }
  func scanForPeripherals(withServices: [CBUUID]) {}
  func cancelPeripheralConnection(_ tag: CBPeripheral) {}
  func connect(_ tag: CBPeripheral) {}
  func stopScan() {}
}

final class CBPeripheral {
  weak var delegate: CBPeripheralDelegate?
  let identifier = UUID()
  let state = CBPeripheralState.connected
  var services: [CBService]?
  var requested: [CBUUID] = []
  var reads: [CBUUID] = []
  var subscriptions: [CBUUID] = []
  func discoverServices(_ ids: [CBUUID]) {}
  func discoverCharacteristics(_ ids: [CBUUID], for service: CBService) { requested = ids }
  func readValue(for c: CBCharacteristic) { reads.append(c.uuid) }
  func setNotifyValue(_ enabled: Bool, for c: CBCharacteristic) { subscriptions.append(c.uuid) }
  func writeValue(_ data: Data, for c: CBCharacteristic, type: CBCharacteristicWriteType) {}
}

extension BenchCentral {
  fileprivate func attach(_ tag: CBPeripheral, to radio: CBCentralManager? = nil) {
    active = true
    peer = tag
    central = radio
  }
  fileprivate var linkLossMs: Int64? { lastLinkLossMs }
}

let recorder = BenchCentral()
let tag = CBPeripheral()
recorder.attach(tag)
let service = CBMutableService(type: PetUUID.service, primary: true)
let stateValue = CBMutableCharacteristic(
  type: PetUUID.state, properties: [.notify, .read], value: nil, permissions: .readable)
let findValue = CBMutableCharacteristic(
  type: PetUUID.find, properties: .write, value: nil, permissions: .writeable)
let statusID = CBUUID(string: "D0F8000E-B8BF-4FA6-A92B-FAD4AB69A07D")
let panel = CBMutableCharacteristic(
  type: statusID, properties: .read, value: nil, permissions: .readable)
tag.services = [service]
recorder.peripheral(tag, didDiscoverServices: nil)
service.characteristics = [stateValue, findValue, panel].filter { tag.requested.contains($0.uuid) }
recorder.peripheral(tag, didDiscoverCharacteristicsFor: service, error: nil)
precondition(tag.reads == [statusID] && recorder.displayPreflight == "Checking")
precondition(tag.subscriptions == [PetUUID.state] && !recorder.canReadParameters)
stateValue.value = Data([1, 82])
recorder.peripheral(tag, didUpdateValueFor: stateValue, error: nil)
precondition(recorder.displayPreflight == "Checking")
panel.value = Data([1, 0])
recorder.peripheral(tag, didUpdateValueFor: panel, error: nil)
recorder.peripheral(tag, didUpdateValueFor: stateValue, error: nil)
precondition(recorder.powerRunIssue != nil && recorder.canFind)

let legacy = BenchCentral()
let olderTag = CBPeripheral()
legacy.attach(olderTag)
service.characteristics = [stateValue, findValue]
legacy.peripheral(olderTag, didDiscoverCharacteristicsFor: service, error: nil)
precondition(olderTag.reads.isEmpty && legacy.canFind && legacy.powerRunIssue == nil)
precondition(olderTag.subscriptions == [PetUUID.state])

for (bytes, error, ready) in [
  (Data([1, 1]), nil as NSError?, true),
  (Data([2, 1]), nil, false),
  (Data([1, 1]), NSError(domain: CBATTErrorDomain, code: 0x82), false),
] {
  let client = BenchCentral()
  let peer = CBPeripheral()
  client.attach(peer)
  service.characteristics = [panel]
  client.peripheral(peer, didDiscoverCharacteristicsFor: service, error: nil)
  panel.value = bytes
  client.peripheral(peer, didUpdateValueFor: panel, error: error)
  precondition((client.powerRunIssue == nil) == ready)
}

// Switching Bluetooth off ends the link without a disconnect callback. The
// time since link loss must count from there, and only for an actual link.
let radio = CBCentralManager(delegate: nil, queue: .main)
let toggled = BenchCentral()
let toggledTag = CBPeripheral()
toggled.attach(toggledTag, to: radio)
toggled.centralManager(radio, didConnect: toggledTag)
precondition(toggled.linkLossMs == nil)
radio.state = .poweredOff
toggled.centralManagerDidUpdateState(radio)
let marked = toggled.linkLossMs
precondition(marked != nil)
Thread.sleep(forTimeInterval: 0.02)
toggled.centralManagerDidUpdateState(radio)
precondition(toggled.linkLossMs == marked)
