import AppKit
import SwiftUI

/// The Drop Island: a liquid status pill at the top centre of the main screen.
///
/// When a task starts, a bead of water swells out of the top edge, pinches
/// off, falls, splashes and spreads into a pill that shows the state and the
/// current step. While the agent works, small drips pull off the pill and fall
/// away. When the task ends the pill gathers back into a drop and is drawn up
/// into the top edge.
///
/// The liquid is drawn as metaballs: shapes are blurred together, then cut at
/// half alpha, so the drop, its neck and the drips merge and split like water.
/// Display only: it never takes clicks (the Stop button stays on the label
/// pill beside the companion).
struct DropIsland: View {
    @ObservedObject var model: BuddyModel
    /// Width of the screen it sits on.
    let screenWidth: CGFloat

    /// When the drop fell and lifted, and what it last showed. A class on the
    /// model because SwiftUI's @State macro is not available without Xcode.
    final class Clock {
        var dropStart: Double?
        var liftStart: Double?
        var lastText = ""
        var lastState: BuddyState = .idle
    }
    private var clock: Clock { model.islandClock }
    private var dropStart: Double? { get { clock.dropStart } nonmutating set { clock.dropStart = newValue } }
    private var liftStart: Double? { get { clock.liftStart } nonmutating set { clock.liftStart = newValue } }
    private var lastText: String { get { clock.lastText } nonmutating set { clock.lastText = newValue } }
    private var lastState: BuddyState { get { clock.lastState } nonmutating set { clock.lastState = newValue } }

    static let canvasSize = CGSize(width: 460, height: 150)
    /// Centre line of the settled pill, below the menu bar.
    static let restY: CGFloat = 56
    static let pillHeight: CGFloat = 36

    // Timeline (seconds)
    static let tForm = 0.28, tFall = 0.30, tLift = 0.55

    var active: Bool { model.visible && (model.state != .idle || model.confirm != nil) }

    var text: String {
        if let c = model.confirm { return c.summary }
        return model.labelText.isEmpty ? model.state.word : model.labelText
    }

    var tint: [Color] {
        if model.confirm != nil { return [Color(hex: 0xFFD36B), Color(hex: 0xF2A600)] }
        switch model.state {
        case .error: return [Color(hex: 0xFF7A93), Color(hex: 0xE3365A)]
        case .waiting, .paused: return [Color(hex: 0xFFD36B), Color(hex: 0xF2A600)]
        case .done: return [Color(hex: 0x6FE3B0), Color(hex: 0x1FA971)]
        default: return [Color(hex: 0x7FDBFF), Color(hex: 0x2F7BFF)]
        }
    }

    var pillWidth: CGFloat {
        let chars = CGFloat(min(text.count, 46))
        return min(Self.canvasSize.width - 40, max(150, 80 + chars * 7.1))
    }

    var body: some View {
        let t = model.pose.time
        let geo = geometry(at: t)
        ZStack(alignment: .top) {
            if let geo {
                LinearGradient(colors: tint, startPoint: .top, endPoint: .bottom)
                    .mask(Liquid(blobs: geo.blobs))
                    .overlay(alignment: .top) { gloss(geo) }
                    .shadow(color: tint.last!.opacity(0.35 * geo.settle), radius: 12, y: 6)
                if geo.settle > 0.01 { label(geo, time: t) }
                if let r = geo.ripple {
                    Capsule().stroke(tint.last!.opacity(0.55 * (1 - r)), lineWidth: 1.5)
                        .frame(width: pillWidth * (0.6 + 0.6 * r), height: Self.pillHeight * (0.6 + 0.9 * r))
                        .position(x: Self.canvasSize.width / 2, y: Self.restY)
                }
            }
        }
        .frame(width: Self.canvasSize.width, height: Self.canvasSize.height, alignment: .top)
        .position(x: screenWidth / 2, y: Self.canvasSize.height / 2)
        .allowsHitTesting(false)
        .accessibilityHidden(true)
        .onAppear { sync(t) }
        .onChange(of: active) { sync(t) }
        .onChange(of: text) { _, new in if active { lastText = new } }
        .onChange(of: model.state) { _, s in if s != .idle { lastState = s } }
    }

    private func sync(_ t: Double) {
        if active {
            lastText = text
            lastState = model.state
            if dropStart == nil || liftStart != nil {
                // Restarting mid-lift: skip straight to a fresh drop.
                dropStart = t
                liftStart = nil
            }
        } else if dropStart != nil && liftStart == nil {
            liftStart = t
        }
    }

    // MARK: - Geometry

    struct Blob { var rect: CGRect; var capsule = false }
    struct Geo {
        var blobs: [Blob]
        var pill: CGRect?
        /// 0 while falling, 1 once the pill has settled (drives text and gloss).
        var settle: Double
        /// 0...1 progress of the splash ripple, nil when not splashing.
        var ripple: Double?
    }

    func geometry(at t: Double) -> Geo? {
        guard let start = dropStart else { return nil }
        let cx = Self.canvasSize.width / 2, restY = Self.restY, h = Self.pillHeight
        let w = pillWidth
        if Theme.Motion.reduce {
            let fade: Double = liftStart.map { max(0, 1 - (t - $0) / 0.2) } ?? min(1, (t - start) / 0.2)
            if fade <= 0 { return nil }
            let r = CGRect(x: cx - w / 2, y: restY - h / 2, width: w, height: h)
            return Geo(blobs: [Blob(rect: r, capsule: true)], pill: r, settle: fade)
        }
        if let lift = liftStart { return liftGeometry(t - lift, cx: cx, w: w) }

        let s = t - start
        var blobs: [Blob] = []
        func circle(_ x: CGFloat, _ y: CGFloat, _ rw: CGFloat, _ rh: CGFloat) {
            blobs.append(Blob(rect: CGRect(x: x - rw, y: y - rh, width: rw * 2, height: rh * 2)))
        }
        // The film along the top edge the drop is pulled out of.
        func reservoir(_ k: CGFloat) {
            if k > 0.02 { circle(cx, -8, 44 * k + 8, 10 + 6 * k) }
        }

        if s < Self.tForm {
            // 1. A bead swells out of the top edge.
            let k = CGFloat(easeOut(s / Self.tForm))
            reservoir(1)
            circle(cx, 4 + 16 * k, 4 + 9 * k, 4 + 11 * k)
            return Geo(blobs: blobs, settle: 0)
        }
        let fallEnd = Self.tForm + Self.tFall
        if s < fallEnd {
            // 2. It pinches off and falls, stretched by its speed; a satellite trails it.
            let u = CGFloat((s - Self.tForm) / Self.tFall)
            let y = 22 + (restY - 22) * u * u
            let stretch = 1 + 0.4 * u
            reservoir(1 - u)
            circle(cx, y, 13 / sqrt(stretch), 13 * stretch)
            circle(cx, max(8, y - 24 * stretch), 4 * (1 - u * 0.5), 4 * (1 - u * 0.5))
            // The neck snapping back up into the film.
            if u < 0.35 { circle(cx, 10 - 10 * u, 5 * (1 - u / 0.35), 7 * (1 - u / 0.35)) }
            return Geo(blobs: blobs, settle: 0)
        }
        // 3. Splash: squash on impact, then spread into the pill with a damped wobble.
        let p = s - fallEnd
        let spread = 1 - exp(-6.5 * p) * cos(11 * p)
        let pw = 26 + (w - 26) * CGFloat(spread)
        let ph = h - 16 * CGFloat(exp(-5.5 * p) * cos(13 * p)) + CGFloat(sin(3.1 * s)) * 0.8
        let breathe = CGFloat(sin(2.2 * s)) * 1.6
        let pill = CGRect(x: cx - (pw + breathe) / 2, y: restY - ph / 2, width: pw + breathe, height: ph)
        blobs.append(Blob(rect: pill, capsule: true))
        reservoir(CGFloat(max(0, 1 - p / 0.35)) * 0.6)
        // While the agent works, drips pull off the bottom of the pill and fall away.
        if p > 0.8, [.thinking, .working, .listening].contains(model.state) {
            for i in 0..<2 {
                let period = 1.6, phase = (p + Double(i) * period / 2).truncatingRemainder(dividingBy: period) / period
                let q = CGFloat(phase)
                let x = cx + (i == 0 ? -1 : 1) * pw * 0.22
                let r = 5.5 * (1 - q)
                if r > 0.5 { circle(x, restY + ph / 2 - 2 + 46 * q * q, r * 0.9, r * (1 + 0.5 * q)) }
            }
        }
        return Geo(blobs: blobs, pill: pill, settle: min(1, max(0, (p - 0.12) / 0.3)),
                   ripple: p < 0.7 ? p / 0.7 : nil)
    }

    func liftGeometry(_ s: Double, cx: CGFloat, w: CGFloat) -> Geo? {
        guard s < Self.tLift else { return nil }
        let restY = Self.restY, h = Self.pillHeight
        let u = CGFloat(s / Self.tLift)
        // Gather into a drop (first 45 %), then get drawn up into the film.
        let g = CGFloat(easeInOut(min(1, Double(u / 0.45))))
        let pw = w + (26 - w) * g, ph = h + (26 - h) * g
        let up = CGFloat(easeIn(max(0, Double((u - 0.45) / 0.55))))
        let y = restY - (restY + 10) * up
        var blobs = [Blob(rect: CGRect(x: cx - pw / 2, y: y - ph / 2 * (1 + 0.3 * up), width: pw * (1 - 0.2 * up), height: ph * (1 + 0.3 * up)), capsule: true)]
        if up > 0 { blobs.append(Blob(rect: CGRect(x: cx - 30 * up - 8, y: -18, width: 60 * up + 16, height: 20 + 8 * up))) }
        return Geo(blobs: blobs, settle: Double(max(0, 1 - u / 0.3)))
    }

    // MARK: - Layers

    @ViewBuilder func gloss(_ geo: Geo) -> some View {
        if let p = geo.pill {
            Capsule()
                .fill(LinearGradient(colors: [.white.opacity(0.55), .white.opacity(0)], startPoint: .top, endPoint: .bottom))
                .frame(width: max(0, p.width - 22), height: p.height * 0.42)
                .position(x: p.midX, y: p.minY + p.height * 0.27)
                .opacity(geo.settle)
        }
    }

    @ViewBuilder func label(_ geo: Geo, time: Double) -> some View {
        let p = geo.pill ?? CGRect(x: Self.canvasSize.width / 2 - pillWidth / 2, y: Self.restY - Self.pillHeight / 2,
                                   width: pillWidth, height: Self.pillHeight)
        let shown = active ? text : lastText
        HStack(spacing: 7) {
            indicator(time: time)
            Text(shown).font(Theme.Typography.label).foregroundStyle(.white).lineLimit(1)
                .contentTransition(.interpolate)
        }
        .shadow(color: .black.opacity(0.18), radius: 1, y: 0.5)
        .padding(.horizontal, 16)
        .frame(width: max(0, p.width), height: p.height)
        .clipped()
        .position(x: p.midX, y: p.midY)
        .opacity(geo.settle)
        .scaleEffect(0.92 + 0.08 * geo.settle)
    }

    /// Left of the text: live voice bars while listening, a glowing ring that
    /// turns while thinking or working, a plain dot otherwise.
    @ViewBuilder func indicator(time t: Double) -> some View {
        switch lastState {
        case .listening:
            let level = min(1, max(0, model.micLevel) * 1.8)
            HStack(spacing: 2) {
                ForEach(0..<5, id: \.self) { i in
                    let wobble = 0.5 + 0.5 * sin(t * (7 + Double(i) * 1.7) + Double(i) * 1.3)
                    let k = Theme.Motion.reduce ? 0.5 : 0.18 + 0.82 * (0.35 * wobble + 0.65 * level * (0.6 + 0.4 * wobble))
                    Capsule().fill(.white)
                        .frame(width: 2.6, height: 4 + 12 * k)
                }
            }
            .frame(width: 22, height: 16)
        case .thinking, .working:
            ZStack {
                Circle().stroke(.white.opacity(0.28), lineWidth: 2)
                Circle().trim(from: 0, to: 0.32)
                    .stroke(.white, style: StrokeStyle(lineWidth: 2, lineCap: .round))
                    .rotationEffect(.degrees(Theme.Motion.reduce ? 0 : t * (lastState == .thinking ? 260 : 420)))
                    .shadow(color: .white.opacity(0.9), radius: 3)
                Circle().fill(.white).frame(width: 3.5, height: 3.5)
                    .opacity(0.6 + 0.4 * sin(t * 4))
            }
            .frame(width: 14, height: 14)
        default:
            Circle().fill(.white).frame(width: 7, height: 7)
        }
    }

    // MARK: - Easing

    func easeOut(_ x: Double) -> Double { 1 - pow(1 - min(1, max(0, x)), 3) }
    func easeIn(_ x: Double) -> Double { pow(min(1, max(0, x)), 2.2) }
    func easeInOut(_ x: Double) -> Double { let v = min(1, max(0, x)); return v < 0.5 ? 4 * v * v * v : 1 - pow(-2 * v + 2, 3) / 2 }
}

/// The metaball layer: blobs blurred together and cut at half alpha.
private struct Liquid: View {
    let blobs: [DropIsland.Blob]
    var body: some View {
        Canvas { ctx, _ in
            ctx.addFilter(.alphaThreshold(min: 0.5, color: .white))
            ctx.addFilter(.blur(radius: 5))
            ctx.drawLayer { l in
                for b in blobs {
                    let path = b.capsule
                        ? Path(roundedRect: b.rect, cornerRadius: min(b.rect.width, b.rect.height) / 2, style: .continuous)
                        : Path(ellipseIn: b.rect)
                    l.fill(path, with: .color(.white))
                }
            }
        }
        .frame(width: DropIsland.canvasSize.width, height: DropIsland.canvasSize.height)
    }
}

private extension Color {
    init(hex: UInt32) {
        self.init(red: Double((hex >> 16) & 0xFF) / 255, green: Double((hex >> 8) & 0xFF) / 255, blue: Double(hex & 0xFF) / 255)
    }
}
