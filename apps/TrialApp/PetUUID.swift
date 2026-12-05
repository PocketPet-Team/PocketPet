import CoreBluetooth
import Foundation

enum PetUUID {
  private static func uuid(_ n: Int) -> CBUUID {
    CBUUID(string: String(format: "D0F8%04X-B8BF-4FA6-A92B-FAD4AB69A07D", n))
  }
  static let service = uuid(1), state = uuid(2), find = uuid(3)
  static let rq2 = uuid(4), rq2Clock = uuid(5)
  static let careService = uuid(6), care = uuid(7), feed = uuid(8), profile = uuid(9)
  static let snapshot = uuid(10), bagWatch = uuid(11)
  static let hapticStatus = uuid(12), sensorSleep = uuid(13), panelStatus = uuid(14)
}
