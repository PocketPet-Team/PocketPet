import Foundation

public enum Input: String, Codable {
  case connected, disconnected, depart, phoneReturn, slowAdvertising
  case parameters, updateDue, transferStart, transferEnd, stateReceived
  case find, hapticOn, hapticOff, end
}

public struct TrialEvent: Codable {
  public let ms: Int
  public let input: Input
  public let bytes: [UInt8]?

  public init(_ ms: Int, _ input: Input, _ bytes: [UInt8]? = nil) {
    self.ms = ms
    self.input = input
    self.bytes = bytes
  }
}

public enum Scenario: String, CaseIterable, Identifiable, Sendable {
  case recovered, timeouts, lateFind
  public var id: Self { self }
  public var title: String {
    switch self {
    case .recovered: return "Recovery and delivery"
    case .timeouts: return "Missed deadlines"
    case .lateFind: return "Late Find response"
    }
  }

  public var events: [TrialEvent] {
    var rows: [TrialEvent] = [
      .init(0, .connected),
      .init(10, .parameters, [1, 252, 96, 0, 48, 117, 0, 0, 2, 0, 144, 1, 4, 3, 2, 1]),
      .init(100, .depart), .init(120, .disconnected), .init(220, .slowAdvertising),
      .init(300, .phoneReturn), .init(self == .timeouts ? 800 : 380, .connected),
      .init(900, .find, PocketPetWire.findRequest), .init(1000, .updateDue),
      .init(1020, .updateDue),
    ]
    if self != .timeouts {
      rows += [
        .init(1060, .transferStart), .init(1070, .transferEnd),
        .init(1080, .stateReceived, [1, 86]),
      ]
      let onset = self == .lateFind ? 2910 : 1100
      rows += [.init(onset, .hapticOn), .init(onset + 20, .hapticOff)]
    }
    return rows + [.init(3100, .end)]
  }
}

public struct TrialError: LocalizedError {
  public let message: String
  public init(_ message: String) { self.message = message }
  public var errorDescription: String? { message }
}

struct Separation {
  let depart: Int
  var back: Int?
  var recovery: Int?
}

struct Observation {
  let start: Int
  var receipt: Int?
}

struct Sample {
  let ms: Int
  let mask: Int
}

public struct TrialRecorder {
  private(set) var runID: String?
  public static let reconnectLimit = 200
  public static let freshnessLimit = 100
  public static let findLimit = 2000

  public private(set) var events: [TrialEvent] = []
  public var isFinished: Bool { runID != nil }
  public private(set) var parameters: LinkParameters?
  public private(set) var mood: UInt8?
  var separations: [Separation] = []
  var finds: [Observation] = []
  var updates: [Observation] = []
  var samples: [Sample] = []
  private var pendingUpdates: [Int] = []
  private var inFlightUpdates: [Int] = []
  private var awaitingReceipt: [Int] = []
  private var openFind: Int?
  private var state = 0
  private var haptic = false
  private var transfer = false

  public init() {}

  public var linkLabel: String {
    ["Idle", "Fast advertising", "Slow advertising", "Connected"][state]
  }

  public var reconnectTimeouts: Int {
    let now = events.last?.ms ?? 0
    return separations.filter { trial in
      guard let back = trial.back else { return false }
      return trial.recovery.map { $0 - back > Self.reconnectLimit }
        ?? (now - back >= Self.reconnectLimit)
    }.count
  }

  public var findTimeouts: Int {
    let now = events.last?.ms ?? 0
    return finds.filter { $0.receipt == nil && now - $0.start >= Self.findLimit }.count
  }

  /// One millisecond is one capture sample. The bound keeps imported offline
  /// scripts small enough to export on a phone.
  public mutating func record(_ event: TrialEvent) throws {
    let t = event.ms
    func require(_ ok: Bool, _ reason: String) throws {
      if !ok { throw TrialError("\(event.input.rawValue) at \(t) ms: \(reason)") }
    }
    try require(!isFinished, "the trial has ended")
    try require((0...60_000).contains(t) && t > (events.last?.ms ?? -1), "invalid clock")
    try require(
      events.first != nil || (event.input == .connected && t == 0),
      "begin with an established link at 0 ms")
    let bytes = event.bytes ?? []
    switch event.input {
    case .connected:
      try require(state != 3, "already connected")
      if let last = separations.indices.last, separations[last].recovery == nil {
        try require(separations[last].back != nil, "phone has not returned")
        separations[last].recovery = t
      }
      state = 3
    case .disconnected:
      try require(state == 3, "link is down")
      state = 1
      // A lost in-flight notification can be superseded by a later snapshot.
      pendingUpdates = awaitingReceipt + inFlightUpdates + pendingUpdates
      inFlightUpdates = []
      awaitingReceipt = []
      transfer = false
      parameters = nil
    case .slowAdvertising:
      try require(state == 1, "fast advertising must be active")
      state = 2
    case .depart:
      try require(
        state == 3 && (separations.isEmpty || separations.last?.recovery != nil),
        "departure requires a connected phone and a closed previous trial")
      separations.append(Separation(depart: t))
    case .phoneReturn:
      guard let last = separations.indices.last else { throw TrialError("Missing departure") }
      try require(
        state != 3 && separations[last].back == nil && separations[last].depart < t,
        "return must follow separation and link loss")
      separations[last].back = t
    case .parameters:
      try require(state == 3, "RQ2 requires a link")
      parameters = try PocketPetWire.parameters(bytes)
    case .find:
      try PocketPetWire.checkFind(bytes)
      try require(state == 3 && !haptic, "Find requires an idle actuator and a link")
      if let i = openFind {
        try require(t - finds[i].start > Self.findLimit, "previous Find is pending")
      }
      finds.append(Observation(start: t))
      openFind = finds.count - 1
    case .hapticOn:
      guard let i = openFind else { throw TrialError("Haptic onset without Find") }
      try require(!haptic, "actuator already active")
      finds[i].receipt = t
      openFind = nil
      haptic = true
    case .hapticOff:
      try require(haptic, "actuator is idle")
      haptic = false
    case .updateDue:
      pendingUpdates.append(updates.count)
      updates.append(Observation(start: t))
    case .transferStart:
      try require(
        state == 3 && !transfer && awaitingReceipt.isEmpty && !pendingUpdates.isEmpty,
        "transfer requires a link and pending state")
      inFlightUpdates = pendingUpdates
      pendingUpdates = []
      transfer = true
    case .transferEnd:
      try require(transfer, "no transfer in progress")
      awaitingReceipt += inFlightUpdates
      inFlightUpdates = []
      transfer = false
    case .stateReceived:
      try require(state == 3 && !awaitingReceipt.isEmpty, "no completed transfer to receive")
      mood = try PocketPetWire.mood(bytes)
      for index in awaitingReceipt { updates[index].receipt = t }
      awaitingReceipt = []
    case .end:
      try require(!haptic && !transfer && t > 0, "finish after the final marker edge")
      for trial in separations {
        guard let back = trial.back else { throw TrialError("Missing return") }
        try require(
          trial.recovery != nil || t - back >= Self.reconnectLimit,
          "reconnection deadline has not elapsed")
      }
      try require(
        finds.allSatisfy { $0.receipt != nil || t - $0.start >= Self.findLimit },
        "Find deadline has not elapsed")
      try require(
        updates.allSatisfy { $0.receipt != nil || t - $0.start >= Self.freshnessLimit },
        "freshness deadline has not elapsed")
      runID = "synthetic-" + UUID().uuidString.lowercased()
    }
    let mask = state | (haptic ? 8 : 0) | (transfer ? 16 : 0)
    samples.append(Sample(ms: t, mask: mask))
    events.append(event)
  }
}
