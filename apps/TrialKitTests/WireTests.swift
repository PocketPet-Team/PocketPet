import FirmwareWire
import Foundation
import Testing

@testable import TrialKit

private struct Vector: Decodable {
  let bytes: [UInt8]
  let error: PacketError.RawValue?
  let mood: UInt8?
  let offset: Int?
  let fields: LinkParameters?
}

struct WireTests {
  @Test func testSharedVectors() throws {
    let url = try #require(
      Bundle.module.url(
        forResource: "wire", withExtension: "json",
        subdirectory: "Fixtures"))
    let file = try JSONDecoder().decode([String: [Vector]].self, from: Data(contentsOf: url))
    for v in try #require(file["states"]) {
      if let value = v.mood {
        var encoded = [UInt8](repeating: 0, count: Int(STATE_BYTES))
        wire_state(&encoded, value)
        #expect(encoded == v.bytes)
        #expect(try PocketPetWire.mood(v.bytes) == value)
      } else {
        expect(v.error) { _ = try PocketPetWire.mood(v.bytes) }
      }
    }
    for v in try #require(file["find"]) {
      let status = wire_find(v.bytes, v.bytes.count, v.offset ?? 0)
      let expected = [
        "value": FIND_INVALID_VALUE, "offset": FIND_INVALID_OFFSET,
        "length": FIND_INVALID_LENGTH, "ok": FIND_ACCEPTED,
      ]
      #expect(status == expected[v.error ?? "ok"])
      expect(v.error) { try PocketPetWire.checkFind(v.bytes, offset: v.offset ?? 0) }
      if v.error == nil { #expect(v.bytes == PocketPetWire.findRequest) }
    }
    for v in try #require(file["rq2"]) {
      if let p = v.fields {
        var c = rq2_parameters(
          tx_dbm: p.configuredTxDBm, requested_units: p.requestedUnits,
          active_us: p.activeUs, latency: p.latency,
          timeout_units: p.timeoutUnits, update_count: p.updateCount)
        var encoded = [UInt8](repeating: 0, count: v.bytes.count)
        if let clock = p.observedLFClock {
          wire_rq2_clocked(&encoded, &c, clock == "RC" ? RQ2_CLOCK_RC : RQ2_CLOCK_CRYSTAL)
        } else {
          wire_rq2(&encoded, &c)
        }
        #expect(encoded == v.bytes)
        let decoded = try PocketPetWire.parameters(v.bytes)
        #expect(decoded == p)
        #expect(decoded.requestedUs == 120000)
        #expect(decoded.timeoutMs == UInt32(p.timeoutUnits) * 10)
      } else {
        expect(v.error) { _ = try PocketPetWire.parameters(v.bytes) }
      }
    }
  }

  private func expect(_ expected: String?, _ operation: () throws -> Void) {
    do {
      try operation()
      #expect(expected == nil)
    } catch {
      #expect((error as? PacketError)?.rawValue == expected)
    }
  }
}
