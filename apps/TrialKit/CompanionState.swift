import Foundation

enum MealResult: UInt8, Codable { case none, ate, full }
enum KeychainPower: UInt8, Codable { case unavailable, normal, low }
enum CareDelivery: String { case read, notification }

enum HapticAvailability {
  static let inhibitATTCode = 0x80
  static let recoveryInstructions =
    "Disconnect all tag power and let the rail discharge. Hold the button while reconnecting power. After 2 seconds, release it, hold again for 3 seconds, then release. Keep power connected until the first Find finishes."
  case legacy, subscribing, checking, ready, unavailable, subscriptionFailed, powerCycle

  var permitsFind: Bool { self == .legacy || self == .ready }

  mutating func discovered(supported: Bool) {
    if self != .powerCycle { self = supported ? .subscribing : .legacy }
  }

  // Read the initial value only once Core Bluetooth can deliver later interlocks.
  mutating func subscriptionChanged(enabled: Bool) -> Bool {
    guard self != .powerCycle else { return false }
    self = enabled ? .checking : .subscriptionFailed
    return enabled
  }

  mutating func receive(_ bytes: [UInt8], notifying: Bool) {
    // On a single link, even a late read cannot clear a reported interlock.
    guard self != .powerCycle else { return }
    if bytes == [1, 1] {
      self = .powerCycle
      return
    }
    guard notifying else { self = .subscriptionFailed; return }
    // A queued read can arrive after subscription loss or rediscovery.
    guard self == .checking || self == .ready || self == .unavailable else { return }
    self = bytes == [1, 0] ? .ready : .unavailable
  }
}

enum PetPhase: UInt8, Codable, CaseIterable {
  case content, hungry, asleep, attentive, petted, eating, full, exploring, playing

  var title: String {
    switch self {
    case .content: return "Content"
    case .hungry: return "Feeling hungry"
    case .asleep: return "Napping"
    case .attentive: return "Looking up"
    case .petted: return "Enjoying a pat"
    case .eating: return "Eating a bite"
    case .full: return "Already full"
    case .exploring: return "Looking around"
    case .playing: return "Playing"
    }
  }
}

/// The phone's link to its keychain. Views pick the indicator from the case
/// and show `title` beside it.
enum CompanionLink: Equatable {
  case unpaired, searching, looking, connecting, reconnecting, connected, paused
  case unavailable(String)

  var title: String {
    switch self {
    case .unpaired: return "Choose your keychain"
    case .searching: return "Searching nearby…"
    case .looking: return "Looking for your keychain"
    case .connecting: return "Connecting…"
    case .reconnecting: return "Reconnecting…"
    case .connected: return "Connected"
    case .paused: return "Paused for live bench session"
    case .unavailable(let reason): return reason
    }
  }
}

/// A line shown under the care actions. A problem needs the owner to act or retry.
struct CompanionMessage: Equatable {
  let text: String
  var problem = false
}

struct CareReading: Equatable, Codable {
  let mood: UInt8
  let fullness: UInt8
  let result: MealResult
  let sequence: UInt32
  let phase: PetPhase
  let revision: UInt32
  let power: KeychainPower

  var nextMeal: UInt32 { sequence == .max ? 1 : sequence + 1 }

  func traceFields(source: CareDelivery) -> [String: Any] {
    [
      "source": source.rawValue, "sequence": sequence, "fullness": fullness,
      "mood": mood, "phase": phase.rawValue, "revision": revision, "power": power.rawValue,
    ]
  }

  init(bytes: [UInt8]) throws {
    guard bytes.count == 14 else { throw PacketError.length }
    guard bytes[0] == 1 else { throw PacketError.version }
    guard bytes[1] <= 100, bytes[2] <= 100, let result = MealResult(rawValue: bytes[3]),
      let phase = PetPhase(rawValue: bytes[8]), let power = KeychainPower(rawValue: bytes[13])
    else {
      throw PacketError.value
    }
    mood = bytes[1]
    fullness = bytes[2]
    self.result = result
    self.phase = phase
    self.power = power
    sequence = bytes[4..<8].enumerated().reduce(0) { $0 | UInt32($1.element) << (8 * $1.offset) }
    revision = bytes[9..<13].enumerated().reduce(0) { $0 | UInt32($1.element) << (8 * $1.offset) }
    guard (sequence == 0) == (result == .none) else { throw PacketError.value }
  }

  func follows(_ previous: CareReading) -> Bool {
    let distance = revision &- previous.revision
    return distance == 0 ? self == previous : distance <= UInt32(Int32.max)
  }

  static func feed(_ sequence: UInt32) -> Data {
    Data([1] + (0..<4).map { UInt8(truncatingIfNeeded: sequence >> (8 * $0)) })
  }
}

/// Read requests and notifications can finish out of order on the same link.
struct CareReadings {
  private var latest: CareReading?
  private(set) var current: CareReading?

  var batteryLow: Bool { latest?.power == .low }

  mutating func receive(_ value: CareReading) -> Bool {
    if let latest, !value.follows(latest) { return false }
    latest = value
    current = value
    return true
  }

  mutating func invalidate() {
    // Hide the stale snapshot, retaining ordering and the battery warning for this link.
    current = nil
  }
}

struct CompanionTuning: Codable, Equatable {
  static let pollChoices = [0, 1, 5, 15, 30, 60, 300]
  static let graceChoices = [5, 15, 30, 60, 120, 300]
  var pollSeconds = 0
  var graceSeconds = 30
  var valid: Bool { (0...3600).contains(pollSeconds) && (1...3600).contains(graceSeconds) }

  func shouldPoll(foreground: Bool, ready: Bool) -> Bool {
    foreground && ready && pollSeconds > 0
  }
}

struct FirmwareProfile {
  let motion: String
  let values: [String: Int]

  init(_ bytes: [UInt8]) throws {
    guard bytes.count == 30 else { throw PacketError.length }
    guard bytes[0] == 1 else { throw PacketError.version }
    let modes = ["Disabled", "Interrupt", "Polling"]
    guard modes.indices.contains(Int(bytes[1])) else { throw PacketError.value }
    motion = modes[Int(bytes[1])]
    func u16(_ i: Int) -> Int { Int(bytes[i]) | Int(bytes[i + 1]) << 8 }
    func u32(_ i: Int) -> Int { u16(i) | u16(i + 2) << 16 }
    values = [
      "motion_mode": Int(bytes[1]), "portion": Int(bytes[2]), "hungry_at": Int(bytes[3]),
      "digestion_s": u32(4), "nap_s": u32(8), "sensor_poll_ms": u32(12),
      "hold_ms": u16(16), "reaction_ms": u16(18), "tilt_counts": u16(20),
      "tilt_window_ms": u16(22), "motion_cooldown_ms": u16(24), "gen1_threshold": Int(bytes[26]),
      "gen1_duration": u16(27), "peripheral_flags": Int(bytes[29]),
    ]
  }
}

struct LastPlace: Codable {
  let latitude: Double
  let longitude: Double
  let measured: Date
}

enum BagWatchPhase: UInt8 { case off, settling, watching, moved }

struct BagWatchCommand {
  let session: UInt32
  let quietSeconds: UInt8

  var data: Data {
    Data([1, quietSeconds] + (0..<4).map { UInt8(truncatingIfNeeded: session >> (8 * $0)) })
  }
}

struct BagWatchReading: Equatable {
  let phase: BagWatchPhase
  let session: UInt32
  let quietSeconds: UInt8

  init?(_ bytes: [UInt8]) {
    guard bytes.count == 7, bytes[0] == 1, let phase = BagWatchPhase(rawValue: bytes[1]) else {
      return nil
    }
    let session = bytes[3...6].enumerated().reduce(UInt32(0)) {
      $0 | UInt32($1.element) << (8 * $1.offset)
    }
    guard
      phase == .off
        ? (session == 0 && bytes[2] == 0) : (session != 0 && (1...60).contains(bytes[2]))
    else { return nil }
    self.phase = phase
    self.session = session
    quietSeconds = bytes[2]
  }
}

struct RememberedKeychain: Codable {
  let id: UUID
  var lastSeen: Date?
  var loss: Date?
  var linked = false
  var pendingMeal: UInt32?
  var place: LastPlace?
  var notificationID: String?
  var bagSession: UInt32?
  var alertedBagSession: UInt32?

  func monitors(_ reading: BagWatchReading) -> Bool {
    linked && reading.phase != .off && reading.session == bagSession
  }

  mutating func claimBagAlert(_ reading: BagWatchReading) -> Bool {
    guard monitors(reading), reading.phase == .moved,
      alertedBagSession != reading.session
    else { return false }
    alertedBagSession = reading.session
    return true
  }

  mutating func connected(at date: Date) {
    linked = true
    lastSeen = date
    loss = nil
  }

  /// Only a previously established link starts a loss episode. Failed retries
  /// never extend the grace period or create a second notification.
  mutating func disconnected(at date: Date) -> Bool {
    bagSession = nil
    guard linked else { return false }
    linked = false
    lastSeen = date
    loss = date
    return true
  }

  mutating func unavailable() {
    bagSession = nil
    linked = false
    loss = nil
  }

  func alertDeadline(graceSeconds: Int) -> Date? {
    loss?.addingTimeInterval(TimeInterval(graceSeconds))
  }

  enum MealReceipt { case none, confirmed, retry, changed }

  mutating func beginMeal(liveReading: CareReading?) -> UInt32? {
    guard linked, let liveReading else { return nil }
    let sequence = pendingMeal ?? liveReading.nextMeal
    pendingMeal = sequence
    return sequence
  }

  mutating func reconcile(_ reading: CareReading) -> MealReceipt {
    guard let pendingMeal else { return .none }
    if reading.sequence == pendingMeal {
      self.pendingMeal = nil
      return .confirmed
    }
    if reading.nextMeal == pendingMeal { return .retry }
    self.pendingMeal = nil
    return .changed
  }
}
