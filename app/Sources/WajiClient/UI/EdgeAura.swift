import SwiftUI

/// Liquid light that flows around the edges of the screen while Waji is
/// listening or acting, so you always know it is busy, even when the Drop is
/// out of sight. Three layers of the same rounded frame (a wide soft glow, a
/// mid glow and a thin bright rim) carry two gradients turning in opposite
/// directions; where they cross, the light pools like water. While listening
/// the glow swells with your voice. The colour follows the state: blue while
/// working, amber when it waits for you, red on an error, green when done.
///
/// Display only: it never takes a click, and it is left out of the screen the
/// model sees with the rest of the overlay. Reduce Motion holds it still.
struct EdgeAura: View {
    @ObservedObject var model: BuddyModel
    let size: CGSize

    /// Rounded like the corners of a Mac display.
    private let corner: CGFloat = 14

    var body: some View {
        let state = model.state
        let on = Self.shows(state)
        Group {
            if on {
                if Theme.Motion.reduce {
                    frame(time: 0, colors: Self.colors(for: state), level: 0.35)
                } else {
                    TimelineView(.animation(minimumInterval: 1.0 / 60.0)) { tl in
                        let t = tl.date.timeIntervalSinceReferenceDate
                        frame(time: t, colors: Self.colors(for: state), level: level(state: state, time: t))
                    }
                }
            }
        }
        .frame(width: size.width, height: size.height)
        .opacity(on ? 1 : 0)
        .animation(.easeInOut(duration: 0.45), value: on)
        .animation(.easeInOut(duration: 0.6), value: state)
        .allowsHitTesting(false)
    }

    static func shows(_ s: BuddyState) -> Bool {
        switch s {
        case .listening, .thinking, .working, .waiting, .error, .done: return true
        case .idle, .paused: return false
        }
    }

    static func colors(for s: BuddyState) -> [Color] {
        switch s {
        case .waiting: return [hex(0xFFB547), hex(0xFFD98A), hex(0xFF8A3D), hex(0xFFE7B0)]
        case .error: return [hex(0xFF4D5E), hex(0xFF8A8A), hex(0xD9264A), hex(0xFFB3B3)]
        case .done: return [hex(0x2BD99A), hex(0x8CF5CF), hex(0x14B87A), hex(0xC6FFE9)]
        case .listening: return [hex(0x7FDBFF), hex(0x6E7BFF), hex(0x2F7BFF), hex(0xB8F1FF)]
        default: return [hex(0x2F7BFF), hex(0x7FDBFF), hex(0x1440C8), hex(0x9FEBFF)]
        }
    }

    /// 0...1: how bright the light is. Listening follows the microphone;
    /// thinking breathes slowly; working holds steady with a soft shimmer.
    private func level(state: BuddyState, time t: Double) -> Double {
        switch state {
        case .listening: return 0.3 + 0.7 * min(1, max(0, model.micLevel) * 1.6)
        case .thinking: return 0.45 + 0.25 * (0.5 + 0.5 * sin(t * 2.2))
        case .waiting: return 0.55 + 0.3 * (0.5 + 0.5 * sin(t * 3.4))
        default: return 0.6 + 0.08 * sin(t * 1.3)
        }
    }

    @ViewBuilder
    private func frame(time t: Double, colors c: [Color], level: Double) -> some View {
        let stops = c + [c[0]]
        let spinA = AngularGradient(colors: stops, center: .center, angle: .degrees(t * 48))
        let spinB = AngularGradient(colors: stops.reversed(), center: .center, angle: .degrees(-t * 31 + 90))
        let shape = RoundedRectangle(cornerRadius: corner, style: .continuous)
        ZStack {
            // Wide, soft glow that bleeds into the screen.
            shape.strokeBorder(spinA, lineWidth: 20 + 18 * level)
                .blur(radius: 22)
                .opacity(0.35 + 0.4 * level)
            // The counter-turning current: where it meets the first, light pools.
            shape.strokeBorder(spinB, lineWidth: 12 + 10 * level)
                .blur(radius: 12)
                .opacity(0.3 + 0.35 * level)
                .blendMode(.plusLighter)
            // Thin bright rim, like the surface of water catching light.
            shape.strokeBorder(spinA, lineWidth: 2.5)
                .blur(radius: 0.6)
                .opacity(0.55 + 0.45 * level)
        }
        .drawingGroup()
    }

    private static func hex(_ v: UInt32) -> Color {
        Color(.sRGB, red: Double((v >> 16) & 0xFF) / 255, green: Double((v >> 8) & 0xFF) / 255,
              blue: Double(v & 0xFF) / 255, opacity: 1)
    }
}
