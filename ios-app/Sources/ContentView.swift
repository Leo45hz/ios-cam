import AVFoundation
import SwiftUI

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

    var body: some View {
        ZStack {
            Color.black.ignoresSafeArea()

            CameraPreviewView(session: camera.session)
                .ignoresSafeArea()

            if oledDimmed {
                Color.black.opacity(0.96)
                    .ignoresSafeArea()
                    .onTapGesture { oledDimmed = false }
                    .overlay(
                        VStack(spacing: 8) {
                            Image(systemName: "moon.fill")
                                .font(.title2)
                                .foregroundColor(.white.opacity(0.45))
                            Text("Modo ahorro OLED activo\nToca para mostrar la vista previa")
                                .font(.caption)
                                .multilineTextAlignment(.center)
                                .foregroundColor(.white.opacity(0.45))
                        }
                    )
            } else {
                VStack {
                    HStack {
                        HStack(spacing: 8) {
                            Circle()
                                .fill(transport.isClientConnected ? Color.green : Color.orange)
                                .frame(width: 10, height: 10)
                            VStack(alignment: .leading, spacing: 2) {
                                Text(transport.statusMessage)
                                    .font(.caption.bold())
                                    .foregroundColor(.white)
                                Text("IP Wi-Fi: \(transport.localIPAddress)  •  \(camera.currentResolution.width)x\(camera.currentResolution.height) @ \(camera.currentFPS) FPS")
                                    .font(.caption2)
                                    .foregroundColor(.white.opacity(0.75))
                            }
                        }
                        .padding(.horizontal, 12)
                        .padding(.vertical, 8)
                        .background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: 12))

                        Spacer()

                        Button {
                            oledDimmed = true
                        } label: {
                            Label("Ahorro OLED", systemImage: "moon.stars.fill")
                                .font(.caption.bold())
                                .padding(.horizontal, 12)
                                .padding(.vertical, 8)
                                .background(.ultraThinMaterial, in: Capsule())
                                .foregroundColor(.white)
                        }
                    }
                    .padding()

                    Spacer()

                    ScrollView(.horizontal, showsIndicators: false) {
                        HStack(spacing: 10) {
                            ForEach(camera.availableLenses) { lens in
                                Button {
                                    camera.selectLens(lens.id)
                                } label: {
                                    Text(lens.label)
                                        .font(.caption.bold())
                                        .padding(.horizontal, 12)
                                        .padding(.vertical, 8)
                                        .background(
                                            camera.activeLensId == lens.id
                                                ? Color.blue
                                                : Color.black.opacity(0.55),
                                            in: Capsule()
                                        )
                                        .foregroundColor(.white)
                                }
                            }
                        }
                        .padding(.horizontal)
                    }
                    .padding(.bottom, 18)
                }
            }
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

    private func wirePipeline() {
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
