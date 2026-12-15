import AVFoundation
import SwiftUI
import UIKit

struct CameraPreviewView: UIViewRepresentable {
    let session: AVCaptureSession
    var onTapPoint: ((CGPoint, CGPoint) -> Void)?
    var onPinchScale: ((CGFloat, Bool) -> Void)?

    func makeCoordinator() -> Coordinator {
        Coordinator(onTapPoint: onTapPoint, onPinchScale: onPinchScale)
    }

    func makeUIView(context: Context) -> PreviewUIView {
        let view = PreviewUIView()
        view.previewLayer.session = session
        view.previewLayer.videoGravity = .resizeAspectFill

        let tap = UITapGestureRecognizer(target: context.coordinator, action: #selector(Coordinator.handleTap(_:)))
        let pinch = UIPinchGestureRecognizer(target: context.coordinator, action: #selector(Coordinator.handlePinch(_:)))
        view.addGestureRecognizer(tap)
        view.addGestureRecognizer(pinch)
        return view
    }

    func updateUIView(_ uiView: PreviewUIView, context: Context) {
        if uiView.previewLayer.session !== session {
            uiView.previewLayer.session = session
        }
        context.coordinator.onTapPoint = onTapPoint
        context.coordinator.onPinchScale = onPinchScale
    }

    final class PreviewUIView: UIView {
        override class var layerClass: AnyClass { AVCaptureVideoPreviewLayer.self }
        var previewLayer: AVCaptureVideoPreviewLayer { layer as! AVCaptureVideoPreviewLayer }
    }

    final class Coordinator: NSObject {
        var onTapPoint: ((CGPoint, CGPoint) -> Void)?
        var onPinchScale: ((CGFloat, Bool) -> Void)?

        init(onTapPoint: ((CGPoint, CGPoint) -> Void)?, onPinchScale: ((CGFloat, Bool) -> Void)?) {
            self.onTapPoint = onTapPoint
            self.onPinchScale = onPinchScale
        }

        @objc func handleTap(_ gesture: UITapGestureRecognizer) {
            guard let view = gesture.view as? PreviewUIView else { return }
            let screenPt = gesture.location(in: view)
            let devicePt = view.previewLayer.captureDevicePointConverted(fromLayerPoint: screenPt)
            onTapPoint?(screenPt, devicePt)
        }

        @objc func handlePinch(_ gesture: UIPinchGestureRecognizer) {
            if gesture.state == .began {
                onPinchScale?(1.0, true)
            } else if gesture.state == .changed {
                onPinchScale?(gesture.scale, false)
            }
        }
    }
}

struct RuleOfThirdsGrid: View {
    var body: some View {
        GeometryReader { geo in
            Path { p in
                let w = geo.size.width
                let h = geo.size.height
                for i in 1...2 {
                    let x = w * CGFloat(i) / 3.0
                    p.move(to: CGPoint(x: x, y: 0))
                    p.addLine(to: CGPoint(x: x, y: h))
                    let y = h * CGFloat(i) / 3.0
                    p.move(to: CGPoint(x: 0, y: y))
                    p.addLine(to: CGPoint(x: w, y: y))
                }
            }
            .stroke(Color.white.opacity(0.22), lineWidth: 0.8)
        }
        .allowsHitTesting(false)
    }
}

struct ContentView: View {
    @StateObject private var camera = CameraEngine()
    @StateObject private var transport = TransportServer()

    @State private var oledDimmed = false
    @State private var showStudioSheet = false
    @State private var showGrid = false
    @State private var copiedIPToast = false
    @State private var focusReticlePoint: CGPoint? = nil
    @State private var pinchStartZoom: CGFloat = 1.0
    @State private var showZoomBadge = false
    @State private var pulseLive = false

    private let resolutions = ["720p", "1080p", "4K"]
    private let fpsOptions: [Int32] = [24, 30, 60]
    private let bitrateOptions = [8, 12, 20, 25]

    var body: some View {
        ZStack {
            Color.black.ignoresSafeArea()

            CameraPreviewView(
                session: camera.session,
                onTapPoint: { screenPt, devicePt in
                    triggerHaptic(.light)
                    camera.focusAt(devicePoint: devicePt)
                    withAnimation(.spring(response: 0.25, dampingFraction: 0.7)) {
                        focusReticlePoint = screenPt
                    }
                    DispatchQueue.main.asyncAfter(deadline: .now() + 1.2) {
                        withAnimation(.easeOut(duration: 0.25)) {
                            focusReticlePoint = nil
                        }
                    }
                },
                onPinchScale: { scale, began in
                    if began {
                        pinchStartZoom = camera.zoomFactor
                    } else {
                        let newZoom = max(1.0, min(5.0, pinchStartZoom * scale))
                        camera.setZoom(newZoom)
                        showZoomBadge = true
                        DispatchQueue.main.asyncAfter(deadline: .now() + 1.1) {
                            showZoomBadge = false
                        }
                    }
                }
            )
            .ignoresSafeArea()

            if showGrid && !oledDimmed {
                RuleOfThirdsGrid()
                    .ignoresSafeArea()
            }

            if let pt = focusReticlePoint, !oledDimmed {
                RoundedRectangle(cornerRadius: 8, style: .continuous)
                    .stroke(Color.amberFocus, lineWidth: 2)
                    .frame(width: 72, height: 72)
                    .position(pt)
                    .allowsHitTesting(false)
                    .transition(.scale(scale: 1.35).combined(with: .opacity))
            }

            if showZoomBadge && !oledDimmed {
                Text(String(format: "%.1fx", camera.zoomFactor))
                    .font(.system(size: 15, weight: .bold, design: .rounded).monospacedDigit())
                    .padding(.horizontal, 14)
                    .padding(.vertical, 7)
                    .background(.ultraThinMaterial, in: Capsule())
                    .foregroundColor(.white)
                    .allowsHitTesting(false)
            }

            if oledDimmed {
                oledOverlay
            } else {
                mainHUD
            }
        }
        .preferredColorScheme(.dark)
        .sheet(isPresented: $showStudioSheet) {
            studioSettingsSheet
        }
        .onAppear {
            wirePipeline()
            camera.start()
            transport.start()
            withAnimation(.easeInOut(duration: 1.1).repeatForever(autoreverses: true)) {
                pulseLive = true
            }
        }
        .onDisappear {
            camera.stop()
            transport.stop()
        }
    }

    private var oledOverlay: some View {
        Color.black.opacity(0.98)
            .ignoresSafeArea()
            .onTapGesture {
                triggerHaptic(.light)
                oledDimmed = false
            }
            .overlay(
                VStack(spacing: 10) {
                    Image(systemName: "moon.stars.fill")
                        .font(.system(size: 30))
                        .foregroundColor(.white.opacity(0.32))
                    Text("Ahorro OLED activo")
                        .font(.subheadline.weight(.semibold))
                        .foregroundColor(.white.opacity(0.48))
                    Text("\(camera.currentResolution.width)×\(camera.currentResolution.height)  •  \(camera.currentFPS) FPS  •  \(camera.codec.rawValue.uppercased())")
                        .font(.caption.monospacedDigit())
                        .foregroundColor(.white.opacity(0.28))
                    Text("Toca para mostrar la vista previa")
                        .font(.caption2)
                        .foregroundColor(.white.opacity(0.24))
                        .padding(.top, 4)
                }
            )
    }

    private var mainHUD: some View {
        VStack(spacing: 0) {
            topBar
            if let warn = camera.thermalWarning {
                HStack(spacing: 6) {
                    Image(systemName: "thermometer.high")
                    Text("\(warn) — considera bajar a 1080p o activar Ahorro OLED")
                }
                .font(.caption2.weight(.semibold))
                .padding(.horizontal, 12)
                .padding(.vertical, 6)
                .background(Color.orange.opacity(0.85), in: Capsule())
                .foregroundColor(.black)
                .padding(.top, 6)
            }
            Spacer()
            if copiedIPToast {
                Text("IP Wi-Fi copiada: \(transport.localIPAddress)")
                    .font(.caption.bold())
                    .padding(.horizontal, 14)
                    .padding(.vertical, 7)
                    .background(Color.emeraldStudio.opacity(0.92), in: Capsule())
                    .foregroundColor(.white)
                    .padding(.bottom, 10)
            }
            bottomDock
        }
    }

    private var topBar: some View {
        HStack(spacing: 8) {
            Button {
                triggerHaptic(.light)
                UIPasteboard.general.string = transport.localIPAddress
                withAnimation { copiedIPToast = true }
                DispatchQueue.main.asyncAfter(deadline: .now() + 1.8) {
                    withAnimation { copiedIPToast = false }
                }
            } label: {
                HStack(spacing: 9) {
                    Circle()
                        .fill(transport.isClientConnected ? Color.emeraldStudio : Color.orange)
                        .frame(width: 9, height: 9)
                        .scaleEffect(transport.isClientConnected && pulseLive ? 1.25 : 0.9)
                    VStack(alignment: .leading, spacing: 1) {
                        Text(transport.statusMessage)
                            .font(.caption.weight(.bold))
                            .foregroundColor(.white)
                        Text("\(transport.localIPAddress)  •  \(camera.currentResolution.width)×\(camera.currentResolution.height) @ \(camera.currentFPS)Hz  •  \(camera.codec.rawValue.uppercased())")
                            .font(.system(size: 10, weight: .medium).monospacedDigit())
                            .foregroundColor(.white.opacity(0.78))
                    }
                }
                .padding(.horizontal, 12)
                .padding(.vertical, 8)
                .background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
            }

            Spacer()

            hudCircleButton(
                icon: "grid",
                active: showGrid,
                activeColor: .blue
            ) {
                showGrid.toggle()
            }

            hudCircleButton(
                icon: camera.isTorchOn ? "flashlight.on.fill" : "flashlight.off.fill",
                active: camera.isTorchOn,
                activeColor: .yellow,
                activeForeground: .black
            ) {
                camera.setTorch(!camera.isTorchOn)
            }

            hudCircleButton(
                icon: "slider.horizontal.3",
                active: false
            ) {
                showStudioSheet = true
            }

            hudCircleButton(
                icon: "moon.fill",
                active: false
            ) {
                oledDimmed = true
            }
        }
        .padding(.horizontal, 14)
        .padding(.top, 10)
    }

    private func hudCircleButton(
        icon: String,
        active: Bool,
        activeColor: Color = .blue,
        activeForeground: Color = .white,
        action: @escaping () -> Void
    ) -> some View {
        Button {
            triggerHaptic(.light)
            action()
        } label: {
            Image(systemName: icon)
                .font(.system(size: 14, weight: .semibold))
                .frame(width: 36, height: 36)
                .background(
                    active ? AnyShapeStyle(activeColor.opacity(0.9)) : AnyShapeStyle(.ultraThinMaterial),
                    in: Circle()
                )
                .foregroundColor(active ? activeForeground : .white)
        }
    }

    private var bottomDock: some View {
        VStack(spacing: 10) {
            // Row 1: Resolution + FPS/Hz + Codec pill
            HStack(spacing: 6) {
                HStack(spacing: 3) {
                    ForEach(resolutions, id: \.self) { res in
                        Button {
                            triggerHaptic(.medium)
                            camera.setResolutionPreset(res)
                        } label: {
                            Text(res)
                                .font(.caption2.weight(.bold))
                                .padding(.horizontal, 9)
                                .padding(.vertical, 6)
                                .background(
                                    camera.resolutionPreset == res ? Color.blue : Color.clear,
                                    in: Capsule()
                                )
                                .foregroundColor(.white)
                        }
                    }
                }
                .padding(3)
                .background(Color.black.opacity(0.45), in: Capsule())

                Spacer(minLength: 4)

                HStack(spacing: 3) {
                    ForEach(fpsOptions, id: \.self) { fps in
                        Button {
                            triggerHaptic(.medium)
                            camera.setFPS(fps)
                        } label: {
                            Text("\(fps)")
                                .font(.caption2.weight(.bold).monospacedDigit())
                                .padding(.horizontal, 9)
                                .padding(.vertical, 6)
                                .background(
                                    camera.requestedFPS == fps ? Color.emeraldStudio : Color.clear,
                                    in: Capsule()
                                )
                                .foregroundColor(.white)
                        }
                    }
                }
                .padding(3)
                .background(Color.black.opacity(0.45), in: Capsule())

                Button {
                    triggerHaptic(.medium)
                    camera.setCodec(camera.codec == .h264 ? .hevc : .h264)
                } label: {
                    Text(camera.codec == .hevc ? "HEVC" : "H264")
                        .font(.caption2.weight(.heavy))
                        .padding(.horizontal, 9)
                        .padding(.vertical, 7)
                        .background(
                            camera.codec == .hevc ? Color.purple.opacity(0.85) : Color.white.opacity(0.14),
                            in: Capsule()
                        )
                        .foregroundColor(.white)
                }
            }

            // Row 2: Physical Lenses
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 8) {
                    ForEach(camera.availableLenses) { lens in
                        Button {
                            triggerHaptic(.medium)
                            camera.selectLens(lens.id)
                        } label: {
                            HStack(spacing: 5) {
                                Image(systemName: lens.position == .front ? "person.crop.circle" : "camera.aperture")
                                    .font(.caption2)
                                Text(lens.shortLabel)
                                    .font(.caption.weight(.bold))
                            }
                            .padding(.horizontal, 13)
                            .padding(.vertical, 8)
                            .background(
                                camera.activeLensId == lens.id
                                    ? Color.blue
                                    : Color.white.opacity(0.13),
                                in: Capsule()
                            )
                            .foregroundColor(.white)
                        }
                    }
                }
            }
        }
        .padding(12)
        .background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: 22, style: .continuous))
        .padding(.horizontal, 12)
        .padding(.bottom, 12)
    }

    private var studioSettingsSheet: some View {
        NavigationStack {
            Form {
                Section("Transmisión y Video") {
                    Picker("Codec", selection: Binding(
                        get: { camera.codec },
                        set: { camera.setCodec($0) }
                    )) {
                        Text("H.264 (Baja Latencia)").tag(StreamCodec.h264)
                        Text("HEVC H.265 (4K Wi-Fi)").tag(StreamCodec.hevc)
                    }
                    .pickerStyle(.segmented)

                    Picker("Bitrate", selection: Binding(
                        get: { camera.bitrateMbps },
                        set: { camera.setBitrateMbps($0) }
                    )) {
                        ForEach(bitrateOptions, id: \.self) { mbps in
                            Text("\(mbps)M").tag(mbps)
                        }
                    }
                    .pickerStyle(.segmented)

                    Toggle("Salida Vertical (Portrait)", isOn: Binding(
                        get: { camera.isPortraitOutput },
                        set: { camera.setPortraitOutput($0) }
                    ))

                    Toggle("Estabilización electrónica", isOn: Binding(
                        get: { camera.stabilizationEnabled },
                        set: { camera.setStabilization($0) }
                    ))
                }

                Section("Óptica, Enfoque y Color") {
                    VStack(alignment: .leading) {
                        Text("Zoom: \(String(format: "%.1fx", camera.zoomFactor))")
                        Slider(
                            value: Binding(
                                get: { Double(camera.zoomFactor) },
                                set: { camera.setZoom(CGFloat($0)) }
                            ),
                            in: 1.0...5.0,
                            step: 0.1
                        )
                    }

                    Toggle("Enfoque automático", isOn: Binding(
                        get: { camera.isAutoFocus },
                        set: { auto in
                            camera.setFocus(mode: auto ? "auto" : "manual", value: camera.manualFocusPos)
                        }
                    ))

                    if !camera.isAutoFocus {
                        VStack(alignment: .leading) {
                            Text("Enfoque manual: \(String(format: "%.2f", camera.manualFocusPos))")
                            Slider(
                                value: Binding(
                                    get: { Double(camera.manualFocusPos) },
                                    set: { camera.setFocus(mode: "manual", value: Float($0)) }
                                ),
                                in: 0.0...1.0
                            )
                        }
                    }

                    VStack(alignment: .leading) {
                        Text("Exposición EV: \(String(format: "%+.1f", camera.exposureEV))")
                        Slider(
                            value: Binding(
                                get: { Double(camera.exposureEV) },
                                set: { camera.setExposure(mode: "bias", ev: Float($0)) }
                            ),
                            in: -2.5...2.5,
                            step: 0.1
                        )
                    }

                    Toggle("Balance de blancos automático", isOn: Binding(
                        get: { camera.isAutoWB },
                        set: { auto in
                            camera.setWhiteBalance(mode: auto ? "auto" : "manual", kelvin: camera.wbKelvin)
                        }
                    ))

                    if !camera.isAutoWB {
                        VStack(alignment: .leading) {
                            Text("Temperatura: \(Int(camera.wbKelvin))K")
                            Slider(
                                value: Binding(
                                    get: { Double(camera.wbKelvin) },
                                    set: { camera.setWhiteBalance(mode: "manual", kelvin: Float($0)) }
                                ),
                                in: 2800...8000,
                                step: 100
                            )
                        }
                    }
                }
            }
            .navigationTitle("Estudio iOS Cam")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button("Listo") { showStudioSheet = false }
                }
            }
        }
        .presentationDetents([.medium, .large])
    }

    private func triggerHaptic(_ style: UIImpactFeedbackGenerator.FeedbackStyle) {
        let gen = UIImpactFeedbackGenerator(style: style)
        gen.impactOccurred()
    }

    private func wirePipeline() {
        camera.shouldAcceptFrame = { [weak transport] in
            transport?.canAcceptVideoFrame ?? false
        }

        camera.encoder.onEncodedFrame = { [weak transport] data, isKeyframe, tsUs, isHEVC in
            transport?.sendVideoFrame(data: data, isKeyframe: isKeyframe, timestampUs: tsUs, isHEVC: isHEVC)
        }

        camera.onStatusChanged = { [weak camera, weak transport] in
            guard let camera, let transport else { return }
            transport.sendStatus(camera.statusDictionary())
        }

        transport.onClientConnected = { [weak camera, weak transport] in
            guard let camera, let transport else { return }
            camera.encoder.requestKeyframe()
            transport.sendStatus(camera.statusDictionary())
        }

        transport.onControlCommand = { [weak camera] cmd in
            guard let camera, let name = cmd["cmd"] as? String else { return }
            switch name {
            case "request_keyframe":
                camera.encoder.requestKeyframe()
            case "set_lens":
                if let lens = cmd["lens"] as? String {
                    camera.selectLens(lens)
                }
            case "set_resolution":
                if let w = cmd["width"] as? Int, let h = cmd["height"] as? Int {
                    camera.setResolution(width: Int32(w), height: Int32(h))
                }
            case "set_fps":
                if let fps = cmd["fps"] as? Int {
                    camera.setFPS(Int32(fps))
                }
            case "set_bitrate":
                if let mbps = cmd["mbps"] as? Int {
                    camera.setBitrateMbps(mbps)
                }
            case "set_codec":
                if let raw = cmd["codec"] as? String, let c = StreamCodec(rawValue: raw) {
                    camera.setCodec(c)
                }
            case "set_zoom":
                if let z = cmd["zoom"] as? Double {
                    camera.setZoom(CGFloat(z))
                }
            case "set_focus":
                let mode = cmd["mode"] as? String ?? "auto"
                let val = (cmd["value"] as? Double).map(Float.init) ?? 0.5
                camera.setFocus(mode: mode, value: val)
            case "set_exposure":
                let mode = cmd["mode"] as? String ?? "auto"
                let ev = (cmd["ev"] as? Double).map(Float.init) ?? 0.0
                camera.setExposure(mode: mode, ev: ev)
            case "set_wb":
                let mode = cmd["mode"] as? String ?? "auto"
                let kelvin = (cmd["kelvin"] as? Double).map(Float.init) ?? 5200.0
                camera.setWhiteBalance(mode: mode, kelvin: kelvin)
            case "set_stabilization":
                camera.setStabilization(cmd["enabled"] as? Bool ?? false)
            case "set_orientation":
                camera.setPortraitOutput((cmd["mode"] as? String) == "portrait")
            case "set_torch":
                camera.setTorch(cmd["enabled"] as? Bool ?? false)
            case "set_oled":
                oledDimmed = cmd["enabled"] as? Bool ?? false
            default:
                break
            }
        }
    }
}

private extension Color {
    static let emeraldStudio = Color(red: 0.06, green: 0.72, blue: 0.51)
    static let amberFocus = Color(red: 0.96, green: 0.72, blue: 0.14)
}
