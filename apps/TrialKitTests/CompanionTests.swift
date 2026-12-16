import FirmwareCare
import Foundation
import Testing
@testable import TrialKit

@Test func hapticInhibitSurvivesLateReadsUntilANewLink() {
  var status = HapticAvailability.legacy
  #expect(status.permitsFind)
  status.discovered(supported: true)
  #expect(status == .subscribing)
  let needsInitialRead = status.subscriptionChanged(enabled: true)
  #expect(needsInitialRead)
  #expect(status == .checking)
  #expect(!status.permitsFind)
  status.receive([2, 0], notifying: true)
  #expect(status == .unavailable)
  #expect(!status.permitsFind)
  status.receive([1, 0], notifying: true)
  #expect(status.permitsFind)
  status.receive([1, 1], notifying: true)
  status.discovered(supported: true)
  let readAfterInterlock = status.subscriptionChanged(enabled: true)
  #expect(!readAfterInterlock)
  status.receive([1, 0], notifying: true)
  #expect(status == .powerCycle)
  #expect(!status.permitsFind)
}

@Test func findRequiresLiveHapticNotificationsOnSupportingFirmware() {
  var status = HapticAvailability.legacy
  status.discovered(supported: true)
  status.receive([1, 0], notifying: true)
  #expect(!status.permitsFind)
  let readAfterFailure = status.subscriptionChanged(enabled: false)
  #expect(!readAfterFailure)
  status.receive([1, 0], notifying: true)
  #expect(status == .subscriptionFailed)

  let readAfterRecovery = status.subscriptionChanged(enabled: true)
  #expect(readAfterRecovery)
  #expect(!status.permitsFind)
  status.receive([1, 0], notifying: true)
  #expect(status.permitsFind)
  status.receive([1, 0], notifying: false)
  #expect(!status.permitsFind)
  let readAfterLoss = status.subscriptionChanged(enabled: false)
  #expect(!readAfterLoss)
  status.receive([1, 0], notifying: false)
  #expect(!status.permitsFind)
  status.receive([1, 1], notifying: false)
  #expect(status == .powerCycle)
}

struct CompanionTests {
  @Test func linkStatesShowTheirTitleAndPassAFailureReasonThrough() {
    #expect(CompanionLink.unpaired.title == "Choose your keychain")
    #expect(CompanionLink.reconnecting.title == "Reconnecting…")
    #expect(CompanionLink.paused.title == "Paused for live bench session")
    #expect(CompanionLink.unavailable("Bluetooth is unavailable.").title == "Bluetooth is unavailable.")
    #expect(CompanionLink.unavailable("a") != CompanionLink.unavailable("b"))
  }

  @Test func bagAlertRequiresAnExplicitLiveWatchAndIsClaimedOnceAcrossRestoration() throws {
    var bag = bag_watch()
    var phone = RememberedKeychain(id: UUID())
    let start = BagWatchCommand(session: 0x1234_5678, quietSeconds: 3)
    let bytes = Array(start.data)
    func snapshot() throws -> BagWatchReading {
      var value = [UInt8](repeating: 0, count: Int(BAG_STATUS_BYTES))
      bag_watch_encode(&bag, &value)
      return try #require(BagWatchReading(value))
    }
    phone.connected(at: Date())
    #expect(bag_watch_command(&bag, bytes, bytes.count, 0))
    #expect(try snapshot().session == start.session)
    let settlingAlert = try phone.claimBagAlert(snapshot())
    #expect(!settlingAlert)
    #expect(bag_watch_settle(&bag, 3000))
    #expect(!bag_watch_motion(&bag, 4000, 150, 1500))
    #expect(bag_watch_motion(&bag, 4200, 150, 1500))
    let moved = try snapshot()
    #expect(!phone.monitors(moved))
    let unsolicited = phone.claimBagAlert(moved)
    #expect(!unsolicited)
    phone.bagSession = start.session
    #expect(phone.monitors(moved))
    let first = phone.claimBagAlert(moved)
    #expect(first)
    var restored = try JSONDecoder().decode(
      RememberedKeychain.self, from: JSONEncoder().encode(phone))
    let duplicate = restored.claimBagAlert(moved)
    let disconnected = restored.disconnected(at: Date())
    #expect(!duplicate && disconnected)
    restored.connected(at: Date())
    let stale = restored.claimBagAlert(moved)
    #expect(restored.bagSession == nil && !restored.monitors(moved) && !stale)
    #expect(BagWatchReading([1, 3, 5, 0, 0, 0, 0]) == nil)
    #expect(BagWatchReading([1, 0, 0, 1, 0, 0, 0]) == nil)
    #expect(BagWatchReading([2, 0, 0, 0, 0, 0, 0]) == nil)
  }

  private func sample(
    _ sequence: UInt32 = 0, _ revision: UInt32 = 1,
    _ phase: PetPhase = .content, power: KeychainPower = .normal
  ) throws -> CareReading {
    var value = care_value(
      sequence: sequence, mood: 87, fullness: 60,
      result: sequence == 0 ? 0 : 1, phase: phase.rawValue, revision: revision,
      power: power.rawValue)
    var bytes = [UInt8](repeating: 0, count: Int(CARE_BYTES))
    care_encode(&bytes, &value)
    return try CareReading(bytes: bytes)
  }

  @Test func wireMatchesTheTag() throws {
    for phase in PetPhase.allCases {
      let value = try sample(0x0123_4567, 0x89AB_CDEF, phase)
      #expect(
        value.phase == phase && value.revision == 0x89AB_CDEF && value.nextMeal == 0x0123_4568)
      #expect(value.power == .normal)
      let bytes = Array(CareReading.feed(value.nextMeal))
      var requested: UInt32 = 0
      #expect(feed_decode(&requested, bytes, bytes.count) && requested == value.nextMeal)
      #expect(!feed_decode(&requested, bytes, bytes.count - 1))
    }
    var invalid = [UInt8](repeating: 0, count: Int(CARE_BYTES))
    invalid[0] = 1
    invalid[8] = 200
    #expect(throws: PacketError.value) { try CareReading(bytes: invalid) }
    #expect(throws: PacketError.length) { try CareReading(bytes: [1, 80]) }
  }

  @Test func careTracePreservesWarningAndRecoveryOnBothDeliveryPaths() throws {
    for source in [CareDelivery.read, .notification] {
      for power in [KeychainPower.unavailable, .low, .normal] {
        let fields = try sample(power: power).traceFields(source: source)
        let data = try JSONSerialization.data(withJSONObject: fields)
        let row = try #require(JSONSerialization.jsonObject(with: data) as? [String: Any])
        #expect(row["source"] as? String == source.rawValue)
        #expect(row["power"] as? Int == Int(power.rawValue))
      }
    }
  }

  @Test func delayedReadCannotOverwriteANewerNotification() throws {
    let old = try sample(4, .max, .content)
    let new = try sample(5, 0, .eating)
    #expect(new.follows(old) && !old.follows(new) && new.follows(new))
    #expect(try !sample(5, 0, .asleep).follows(new))
  }

  @Test func aFailedReadPreservesOrderingUntilTheNextLink() throws {
    var readings = CareReadings()
    let old = try sample(4, .max, .content)
    let current = try sample(5, 0, .eating, power: .low)
    let accepted = readings.receive(current)
    #expect(accepted)
    readings.invalidate()
    let stale = readings.receive(old)
    #expect(!stale && readings.current == nil && readings.batteryLow)
    let recovered = readings.receive(current)
    #expect(recovered && readings.current == current)
    let cleared = try readings.receive(sample(5, 1))
    #expect(cleared && !readings.batteryLow)
    readings = CareReadings()
    let freshLink = readings.receive(old)
    #expect(freshLink && readings.current == old)
  }

  @Test func deviceKeepsThePetAcrossAnInterruptedPhoneMeal() throws {
    var pet = pet_care()
    var wire = care_value()
    var rules = care_rules(
      digestion_ms: 1000, nap_ms: 120_000, reaction_ms: 900, motion_cooldown_ms: 10_000,
      tilt_window_ms: 2500, hold_ms: 800, tilt_threshold: 512, portion: 20, hungry_at: 25)
    care_init(&pet, 0)
    func snapshot(_ at: UInt64) throws -> CareReading {
      _ = care_publish(&wire, care_read(&pet, at, &rules))
      var bytes = [UInt8](repeating: 0, count: Int(CARE_BYTES))
      care_encode(&bytes, &wire)
      return try CareReading(bytes: bytes)
    }
    let start = Date(timeIntervalSince1970: 10)
    var phone = RememberedKeychain(id: UUID())
    phone.connected(at: start)
    let initial = try snapshot(0)
    let pending = phone.beginMeal(liveReading: initial)
    let meal = try #require(pending)
    let bytes = Array(CareReading.feed(meal))
    var requested: UInt32 = 0
    #expect(feed_decode(&requested, bytes, bytes.count))
    #expect(care_feed(&pet, requested, 1, &rules) == FEED_NEW)
    _ = phone.disconnected(at: start + 1)
    #expect(phone.beginMeal(liveReading: initial) == nil)
    care_touch(&pet, 2000)
    care_local_feed(&pet, 2800, &rules)
    #expect(care_feed(&pet, requested, 2801, &rules) == FEED_REPLAY)
    phone.connected(at: start + 3)
    let latest = try snapshot(2802)
    #expect(latest.fullness == 88 && latest.phase == .eating)
    #expect(phone.reconcile(latest) == .confirmed && phone.pendingMeal == nil)
    let settled = try snapshot(3700)
    #expect(settled.fullness == 87 && settled.phase == .content && settled.follows(latest))
  }

  @Test func offlineActionsNeverEnterAQueue() throws {
    var tag = RememberedKeychain(id: UUID())
    let now = Date(timeIntervalSince1970: 1000)
    let before = try sample()
    #expect(tag.beginMeal(liveReading: before) == nil)
    tag.connected(at: now)
    #expect(tag.beginMeal(liveReading: nil) == nil)
    #expect(tag.beginMeal(liveReading: before) == 1)
    let lost = tag.disconnected(at: now)
    #expect(lost)
    #expect(tag.beginMeal(liveReading: before) == nil && tag.pendingMeal == 1)
    let data = try JSONEncoder().encode(tag)
    var restored = try JSONDecoder().decode(RememberedKeychain.self, from: data)
    restored.connected(at: now)
    #expect(restored.beginMeal(liveReading: nil) == nil)
    #expect(restored.reconcile(before) == .retry)
    #expect(restored.beginMeal(liveReading: before) == 1)
    #expect(try restored.reconcile(sample(1, 2, .eating)) == .confirmed)
    #expect(restored.pendingMeal == nil)
    #expect(try restored.beginMeal(liveReading: sample(1, 3)) == 2)
    #expect(try restored.reconcile(sample(8, 10)) == .changed)
  }

  @Test func separationIsOneEpisodeUntilReconnect() {
    var tag = RememberedKeychain(id: UUID())
    let start = Date(timeIntervalSince1970: 1000)
    #expect(!tag.disconnected(at: start) && tag.alertDeadline(graceSeconds: 5) == nil)
    tag.connected(at: start)
    let initialLoss = tag.disconnected(at: start + 1)
    #expect(initialLoss)
    #expect(tag.alertDeadline(graceSeconds: 5) == start + 6)
    let duplicate = tag.disconnected(at: start + 4)
    #expect(!duplicate)
    #expect(tag.alertDeadline(graceSeconds: 5) == start + 6)
    tag.connected(at: start + 5)
    #expect(tag.alertDeadline(graceSeconds: 5) == nil)
    let nextLoss = tag.disconnected(at: start + 10)
    #expect(nextLoss)
    #expect(tag.alertDeadline(graceSeconds: 30) == start + 40)
    tag.unavailable()
    #expect(tag.alertDeadline(graceSeconds: 30) == nil && !tag.disconnected(at: start + 41))
  }

  @Test func pollingOnlyRunsInTheSelectedCondition() {
    var tuning = CompanionTuning()
    #expect(!tuning.shouldPoll(foreground: true, ready: true))
    for seconds in CompanionTuning.pollChoices where seconds > 0 {
      tuning.pollSeconds = seconds
      #expect(tuning.shouldPoll(foreground: true, ready: true))
      #expect(!tuning.shouldPoll(foreground: false, ready: true))
      #expect(!tuning.shouldPoll(foreground: true, ready: false))
    }
    #expect(CompanionTuning(pollSeconds: 7, graceSeconds: 42).valid)
    #expect(!CompanionTuning(pollSeconds: -1, graceSeconds: 1).valid)
    #expect(!CompanionTuning(pollSeconds: 0, graceSeconds: 0).valid)
    #expect(!CompanionTuning(pollSeconds: 3601, graceSeconds: 30).valid)
  }

  @Test func firmwareTimingComesFromTheReportedProfile() throws {
    let bytes: [UInt8] = [
      1, 2, 25, 25, 60, 0, 0, 0, 120, 0, 0, 0, 250, 0, 0, 0,
      0xe8, 3, 0x84, 3, 0, 2, 0xc4, 9, 0x10, 0x27, 10, 1, 0, 4,
    ]
    let profile = try FirmwareProfile(bytes)
    #expect(profile.motion == "Polling")
    #expect(profile.values["sensor_poll_ms"] == 250 && profile.values["hold_ms"] == 1000)
    #expect(
      profile.values["motion_cooldown_ms"] == 10000 && profile.values["peripheral_flags"] == 4)
    #expect(throws: PacketError.length) { try FirmwareProfile(Array(bytes.dropLast())) }
  }
}
