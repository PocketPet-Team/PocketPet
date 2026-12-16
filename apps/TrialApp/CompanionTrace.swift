import Foundation

/// Record requested radio operations against a monotonic phone clock. The trace
/// is opt-in so the daily companion does no file I/O for routine observations.
final class CompanionTrace: ObservableObject {
  @Published private(set) var recording = false
  @Published private(set) var file: URL?
  private(set) var fileIsSimulated = false
  @Published private(set) var error: String?
  private var handle: FileHandle?
  private var origin = ContinuousClock.now

  func start(
    tuning: CompanionTuning, alerts: Bool, places: Bool, simulated: Bool,
    foreground: Bool, linked: Bool
  ) {
    guard !recording else { return }
    do {
      let directory = try FileManager.default.url(
        for: .documentDirectory, in: .userDomainMask,
        appropriateFor: nil, create: true)
      let url = directory.appendingPathComponent("companion-\(UUID().uuidString).jsonl")
      try Data().write(to: url, options: .withoutOverwriting)
      handle = try FileHandle(forWritingTo: url)
      fileIsSimulated = simulated
      file = url
      origin = .now
      error = nil
      recording = true
      note(
        "start",
        [
          "schema": 1, "poll_s": tuning.pollSeconds, "alert_grace_s": tuning.graceSeconds,
          "alerts_enabled": alerts, "remember_place": places, "simulated": simulated,
          "foreground": foreground, "linked": linked,
        ])
    } catch { self.error = error.localizedDescription }
  }

  func note(_ event: String, _ fields: [String: Any] = [:]) {
    guard let handle else { return }
    let d = origin.duration(to: .now).components
    let ms = d.seconds * 1000 + d.attoseconds / 1_000_000_000_000_000
    do {
      var row = try JSONSerialization.data(
        withJSONObject: ["event": event, "phone_ms": ms, "details": fields],
        options: .sortedKeys)
      row.append(10)
      try handle.write(contentsOf: row)
    } catch {
      self.error = error.localizedDescription
      close()
    }
  }

  func stop() {
    note("end")
    close()
  }

  private func close() {
    do { try handle?.close() } catch { self.error = error.localizedDescription }
    handle = nil
    recording = false
  }
}
