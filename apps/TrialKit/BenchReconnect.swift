import Foundation

/// Keep a previously established bench link eligible for retry until the session ends.
struct BenchReconnect {
  enum Discovery { case offer, reconnect, ignore }

  private(set) var establishedID: UUID?
  private var retrySeconds = 1

  mutating func connected(_ id: UUID) {
    establishedID = id
    retrySeconds = 1
  }

  func discovery(of id: UUID) -> Discovery {
    guard let establishedID else { return .offer }
    return establishedID == id ? .reconnect : .ignore
  }

  mutating func retryDelay(for id: UUID) -> Int? {
    guard id == establishedID else { return nil }
    let delay = retrySeconds
    retrySeconds = min(2 * delay, 30)
    return delay
  }
}
