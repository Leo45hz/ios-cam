import Darwin
import Foundation
import Network
import UIKit

final class TransportServer: ObservableObject {
    @Published private(set) var isClientConnected = false
    @Published private(set) var statusMessage = "Esperando PC"
    @Published private(set) var localIPAddress = "Sin Wi-Fi"

    private var listener: NWListener?
    private var activeConnection: NWConnection?
    private let stateLock = NSLock()
    private var connectionReady = false
    private var inFlightVideoFrames = 0
    private let maxInFlightVideoFrames = 2

    private let networkQueue = DispatchQueue(label: "com.ioscam.transport", qos: .userInteractive)
    private let accumulator = PacketAccumulator()
    private var beaconTimer: DispatchSourceTimer?
    private var udpSocket: Int32 = -1

    var onControlCommand: (([String: Any]) -> Void)?
    var onClientConnected: (() -> Void)?

    /// Fast non-blocking backpressure check before encoding a camera frame.
    var canAcceptVideoFrame: Bool {
        stateLock.lock()
        let ok = connectionReady && inFlightVideoFrames < maxInFlightVideoFrames
        stateLock.unlock()
        return ok
    }

    func start() {
        updateLocalIP()
        startTCPListener()
        startUDPBroadcast()
    }

    func stop() {
        beaconTimer?.cancel()
        beaconTimer = nil
        if udpSocket >= 0 {
            close(udpSocket)
            udpSocket = -1
        }
        stateLock.lock()
        connectionReady = false
        inFlightVideoFrames = 0
        stateLock.unlock()
        activeConnection?.cancel()
        activeConnection = nil
        listener?.cancel()
        listener = nil
    }

    func sendVideoFrame(data: Data, isKeyframe: Bool, timestampUs: UInt64, isHEVC: Bool) {
        let flags: UInt8 = isKeyframe ? CamProtocol.flagKeyframe : 0
        let frameType = isHEVC ? CamProtocol.frameVideoHEVC : CamProtocol.frameVideoH264
        let packet = CamProtocol.encodePacket(
            type: frameType,
            flags: flags,
            timestampUs: timestampUs,
            payload: data
        )

        stateLock.lock()
        let ready = connectionReady
        if ready {
            inFlightVideoFrames += 1
        }
        stateLock.unlock()

        guard ready else { return }

        networkQueue.async { [weak self] in
            guard let self, let conn = self.activeConnection else {
                self?.decrementInFlight()
                return
            }
            conn.send(content: packet, completion: .contentProcessed { [weak self] _ in
                self?.decrementInFlight()
            })
        }
    }

    func sendStatus(_ status: [String: Any]) {
        guard let packet = CamProtocol.encodeJSON(type: CamProtocol.frameStatusJSON, object: status) else {
            return
        }
        networkQueue.async { [weak self] in
            guard let self, let conn = self.activeConnection else { return }
            self.stateLock.lock()
            let ready = self.connectionReady
            self.stateLock.unlock()
            guard ready else { return }
            conn.send(content: packet, completion: .contentProcessed { _ in })
        }
    }

    private func sendPong(timestampUs: UInt64, over conn: NWConnection) {
        let packet = CamProtocol.encodePacket(
            type: CamProtocol.framePing,
            flags: 0,
            timestampUs: timestampUs,
            payload: Data()
        )
        conn.send(content: packet, completion: .contentProcessed { _ in })
    }

    private func decrementInFlight() {
        stateLock.lock()
        inFlightVideoFrames = max(0, inFlightVideoFrames - 1)
        stateLock.unlock()
    }

    private func startTCPListener() {
        do {
            let params = NWParameters.tcp
            params.allowLocalEndpointReuse = true
            let tcpOptions = params.defaultProtocolStack.transportProtocol as? NWProtocolTCP.Options
            tcpOptions?.noDelay = true

            let port = NWEndpoint.Port(rawValue: CamProtocol.tcpPort)!
            let l = try NWListener(using: params, on: port)

            l.stateUpdateHandler = { [weak self] state in
                if case .failed(let err) = state {
                    DispatchQueue.main.async {
                        self?.statusMessage = "Error TCP: \(err.localizedDescription)"
                    }
                }
            }

            l.newConnectionHandler = { [weak self] newConn in
                self?.acceptConnection(newConn)
            }

            l.start(queue: networkQueue)
            self.listener = l
        } catch {
            DispatchQueue.main.async {
                self.statusMessage = "Error TCP: \(error.localizedDescription)"
            }
        }
    }

    private func acceptConnection(_ conn: NWConnection) {
        activeConnection?.cancel()
        accumulator.reset()
        activeConnection = conn

        stateLock.lock()
        connectionReady = false
        inFlightVideoFrames = 0
        stateLock.unlock()

        conn.stateUpdateHandler = { [weak self] state in
            guard let self else { return }
            switch state {
            case .ready:
                self.stateLock.lock()
                self.connectionReady = true
                self.inFlightVideoFrames = 0
                self.stateLock.unlock()

                DispatchQueue.main.async {
                    self.isClientConnected = true
                    self.statusMessage = "En vivo • PC"
                    self.onClientConnected?()
                }
                self.receiveLoop(conn)
            case .failed, .cancelled:
                if self.activeConnection === conn {
                    self.stateLock.lock()
                    self.connectionReady = false
                    self.inFlightVideoFrames = 0
                    self.stateLock.unlock()

                    DispatchQueue.main.async {
                        self.isClientConnected = false
                        self.statusMessage = "Esperando PC"
                    }
                }
            default:
                break
            }
        }
        conn.start(queue: networkQueue)
    }

    private func receiveLoop(_ conn: NWConnection) {
        conn.receive(minimumIncompleteLength: 1, maximumLength: 65536) { [weak self] data, _, isComplete, error in
            guard let self else { return }
            if let data, !data.isEmpty {
                let packets = self.accumulator.append(data)
                for pkt in packets {
                    if pkt.type == CamProtocol.frameControlJSON {
                        if let obj = try? JSONSerialization.jsonObject(with: pkt.payload) as? [String: Any] {
                            DispatchQueue.main.async {
                                self.onControlCommand?(obj)
                            }
                        }
                    } else if pkt.type == CamProtocol.framePing {
                        self.sendPong(timestampUs: pkt.timestampUs, over: conn)
                    }
                }
            }

            if isComplete || error != nil {
                conn.cancel()
                return
            }
            self.receiveLoop(conn)
        }
    }

    private func startUDPBroadcast() {
        let fd = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP)
        guard fd >= 0 else { return }
        var yes: Int32 = 1
        setsockopt(fd, SOL_SOCKET, SO_BROADCAST, &yes, socklen_t(MemoryLayout<Int32>.size))
        udpSocket = fd

        let timer = DispatchSource.makeTimerSource(queue: networkQueue)
        timer.schedule(deadline: .now(), repeating: .seconds(2))
        timer.setEventHandler { [weak self] in
            self?.sendBeacon()
        }
        timer.resume()
        beaconTimer = timer
    }

    private func sendBeacon() {
        guard udpSocket >= 0 else { return }
        updateLocalIP()
        let payload: [String: Any] = [
            "app": "ios-cam",
            "name": UIDevice.current.name,
            "model": UIDevice.current.model,
            "port": Int(CamProtocol.tcpPort)
        ]
        guard let data = try? JSONSerialization.data(withJSONObject: payload, options: []) else { return }

        var addr = sockaddr_in()
        addr.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = CamProtocol.udpDiscoveryPort.bigEndian
        addr.sin_addr.s_addr = INADDR_BROADCAST

        data.withUnsafeBytes { rawBuf in
            guard let base = rawBuf.baseAddress else { return }
            withUnsafePointer(to: &addr) { addrPtr in
                addrPtr.withMemoryRebound(to: sockaddr.self, capacity: 1) { saPtr in
                    _ = sendto(udpSocket, base, data.count, 0, saPtr, socklen_t(MemoryLayout<sockaddr_in>.size))
                }
            }
        }
    }

    private func updateLocalIP() {
        var address = "Sin Wi-Fi"
        var ifaddr: UnsafeMutablePointer<ifaddrs>?
        if getifaddrs(&ifaddr) == 0 {
            var ptr = ifaddr
            while ptr != nil {
                defer { ptr = ptr?.pointee.ifa_next }
                guard let interface = ptr?.pointee,
                      let addr = interface.ifa_addr else { continue }
                if addr.pointee.sa_family == UInt8(AF_INET) {
                    let name = String(cString: interface.ifa_name)
                    if name == "en0" {
                        var hostname = [CChar](repeating: 0, count: Int(NI_MAXHOST))
                        getnameinfo(addr, socklen_t(addr.pointee.sa_len), &hostname, socklen_t(hostname.count), nil, 0, NI_NUMERICHOST)
                        address = String(cString: hostname)
                        break
                    }
                }
            }
            freeifaddrs(ifaddr)
        }
        DispatchQueue.main.async {
            if self.localIPAddress != address {
                self.localIPAddress = address
            }
        }
    }
}
