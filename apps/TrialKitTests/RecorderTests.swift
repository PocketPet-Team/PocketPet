import Foundation
import Testing

@testable import TrialKit

struct RecorderTests {
  @Test(arguments: Scenario.allCases)
  func completeReplay(_ scenario: Scenario) throws {
    var recorder = TrialRecorder()
    for event in scenario.events { try recorder.record(event) }
    #expect(recorder.isFinished)
    #expect(recorder.reconnectTimeouts == (scenario == .timeouts ? 1 : 0))
    #expect(recorder.findTimeouts == (scenario == .timeouts ? 1 : 0))
    let export = try recorder.export()
    let run = try #require(JSONSerialization.jsonObject(with: export.manifest) as? [String: Any])
    let obs = try #require(run["observations"] as? [String: Any])
    let rq4 = try #require(obs["rq4"] as? [String: Any])
    let updates = try #require(rq4["updates"] as? [[String: Any]])
    #expect(updates.count == 2)
    for row in updates {
      if scenario == .timeouts {
        #expect(row["received_ms"] is NSNull)
      } else {
        #expect(row["received_ms"] as? Int == 1080)
      }
    }
    #expect(throws: TrialError.self) { try recorder.record(.init(4000, .end)) }
  }

  @Test func incompleteAndInvalidEvents() throws {
    var recorder = TrialRecorder()
    try recorder.record(.init(0, .connected))
    #expect(throws: PacketError.self) { try recorder.record(.init(1, .find, [2])) }
    try recorder.record(.init(10, .find, [1]))
    #expect(throws: TrialError.self) { try recorder.record(.init(9, .depart)) }
    #expect(throws: TrialError.self) { try recorder.record(.init(2009, .end)) }
    #expect(throws: TrialError.self) { _ = try recorder.export() }
    #expect(recorder.events.count == 2)
    try recorder.record(.init(2010, .hapticOn))
    try recorder.record(.init(2011, .hapticOff))
    try recorder.record(.init(2012, .end))
    #expect(recorder.findTimeouts == 0)
    #expect(recorder.finds[0].receipt == 2010)
  }
}
