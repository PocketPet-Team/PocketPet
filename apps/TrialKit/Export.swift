import Foundation

public struct TrialExport {
  public let manifest: Data
  public let capture: Data
  public let runID: String

  public var files: [String: Data] {
    ["trial.run.json": manifest, "synthetic.csv": capture]
  }
}

extension TrialRecorder {
  /// Both files use the same virtual clock. All currents and metadata are fixtures.
  public func export() throws -> TrialExport {
    guard isFinished, let end = events.last?.ms else { throw TrialError("Finish the trial first") }
    let id = "synthetic-" + UUID().uuidString.lowercased()
    var observations: [String: Any] = [:]
    if !separations.isEmpty {
      observations["rq3"] =
        [
          "timeout_ms": Self.reconnectLimit,
          "trials": separations.map {
            ["depart_ms": $0.depart, "return_ms": $0.back!]
          },
        ] as [String: Any]
    }
    if !updates.isEmpty {
      observations["rq4"] =
        [
          "freshness_limit_ms": Self.freshnessLimit,
          "updates": updates.map {
            ["due_ms": $0.start, "received_ms": jsonTime($0.receipt)] as [String: Any]
          },
        ] as [String: Any]
    }
    if !finds.isEmpty {
      observations["responses"] =
        [
          "source": "synthetic",
          "trials": finds.map {
            ["kind": "find", "request_ms": $0.start, "response_ms": jsonTime($0.receipt)]
          },
        ] as [String: Any]
    }
    let log = try JSONSerialization.jsonObject(with: JSONEncoder().encode(events))
    let parameterReads: [[String: Any]] = try events.filter { $0.input == .parameters }.map {
      let value = try PocketPetWire.parameters($0.bytes ?? [])
      var record: [String: Any] = [
        "ms": $0.ms, "configured_tx_dbm": value.configuredTxDBm,
        "requested_interval_us": value.requestedUs, "active_interval_us": value.activeUs,
        "peripheral_latency": value.latency, "supervision_timeout_ms": value.timeoutMs,
        "update_count": value.updateCount,
      ]
      if let clock = value.observedLFClock { record["observed_lfclk"] = clock }
      return record
    }
    let run: [String: Any] = [
      "run_id": id, "capture": "synthetic.csv", "sample_period_s": 0.001,
      "metadata": [
        "board_rev": "synthetic", "firmware_sha": "0000000", "supply_v": 3.7,
        "ambient_temp_c": 20, "phone_model": "mock", "os_version": "simulated",
        "phase": "pilot", "evidence": "synthetic",
      ] as [String: Any],
      "markers": [
        "state_channels": [0, 1],
        "states": ["0": "idle", "1": "adv_fast", "2": "adv_slow", "3": "connected"],
        "events": ["2": "button", "3": "haptic", "4": "transfer"],
      ] as [String: Any],
      "notes": "Offline replay. All samples, parameters and timestamps are synthetic.",
      "observations": observations, "phone_events": log, "parameter_reads": parameterReads,
    ]
    var csv = "Timestamp(ms),Current(uA),D0-D7\n"
    var i = 0
    for ms in 0...end {
      while i + 1 < samples.count && samples[i + 1].ms <= ms { i += 1 }
      let mask = samples[i].mask
      let levels = (0..<8).map { (mask >> $0) & 1 == 0 ? "0" : "1" }.joined()
      let current = 10 + (mask & 8 == 0 ? 0 : 20) + (mask & 16 == 0 ? 0 : 30)
      csv += "\(ms),\(current),\(levels)\n"
    }
    return TrialExport(
      manifest: try JSONSerialization.data(
        withJSONObject: run,
        options: [.prettyPrinted, .sortedKeys]), capture: Data(csv.utf8), runID: id)
  }

  private func jsonTime(_ value: Int?) -> Any {
    if let value { return value }
    return NSNull()
  }
}
