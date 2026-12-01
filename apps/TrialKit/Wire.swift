import Foundation

public enum PacketError: String, Error {
  case length, version, value, offset
}

public struct LinkParameters: Codable, Equatable {
  public let configuredTxDBm: Int8
  public let requestedUnits: UInt16
  public let activeUs: UInt32
  public let latency: UInt16
  public let timeoutUnits: UInt16
  public let updateCount: UInt32
  public let observedLFClock: String?

  public var requestedUs: UInt32 { UInt32(requestedUnits) * 1250 }
  public var timeoutMs: UInt32 { UInt32(timeoutUnits) * 10 }
}

public enum PocketPetWire {
  public static let findRequest: [UInt8] = [1]

  private static func check(_ bytes: [UInt8], length: Int) throws {
    guard bytes.count == length else { throw PacketError.length }
    guard bytes[0] == 1 else { throw PacketError.version }
  }

  public static func mood(_ bytes: [UInt8]) throws -> UInt8 {
    try check(bytes, length: 2)
    guard bytes[1] <= 100 else { throw PacketError.value }
    return bytes[1]
  }

  public static func checkFind(_ bytes: [UInt8], offset: Int = 0) throws {
    guard offset == 0 else { throw PacketError.offset }
    guard bytes.count == 1 else { throw PacketError.length }
    guard bytes == findRequest else { throw PacketError.value }
  }

  public static func parameters(_ bytes: [UInt8]) throws -> LinkParameters {
    guard let version = bytes.first else { throw PacketError.length }
    let clock: String?
    switch version {
    case 1:
      guard bytes.count == 16 else { throw PacketError.length }
      clock = nil
    case 2:
      guard bytes.count == 17 else { throw PacketError.length }
      let sources = ["not running", "crystal", "RC", "synthesized", "unknown"]
      let index = Int(bytes[16])
      guard sources.indices.contains(index) else { throw PacketError.value }
      clock = sources[index]
    default:
      throw PacketError.version
    }
    func u16(_ i: Int) -> UInt16 {
      UInt16(bytes[i]) | UInt16(bytes[i + 1]) << 8
    }
    func u32(_ i: Int) -> UInt32 {
      UInt32(u16(i)) | UInt32(u16(i + 2)) << 16
    }
    return LinkParameters(
      configuredTxDBm: Int8(bitPattern: bytes[1]),
      requestedUnits: u16(2), activeUs: u32(4), latency: u16(8),
      timeoutUnits: u16(10), updateCount: u32(12), observedLFClock: clock)
  }
}
