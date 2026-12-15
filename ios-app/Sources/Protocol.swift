import Foundation

enum CamProtocol {
    static let tcpPort: UInt16 = 54321
    static let udpDiscoveryPort: UInt16 = 54322

    // Frame types
    static let frameVideoH264: UInt8 = 0x01
    static let frameVideoHEVC: UInt8 = 0x05   // H.265/HEVC
    static let frameStatusJSON: UInt8 = 0x02
    static let frameControlJSON: UInt8 = 0x03
    static let framePing: UInt8 = 0x04

    static let flagKeyframe: UInt8 = 0x01
    static let headerSize = 14
    static let maxPayloadSize = 16 * 1024 * 1024

    static func encodePacket(
        type: UInt8,
        flags: UInt8 = 0,
        timestampUs: UInt64 = 0,
        payload: Data
    ) -> Data {
        var packet = Data(capacity: headerSize + payload.count)
        packet.append(type)
        packet.append(flags)

        var tsBE = timestampUs.bigEndian
        withUnsafeBytes(of: &tsBE) { packet.append(contentsOf: $0) }

        var lenBE = UInt32(payload.count).bigEndian
        withUnsafeBytes(of: &lenBE) { packet.append(contentsOf: $0) }

        packet.append(payload)
        return packet
    }

    static func encodeJSON(type: UInt8, object: [String: Any]) -> Data? {
        guard let jsonData = try? JSONSerialization.data(withJSONObject: object, options: []) else {
            return nil
        }
        return encodePacket(type: type, payload: jsonData)
    }
}

struct IncomingPacket {
    let type: UInt8
    let flags: UInt8
    let timestampUs: UInt64
    let payload: Data
}

final class PacketAccumulator {
    private var buffer = Data()

    func append(_ data: Data) -> [IncomingPacket] {
        buffer.append(data)
        var packets: [IncomingPacket] = []

        while buffer.count >= CamProtocol.headerSize {
            let type = buffer[buffer.startIndex]
            let flags = buffer[buffer.startIndex + 1]

            var tsBE: UInt64 = 0
            _ = withUnsafeMutableBytes(of: &tsBE) { dst in
                buffer.copyBytes(to: dst, from: (buffer.startIndex + 2)..<(buffer.startIndex + 10))
            }
            let timestampUs = UInt64(bigEndian: tsBE)

            var lenBE: UInt32 = 0
            _ = withUnsafeMutableBytes(of: &lenBE) { dst in
                buffer.copyBytes(to: dst, from: (buffer.startIndex + 10)..<(buffer.startIndex + 14))
            }
            let length = Int(UInt32(bigEndian: lenBE))

            if length > CamProtocol.maxPayloadSize {
                buffer.removeAll()
                break
            }

            let totalSize = CamProtocol.headerSize + length
            if buffer.count < totalSize {
                break
            }

            let payloadStart = buffer.startIndex + CamProtocol.headerSize
            let payloadEnd = payloadStart + length
            let payload = buffer.subdata(in: payloadStart..<payloadEnd)
            buffer.removeSubrange(buffer.startIndex..<payloadEnd)

            packets.append(
                IncomingPacket(
                    type: type,
                    flags: flags,
                    timestampUs: timestampUs,
                    payload: payload
                )
            )
        }

        return packets
    }

    func reset() {
        buffer.removeAll()
    }
}