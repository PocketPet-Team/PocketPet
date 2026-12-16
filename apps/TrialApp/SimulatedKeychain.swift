#if targetEnvironment(simulator)
  import Foundation

  /// Local inputs only. No radio, motor, or location sample is simulated as a measurement.
  final class SimulatedKeychain: CompanionTransport {
    static let id = UUID(uuidString: "6151F436-54AE-4143-ACE0-622B49A2AA10")!
    private weak var model: CompanionModel?
    private var pet = pet_care()
    private var published = care_value()
    private var mood = pet_state()
    private var inRange = false
    private var timer: Timer?
    private var bag = bag_watch()
    private var bagTimer: Timer?
    private var rules = care_rules(
      digestion_ms: 600_000, nap_ms: 120_000, reaction_ms: 900,
      motion_cooldown_ms: 10_000, tilt_window_ms: 2500, hold_ms: 800, tilt_threshold: 512,
      portion: 25, hungry_at: 25)
    private var now: UInt64 { UInt64(ProcessInfo.processInfo.systemUptime * 1000) }

    init(_ model: CompanionModel) {
      self.model = model
      care_init(&pet, now)
      if let data = UserDefaults.standard.data(forKey: "simulator.pet") {
        let bytes = Array(data)
        _ = care_restore(&pet, bytes, bytes.count)
      }
      pet_init(&mood, now)
      mood.mood = pet.value.mood
    }

    func search() { model?.found(Self.id) }
    func resume(_ id: UUID) {
      guard id == Self.id else { return }
      inRange = true
      model?.connected(id)
      model?.findReady(true)
      model?.careReady()
      readBagWatch()
      armDeadline()
    }
    func stop() {
      inRange = false
      timer?.invalidate()
      bagTimer?.invalidate()
      bag = bag_watch()
    }
    func toggleRange() {
      if inRange {
        stop()
        model?.disconnected()
      } else {
        resume(Self.id)
      }
    }

    private func packet() -> Data {
      if now - mood.last_decay_ms >= UInt64(PET_MOOD_DECAY_MS) {
        var action = PET_ACTION_NONE
        _ = pet_step(&mood, PET_EVENT_ROUTINE_SYNC_DUE, now, &action)
        pet.value.mood = mood.mood
      }
      _ = care_publish(&published, care_read(&pet, now, &rules))
      var bytes = [UInt8](repeating: 0, count: Int(CARE_BYTES))
      care_encode(&bytes, &published)
      return Data(bytes)
    }

    func readCare() {
      if inRange { model?.received(packet(), source: .read) }
    }
    private func notify() {
      if inRange { model?.received(packet(), source: .notification) }
    }
    func feed(_ sequence: UInt32) {
      guard inRange else { return }
      _ = care_feed(&pet, sequence, now, &rules)
      let data = packet()
      UserDefaults.standard.set(
        Data(data.prefix(Int(CARE_CHECKPOINT_BYTES))), forKey: "simulator.pet")
      model?.feedAcknowledged(nil)
      model?.received(data, source: .notification)
      armDeadline()
    }
    func pressButton(hold: Bool) {
      guard !pet.held else { return }
      let duration: UInt64 = hold ? UInt64(rules.hold_ms) : 100
      care_touch(&pet, now)
      notify()
      DispatchQueue.main.asyncAfter(deadline: .now() + .milliseconds(Int(duration))) {
        if hold {
          care_local_feed(&self.pet, self.now, &self.rules)
        } else {
          var action = PET_ACTION_NONE
          _ = pet_step(&self.mood, PET_EVENT_BUTTON, self.now, &action)
          self.pet.value.mood = self.mood.mood
          care_pet(&self.pet, self.now, &self.rules)
        }
        UserDefaults.standard.set(
          Data(self.packet().prefix(Int(CARE_CHECKPOINT_BYTES))), forKey: "simulator.pet")
        self.notify()
        self.armDeadline()
      }
    }
    func motion(x: Int16) {
      guard inRange else { return }
      if bag_watch_motion(&bag, now, 150, 1500) { readBagWatch() }
      scheduleBagDeadline()
      if care_motion(&pet, x, 0, 0, now, &rules) {
        notify()
        armDeadline()
      }
    }
    func readBagWatch() {
      guard inRange else { return }
      var bytes = [UInt8](repeating: 0, count: Int(BAG_STATUS_BYTES))
      bag_watch_encode(&bag, &bytes)
      model?.receivedBag(Data(bytes))
    }

    func writeBagWatch(_ command: BagWatchCommand) {
      let bytes = Array(command.data)
      guard inRange, bag_watch_command(&bag, bytes, bytes.count, now) else {
        model?.bagWriteAcknowledged(CocoaError(.validationMissingMandatoryProperty))
        return
      }
      scheduleBagDeadline()
      model?.bagWriteAcknowledged(nil)
    }

    private func scheduleBagDeadline() {
      bagTimer?.invalidate()
      guard inRange, bag.phase == BAG_SETTLING else { return }
      let delay = max(0.001, (Double(bag.quiet_until_ms) - Double(now)) / 1000)
      bagTimer = Timer.scheduledTimer(withTimeInterval: delay, repeats: false) { [weak self] _ in
        guard let self, self.inRange else { return }
        if bag_watch_settle(&self.bag, self.now) { self.readBagWatch() }
        self.scheduleBagDeadline()
      }
    }

    func liftBag() {
      let session = bag.session
      motion(x: -900)
      DispatchQueue.main.asyncAfter(deadline: .now() + .milliseconds(300)) { [weak self] in
        guard let self, self.inRange, self.bag.session == session else { return }
        self.motion(x: 900)
      }
    }
    private func armDeadline() {
      timer?.invalidate()
      let start = now
      var deadline = care_deadline(&pet, start, &rules)
      let moodDeadline = mood.last_decay_ms + UInt64(PET_MOOD_DECAY_MS)
      if mood.mood > 0 && (deadline == 0 || moodDeadline < deadline) { deadline = moodDeadline }
      guard inRange, deadline > start else { return }
      timer = Timer.scheduledTimer(
        withTimeInterval: Double(deadline - start) / 1000, repeats: false
      ) { [weak self] _ in
        self?.notify()
        self?.armDeadline()
      }
    }
    func findKeys() {
      if inRange { model?.findAcknowledged(nil) }
    }
  }
#endif
