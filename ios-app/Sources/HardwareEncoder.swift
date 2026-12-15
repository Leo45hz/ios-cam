import CoreMedia
import CoreVideo
import Foundation
import VideoToolbox

final class HardwareEncoder {
    private var session: VTCompressionSession?
    private var width: Int32 = 0
    private var height: Int32 = 0
    private var fps: Int32 = 30
    private var bitrate: Int = 12_000_000
    private var forceNextKeyframe = true
    private let queue = DispatchQueue(label: "com.ioscam.encoder", qos: .userInteractive)

    var onEncodedFrame: ((Data, Bool, UInt64) -> Void)?

    func configure(width: Int32, height: Int32, fps: Int32, bitrate: Int) {
        queue.async { [weak self] in
            guard let self else { return }
            if self.session != nil,
               self.width == width,
               self.height == height,
               self.fps == fps,
               self.bitrate == bitrate {
                return
            }
            self.width = width
            self.height = height
            self.fps = fps
            self.bitrate = bitrate
            self.teardownSession()
            self.createSession()
        }
    }

    func setBitrate(_ newBitrate: Int) {
        queue.async { [weak self] in
            guard let self else { return }
            self.bitrate = max(2_000_000, min(40_000_000, newBitrate))
            if let s = self.session {
                VTSessionSetProperty(s, key: kVTCompressionPropertyKey_AverageBitRate, value: NSNumber(value: self.bitrate))
                let byteLimit = Double(self.bitrate) / 8.0 * 1.4
                let limits: CFArray = [NSNumber(value: byteLimit), NSNumber(value: 1.0)] as CFArray
                VTSessionSetProperty(s, key: kVTCompressionPropertyKey_DataRateLimits, value: limits)
            }
        }
    }

    func requestKeyframe() {
        queue.async { [weak self] in
            self?.forceNextKeyframe = true
        }
    }

    func encode(sampleBuffer: CMSampleBuffer) {
        guard let pixelBuffer = CMSampleBufferGetImageBuffer(sampleBuffer) else { return }
        let pts = CMSampleBufferGetPresentationTimeStamp(sampleBuffer)
        let pbWidth = Int32(CVPixelBufferGetWidth(pixelBuffer))
        let pbHeight = Int32(CVPixelBufferGetHeight(pixelBuffer))

        queue.async { [weak self] in
            guard let self else { return }
            if self.session == nil || self.width != pbWidth || self.height != pbHeight {
                self.width = pbWidth
                self.height = pbHeight
                self.teardownSession()
                self.createSession()
            }
            guard let session = self.session else { return }

            var frameProps: CFDictionary?
            if self.forceNextKeyframe {
                frameProps = [kVTEncodeFrameOptionKey_ForceKeyFrame: true] as CFDictionary
                self.forceNextKeyframe = false
            }

            let status = VTCompressionSessionEncodeFrame(
                session,
                imageBuffer: pixelBuffer,
                presentationTimeStamp: pts,
                duration: CMTime(value: 1, timescale: max(1, self.fps)),
                frameProperties: frameProps,
                sourceFrameRefcon: nil,
                infoFlagsOut: nil
            )
            if status != noErr {
                self.teardownSession()
                self.createSession()
            }
        }
    }

    func invalidate() {
        queue.async { [weak self] in
            self?.teardownSession()
        }
    }

    private func createSession() {
        guard width > 0, height > 0 else { return }

        var newSession: VTCompressionSession?
        let refcon = Unmanaged.passUnretained(self).toOpaque()
        let status = VTCompressionSessionCreate(
            allocator: kCFAllocatorDefault,
            width: width,
            height: height,
            codecType: kCMVideoCodecType_H264,
            encoderSpecification: nil,
            imageBufferAttributes: nil,
            compressedDataAllocator: nil,
            outputCallback: Self.compressionOutputCallback,
            refcon: refcon,
            compressionSessionOut: &newSession
        )

        guard status == noErr, let s = newSession else { return }

        VTSessionSetProperty(s, key: kVTCompressionPropertyKey_RealTime, value: kCFBooleanTrue)
        VTSessionSetProperty(s, key: kVTCompressionPropertyKey_AllowFrameReordering, value: kCFBooleanFalse)
        VTSessionSetProperty(s, key: kVTCompressionPropertyKey_ProfileLevel, value: kVTProfileLevel_H264_High_AutoLevel)
        VTSessionSetProperty(s, key: kVTCompressionPropertyKey_ExpectedFrameRate, value: NSNumber(value: fps))
        VTSessionSetProperty(s, key: kVTCompressionPropertyKey_AverageBitRate, value: NSNumber(value: bitrate))

        let byteLimit = Double(bitrate) / 8.0 * 1.4
        let limits: CFArray = [NSNumber(value: byteLimit), NSNumber(value: 1.0)] as CFArray
        VTSessionSetProperty(s, key: kVTCompressionPropertyKey_DataRateLimits, value: limits)

        VTSessionSetProperty(s, key: kVTCompressionPropertyKey_MaxKeyFrameInterval, value: NSNumber(value: fps))
        VTSessionSetProperty(s, key: kVTCompressionPropertyKey_MaxKeyFrameIntervalDuration, value: NSNumber(value: 1.0))
        VTCompressionSessionPrepareToEncodeFrames(s)

        self.session = s
        self.forceNextKeyframe = true
    }

    private func teardownSession() {
        if let s = session {
            VTCompressionSessionCompleteFrames(s, untilPresentationTimeStamp: .invalid)
            VTCompressionSessionInvalidate(s)
            session = nil
        }
    }

    private static let compressionOutputCallback: VTCompressionOutputCallback = {
        outputCallbackRefCon, _, status, _, sampleBuffer in
        guard status == noErr,
              let refcon = outputCallbackRefCon,
              let sampleBuffer,
              CMSampleBufferDataIsReady(sampleBuffer) else {
            return
        }

        let encoder = Unmanaged<HardwareEncoder>.fromOpaque(refcon).takeUnretainedValue()
        encoder.handleEncodedSampleBuffer(sampleBuffer)
    }

    private func handleEncodedSampleBuffer(_ sampleBuffer: CMSampleBuffer) {
        let attachments = CMSampleBufferGetSampleAttachmentsArray(sampleBuffer, createIfNecessary: false) as? [[CFString: Any]]
        let notSync = attachments?.first?[kCMSampleAttachmentKey_NotSync] as? Bool ?? false
        let isKeyframe = !notSync

        var annexB = Data()
        let startCode = Data([0x00, 0x00, 0x00, 0x01])

        if isKeyframe, let formatDesc = CMSampleBufferGetFormatDescription(sampleBuffer) {
            var paramCount = 0
            CMVideoFormatDescriptionGetH264ParameterSetAtIndex(
                formatDesc,
                parameterSetIndex: 0,
                parameterSetPointerOut: nil,
                parameterSetSizeOut: nil,
                parameterSetCountOut: &paramCount,
                nalUnitHeaderLengthOut: nil
            )
            for idx in 0..<paramCount {
                var ptr: UnsafePointer<UInt8>?
                var size = 0
                let res = CMVideoFormatDescriptionGetH264ParameterSetAtIndex(
                    formatDesc,
                    parameterSetIndex: idx,
                    parameterSetPointerOut: &ptr,
                    parameterSetSizeOut: &size,
                    parameterSetCountOut: nil,
                    nalUnitHeaderLengthOut: nil
                )
                if res == noErr, let ptr, size > 0 {
                    annexB.append(startCode)
                    annexB.append(ptr, count: size)
                }
            }
        }

        guard let blockBuffer = CMSampleBufferGetDataBuffer(sampleBuffer) else { return }
        var totalLen = 0
        var dataPtr: UnsafeMutablePointer<Int8>?
        guard CMBlockBufferGetDataPointer(
            blockBuffer,
            atOffset: 0,
            lengthAtOffsetOut: nil,
            totalLengthOut: &totalLen,
            dataPointerOut: &dataPtr
        ) == noErr, let basePtr = dataPtr else {
            return
        }

        var offset = 0
        while offset + 4 <= totalLen {
            var naluLenBE: UInt32 = 0
            memcpy(&naluLenBE, basePtr.advanced(by: offset), 4)
            let naluLen = Int(UInt32(bigEndian: naluLenBE))
            offset += 4
            guard naluLen > 0, offset + naluLen <= totalLen else { break }

            annexB.append(startCode)
            let rawPtr = UnsafeRawPointer(basePtr.advanced(by: offset)).assumingMemoryBound(to: UInt8.self)
            annexB.append(rawPtr, count: naluLen)
            offset += naluLen
        }

        let pts = CMSampleBufferGetPresentationTimeStamp(sampleBuffer)
        let tsUs = pts.isValid ? UInt64(max(0.0, CMTimeGetSeconds(pts) * 1_000_000.0)) : 0
        onEncodedFrame?(annexB, isKeyframe, tsUs)
    }
}
