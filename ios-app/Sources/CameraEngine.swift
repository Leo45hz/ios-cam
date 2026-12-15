import AVFoundation
import Foundation
import UIKit

struct LensOption: Identifiable, Hashable {
    let id: String
    let label: String
    let shortLabel: String
    let deviceType: AVCaptureDevice.DeviceType
    let position: AVCaptureDevice.Position
}

final class CameraEngine: NSObject, ObservableObject, AVCaptureVideoDataOutputSampleBufferDelegate {
    let session = AVCaptureSession()

    @Published private(set) var availableLenses: [LensOption] = []
    @Published private(set) var activeLensId: String = "back_wide"
    @Published private(set) var currentResolution: (width: Int32, height: Int32) = (1920, 1080)
    @Published private(set) var resolutionPreset: String = "1080p"
    @Published private(set) var currentFPS: Int32 = 30
    @Published private(set) var requestedFPS: Int32 = 30
    @Published private(set) var bitrateMbps: Int = 12
    @Published private(set) var zoomFactor: CGFloat = 1.0
    @Published private(set) var isAutoFocus: Bool = true
    @Published private(set) var manualFocusPos: Float = 0.5
    @Published private(set) var exposureEV: Float = 0.0
    @Published private(set) var stabilizationEnabled: Bool = false
    @Published private(set) var isTorchOn: Bool = false

    private let sessionQueue = DispatchQueue(label: "com.ioscam.camera.session")
    private let videoOutputQueue = DispatchQueue(label: "com.ioscam.camera.output", qos: .userInteractive)
    private let videoOutput = AVCaptureVideoDataOutput()

    private var currentInput: AVCaptureDeviceInput?
    private var currentDevice: AVCaptureDevice?
    private var targetWidth: Int32 = 1920
    private var targetHeight: Int32 = 1080
    private var targetFPS: Int32 = 30
    private var customBitrateMbps: Int?

    let encoder = HardwareEncoder()
    var shouldAcceptFrame: (() -> Bool)?
    var onStatusChanged: (() -> Void)?

    override init() {
        super.init()
        discoverLenses()
    }

    func start() {
        AVCaptureDevice.requestAccess(for: .video) { [weak self] granted in
            guard let self, granted else { return }
            self.sessionQueue.async {
                self.configureSession(lensId: self.activeLensId)
                if !self.session.isRunning {
                    self.session.startRunning()
                }
                DispatchQueue.main.async {
                    UIApplication.shared.isIdleTimerDisabled = true
                }
            }
        }
    }

    func stop() {
        sessionQueue.async { [weak self] in
            guard let self else { return }
            if self.session.isRunning {
                self.session.stopRunning()
            }
            self.encoder.invalidate()
            DispatchQueue.main.async {
                UIApplication.shared.isIdleTimerDisabled = false
            }
        }
    }

    func selectLens(_ lensId: String) {
        sessionQueue.async { [weak self] in
            self?.configureSession(lensId: lensId)
        }
    }

    func setResolutionPreset(_ preset: String) {
        switch preset {
        case "4K":
            setResolution(width: 3840, height: 2160)
        case "720p":
            setResolution(width: 1280, height: 720)
        default:
            setResolution(width: 1920, height: 1080)
        }
    }

    func setResolution(width: Int32, height: Int32) {
        let label = width >= 3840 ? "4K" : (width >= 1920 ? "1080p" : "720p")
        DispatchQueue.main.async {
            self.resolutionPreset = label
        }
        sessionQueue.async { [weak self] in
            guard let self else { return }
            self.targetWidth = width
            self.targetHeight = height
            self.applyFormatAndFPS()
        }
    }

    func setFPS(_ fps: Int32) {
        let clamped = max(15, min(60, fps))
        DispatchQueue.main.async {
            self.requestedFPS = clamped
        }
        sessionQueue.async { [weak self] in
            guard let self else { return }
            self.targetFPS = clamped
            self.applyFormatAndFPS()
        }
    }

    func setBitrateMbps(_ mbps: Int) {
        let clamped = max(3, min(40, mbps))
        customBitrateMbps = clamped
        DispatchQueue.main.async {
            self.bitrateMbps = clamped
        }
        encoder.setBitrate(clamped * 1_000_000)
        DispatchQueue.main.async {
            self.onStatusChanged?()
        }
    }

    func setStabilization(_ enabled: Bool) {
        DispatchQueue.main.async {
            self.stabilizationEnabled = enabled
        }
        sessionQueue.async { [weak self] in
            guard let self, let conn = self.videoOutput.connection(with: .video) else { return }
            if conn.isVideoStabilizationSupported {
                conn.preferredVideoStabilizationMode = enabled ? .standard : .off
            }
        }
    }

    func setZoom(_ factor: CGFloat) {
        sessionQueue.async { [weak self] in
            guard let self, let device = self.currentDevice else { return }
            let clamped = max(device.minAvailableVideoZoomFactor, min(factor, min(device.maxAvailableVideoZoomFactor, 10.0)))
            do {
                try device.lockForConfiguration()
                device.videoZoomFactor = clamped
                device.unlockForConfiguration()
                DispatchQueue.main.async {
                    self.zoomFactor = clamped
                }
            } catch {}
        }
    }

    func setFocus(mode: String, value: Float) {
        sessionQueue.async { [weak self] in
            guard let self, let device = self.currentDevice else { return }
            do {
                try device.lockForConfiguration()
                if mode == "auto", device.isFocusModeSupported(.continuousAutoFocus) {
                    device.focusMode = .continuousAutoFocus
                    DispatchQueue.main.async { self.isAutoFocus = true }
                } else if device.isFocusModeSupported(.locked), device.isLockingFocusWithCustomLensPositionSupported {
                    let pos = max(0.0, min(1.0, value))
                    device.setFocusModeLocked(lensPosition: pos)
                    DispatchQueue.main.async {
                        self.isAutoFocus = false
                        self.manualFocusPos = pos
                    }
                }
                device.unlockForConfiguration()
            } catch {}
        }
    }

    func setExposure(mode: String, ev: Float) {
        sessionQueue.async { [weak self] in
            guard let self, let device = self.currentDevice else { return }
            do {
                try device.lockForConfiguration()
                if device.isExposureModeSupported(.continuousAutoExposure) {
                    device.exposureMode = .continuousAutoExposure
                }
                let targetEV: Float
                if mode == "auto" {
                    targetEV = 0.0
                } else {
                    targetEV = max(device.minExposureTargetBias, min(device.maxExposureTargetBias, ev))
                }
                device.setExposureTargetBias(targetEV)
                device.unlockForConfiguration()
                DispatchQueue.main.async {
                    self.exposureEV = targetEV
                }
            } catch {}
        }
    }

    func setTorch(_ enabled: Bool) {
        sessionQueue.async { [weak self] in
            guard let self, let device = self.currentDevice, device.hasTorch else { return }
            do {
                try device.lockForConfiguration()
                if enabled {
                    try device.setTorchModeOn(level: 0.8)
                } else {
                    device.torchMode = .off
                }
                device.unlockForConfiguration()
                DispatchQueue.main.async {
                    self.isTorchOn = enabled
                }
            } catch {}
        }
    }

    func statusDictionary() -> [String: Any] {
        UIDevice.current.isBatteryMonitoringEnabled = true
        let lensPayload: [[String: String]] = availableLenses.map {
            ["id": $0.id, "label": $0.label]
        }
        return [
            "device": UIDevice.current.name,
            "model": UIDevice.current.model,
            "battery": Double(UIDevice.current.batteryLevel),
            "active_lens": activeLensId,
            "lenses": lensPayload,
            "width": Int(currentResolution.width),
            "height": Int(currentResolution.height),
            "fps": Int(currentFPS),
            "bitrate_mbps": bitrateMbps
        ]
    }

    private func discoverLenses() {
        var list: [LensOption] = []

        let backDiscovery = AVCaptureDevice.DiscoverySession(
            deviceTypes: [.builtInUltraWideCamera, .builtInWideAngleCamera, .builtInTelephotoCamera],
            mediaType: .video,
            position: .back
        )
        for dev in backDiscovery.devices {
            switch dev.deviceType {
            case .builtInUltraWideCamera:
                list.append(LensOption(id: "back_ultrawide", label: "0.5x Ultra Gran Angular", shortLabel: "0.5x", deviceType: .builtInUltraWideCamera, position: .back))
            case .builtInWideAngleCamera:
                list.append(LensOption(id: "back_wide", label: "1x Gran Angular (Principal)", shortLabel: "1x", deviceType: .builtInWideAngleCamera, position: .back))
            case .builtInTelephotoCamera:
                list.append(LensOption(id: "back_telephoto", label: "Telefoto", shortLabel: "Tele", deviceType: .builtInTelephotoCamera, position: .back))
            default:
                break
            }
        }

        let frontDiscovery = AVCaptureDevice.DiscoverySession(
            deviceTypes: [.builtInWideAngleCamera],
            mediaType: .video,
            position: .front
        )
        if !frontDiscovery.devices.isEmpty {
            list.append(LensOption(id: "front_wide", label: "Cámara Frontal", shortLabel: "Frontal", deviceType: .builtInWideAngleCamera, position: .front))
        }

        DispatchQueue.main.async {
            self.availableLenses = list
            if !list.contains(where: { $0.id == self.activeLensId }), let first = list.first {
                self.activeLensId = first.id
            }
        }
    }

    private func configureSession(lensId: String) {
        let chosen = availableLenses.first(where: { $0.id == lensId })
            ?? availableLenses.first(where: { $0.id == "back_wide" })
            ?? availableLenses.first

        guard let lens = chosen,
              let device = AVCaptureDevice.default(lens.deviceType, for: .video, position: lens.position) else {
            return
        }

        session.beginConfiguration()
        session.sessionPreset = .inputPriority

        if let existing = currentInput {
            session.removeInput(existing)
            currentInput = nil
        }

        do {
            let input = try AVCaptureDeviceInput(device: device)
            if session.canAddInput(input) {
                session.addInput(input)
                currentInput = input
                currentDevice = device
                DispatchQueue.main.async {
                    self.activeLensId = lens.id
                    self.isTorchOn = false
                    self.zoomFactor = 1.0
                }
            }
        } catch {
            session.commitConfiguration()
            return
        }

        if !session.outputs.contains(videoOutput) {
            videoOutput.alwaysDiscardsLateVideoFrames = true
            videoOutput.videoSettings = [
                kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_420YpCbCr8BiPlanarFullRange
            ]
            videoOutput.setSampleBufferDelegate(self, queue: videoOutputQueue)
            if session.canAddOutput(videoOutput) {
                session.addOutput(videoOutput)
            }
        }

        if let conn = videoOutput.connection(with: .video) {
            if #available(iOS 17.0, *) {
                if conn.isVideoRotationAngleSupported(0) {
                    conn.videoRotationAngle = 0
                }
            } else if conn.isVideoOrientationSupported {
                conn.videoOrientation = .landscapeRight
            }
            if conn.isVideoStabilizationSupported {
                conn.preferredVideoStabilizationMode = stabilizationEnabled ? .standard : .off
            }
        }

        session.commitConfiguration()
        applyFormatAndFPS()
    }

    private func applyFormatAndFPS() {
        guard let device = currentDevice else { return }

        let desiredPixels = Int64(targetWidth) * Int64(targetHeight)
        var bestFormat: AVCaptureDevice.Format?
        var bestScore = Int64.max

        for fmt in device.formats {
            let dims = CMVideoFormatDescriptionGetDimensions(fmt.formatDescription)
            let supportsFPS = fmt.videoSupportedFrameRateRanges.contains {
                $0.maxFrameRate >= Double(targetFPS)
            }
            guard supportsFPS else { continue }

            let pixels = Int64(dims.width) * Int64(dims.height)
            let diff = abs(pixels - desiredPixels)
            if diff < bestScore {
                bestScore = diff
                bestFormat = fmt
            }
        }

        if bestFormat == nil {
            bestFormat = device.formats.last { fmt in
                let dims = CMVideoFormatDescriptionGetDimensions(fmt.formatDescription)
                return dims.width <= targetWidth && dims.height <= targetHeight
            } ?? device.activeFormat
        }

        guard let selected = bestFormat else { return }
        let dims = CMVideoFormatDescriptionGetDimensions(selected.formatDescription)
        let maxSupportedFPS = selected.videoSupportedFrameRateRanges.map(\.maxFrameRate).max() ?? 30.0
        let actualFPS = Int32(min(Double(targetFPS), maxSupportedFPS))

        do {
            try device.lockForConfiguration()
            device.activeFormat = selected
            let frameDuration = CMTime(value: 1, timescale: actualFPS)
            device.activeVideoMinFrameDuration = frameDuration
            device.activeVideoMaxFrameDuration = frameDuration
            device.unlockForConfiguration()
        } catch {}

        let defaultMbps = dims.width >= 3840 ? 20 : (dims.width >= 1920 ? 12 : 6)
        let mbps = customBitrateMbps ?? defaultMbps
        encoder.configure(width: dims.width, height: dims.height, fps: actualFPS, bitrate: mbps * 1_000_000)

        let resLabel = dims.width >= 3840 ? "4K" : (dims.width >= 1920 ? "1080p" : "720p")
        DispatchQueue.main.async {
            self.currentResolution = (dims.width, dims.height)
            self.currentFPS = actualFPS
            self.resolutionPreset = resLabel
            self.bitrateMbps = mbps
            self.onStatusChanged?()
        }
    }

    func captureOutput(
        _ output: AVCaptureOutput,
        didOutput sampleBuffer: CMSampleBuffer,
        from connection: AVCaptureConnection
    ) {
        if let check = shouldAcceptFrame, !check() {
            return
        }
        encoder.encode(sampleBuffer: sampleBuffer)
    }
}
