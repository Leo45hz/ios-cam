import AVFoundation
import SwiftUI
import UIKit

struct CameraPreviewView: UIViewRepresentable {
    let session: AVCaptureSession

    func makeUIView(context: Context) -> PreviewUIView {
        let view = PreviewUIView()
        view.previewLayer.session = session
        view.previewLayer.videoGravity = .resizeAspectFill
        return view
    }

    func updateUIView(_ uiView: PreviewUIView, context: Context) {
        if uiView.previewLayer.session !== session {
            uiView.previewLayer.session = session
        }
    }

    final class PreviewUIView: UIView {
        override class var layerClass: AnyClass { AVCaptureVideoPreviewLayer.self }
        var previewLayer: AVCaptureVideoPreviewLayer { layer as! AVCaptureVideoPreviewLayer }
    }
}

struct ContentView: View {
    @StateObject private var camera = CameraEngine()
    @StateObject private var transport = TransportServer()
    @State private var oledDimmed = false
    @State private var showStudioSheet = false
    @State private var copiedIPToast = false

    private let resolutions = ["720p", "1080p", "4K"]
    private let fpsOptions: [Int32] = [24, 30, 60]
    private let bitrateOptions = [8, 15, 25]

    var body: some View {
        ZStack {
            Color.black.ignoresSafeArea()

            CameraPreviewView(session: camera.session)
                .ignoresSafeArea()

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
        }
        .onDisappear {
            camera.stop()
            transport.stop()
        }
    }

    private var oledOverlay: some View {
        Color.black.opacity(0.97)
            .ignoresSafeArea()
            .onTapGesture { oledDimmed = false }
            .overlay(
                VStack(spacing: 10) {
                    Image(systemName: "moon.stars.fill")
                        .font(.system(size: 28))
                        .foregroundColor(.white.opacity(0.38))
                    Text("Ahorro OLED activo")
                        .font(.subheadline.weight(.semibold))
                        .foregroundColor(.white.opacity(0.5))
                    Text("\(camera.currentResolution.width)×\(camera.currentResolution.height) • \(camera.currentFPS) FPS")
                        .font(.caption.monospacedDigit())
                        .foregroundColor(.white.opacity(0.32))
                    Text("Toca en cualquier parte para despertar")
                        .font(.caption2)
                        .foregroundColor(.white.opacity(0.28))
                        .padding(.top, 4)
                }
            )
    }

    private var mainHUD: some View {
        VStack(spacing: 0) {
            topBar
            Spacer()
            if copiedIPToast {
                Text("IP copiada al portapapeles")
                    .font(.caption.bold())
                    .padding(.horizontal, 14)
                    .padding(.vertical, 7)
                    .background(Color.green.opacity(0.88), in: Capsule())
                    .foregroundColor(.white)
                    .padding(.bottom, 10)
            }
            bottomDock
        }
    }

    private var topBar: some View {
        HStack(spacing: 10) {
            Button {
                UIPasteboard.general.string = transport.localIPAddress
                withAnimation { copiedIPToast = true }
                DispatchQueue.main.asyncAfter(deadline: .now() + 1.8) {
                    withAnimation { copiedIPToast = false }
                }
            } label: {
                HStack(spacing: 8) {
                    Circle()
                        .fill(transport.isClientConnected ? Color.green : Color.orange)
                        .frame(width: 9, height: 9)
                    VStack(alignment: .leading, spacing: 1) {
                        Text(transport.statusMessage)
                            .font(.caption.weight(.bold))
                            .foregroundColor(.white)
                        Text("IP: \(transport.localIPAddress)  •  \(camera.currentResolution.width)×\(camera.currentResolution.height) @ \(camera.currentFPS)Hz")
                            .font(.caption2.monospacedDigit())
                            .foregroundColor(.white.opacity(0.75))
                    }
                }
                .padding(.horizontal, 12)
                .padding(.vertical, 8)
                .background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
            }

            Spacer()

            Button {
                camera.setTorch(!camera.isTorchOn)
            } label: {
                Image(systemName: camera.isTorchOn ? "flashlight.on.fill" : "flashlight.off.fill")
                    .font(.subheadline.weight(.semibold))
                    .frame(width: 38, height: 38)
                    .background(camera.isTorchOn ? AnyShapeStyle(Color.yellow.opacity(0.85)) : AnyShapeStyle(.ultraThinMaterial), in: Circle())
                    .foregroundColor(camera.isTorchOn ? .black : .white)
            }

            Button {
                showStudioSheet = true
            } label: {
                Image(systemName: "slider.horizontal.3")
                    .font(.subheadline.weight(.semibold))
                    .frame(width: 38, height: 38)
                    .background(.ultraThinMaterial, in: Circle())
                    .foregroundColor(.white)
            }

            Button {
                oledDimmed = true
            } label: {
                Image(systemName: "moon.fill")
                    .font(.subheadline.weight(.semibold))
                    .frame(width: 38, height: 38)
                    .background(.ultraThinMaterial, in: Circle())
                    .foregroundColor(.white)
            }
        }
        .padding(.horizontal, 14)
        .padding(.top, 10)
    }

    private var bottomDock: some View {
        VStack(spacing: 10) {
            // Resolution + FPS / Hz selector right on the iPhone
            HStack(spacing: 8) {
                HStack(spacing: 4) {
                    ForEach(resolutions, id: \.self) { res in
                        Button {
                            camera.setResolutionPreset(res)
                        } label: {
                            Text(res)
                                .font(.caption.weight(.bold))
                                .padding(.horizontal, 10)
                                .padding(.vertical, 6)
                                .background(
                                    camera.resolutionPreset == res ? Color.blue : Color.white.opacity(0.08),
                                    in: Capsule()
                                )
                                .foregroundColor(.white)
                        }
                    }
                }
                .padding(4)
                .background(Color.black.opacity(0.45), in: Capsule())

                Spacer()

                HStack(spacing: 4) {
                    ForEach(fpsOptions, id: \.self) { fps in
                        Button {
                            camera.setFPS(fps)
                        } label: {
                            Text("\(fps) FPS")
                                .font(.caption.weight(.bold))
                                .padding(.horizontal, 10)
                                .padding(.vertical, 6)
                                .background(
                                    camera.requestedFPS == fps ? Color.emerald : Color.white.opacity(0.08),
                                    in: Capsule()
                                )
                                .foregroundColor(.white)
                        }
                    }
                }
                .padding(4)
                .background(Color.black.opacity(0.45), in: Capsule())
            }

            // Physical Lens selector
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 8) {
                    ForEach(camera.availableLenses) { lens in
                        Button {
                            camera.selectLens(lens.id)
                        } label: {
                            Text(lens.label)
                                .font(.caption.weight(.semibold))
                                .padding(.horizontal, 12)
                                .padding(.vertical, 8)
                                .background(
                                    camera.activeLensId == lens.id
                                        ? Color.blue
                                        : Color.white.opacity(0.12),
                                    in: Capsule()
                                )
                                .foregroundColor(.white)
                        }
                    }
                }
            }
        }
        .padding(14)
        .background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: 20, style: .continuous))
        .padding(.horizontal, 12)
        .padding(.bottom, 12)
    }

    private var studioSettingsSheet: some View {
        NavigationStack {
            Form {
                Section("Calidad de transmisión (Bitrate)") {
                    Picker("Bitrate", selection: Binding(
                        get: { camera.bitrateMbps },
                        set: { camera.setBitrateMbps($0) }
                    )) {
                        ForEach(bitrateOptions, id: \.self) { mbps in
                            Text(mbps == 8 ? "8 Mbps (Fluido Wi-Fi)" : (mbps == 15 ? "15 Mbps (Alta)" : "25 Mbps (Máxima USB)"))
                                .tag(mbps)
                        }
                    }
                    .pickerStyle(.segmented)

                    Toggle("Estabilización electrónica", isOn: Binding(
                        get: { camera.stabilizationEnabled },
                        set: { camera.setStabilization($0) }
                    ))
                }

                Section("Óptica y Exposición") {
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
                }
            }
            .navigationTitle("Ajustes de Estudio")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button("Listo") { showStudioSheet = false }
                }
            }
        }
        .presentationDetents([.medium, .large])
    }

    private func wirePipeline() {
        camera.shouldAcceptFrame = { [weak transport] in
            transport?.canAcceptVideoFrame ?? false
        }

        camera.encoder.onEncodedFrame = { [weak transport] data, isKeyframe, tsUs in
            transport?.sendVideoFrame(data: data, isKeyframe: isKeyframe, timestampUs: tsUs)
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
            case "set_torch":
                let enabled = cmd["enabled"] as? Bool ?? false
                camera.setTorch(enabled)
            default:
                break
            }
        }
    }
}

private extension Color {
    static let emerald = Color(red: 0.06, green: 0.72, blue: 0.51)
}
