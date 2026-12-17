#!/usr/bin/env swift
// Generate the WAJI AI brand icons: the macOS AppIcon.icns, a 1024 px PNG
// for the README and site, and a 32 px favicon PNG.
// The mark: a glossy 3D water drop with a heavy "W", on a deep-ocean squircle.
// Usage: swift app/scripts/make_waji_icon.swift [icns] [png dir]
import AppKit
import CoreGraphics
import Foundation

let args = CommandLine.arguments
let icnsPath = args.count > 1 ? args[1] : "app/Resources/AppIcon.icns"
let pngDir = args.count > 2 ? args[2] : "assets"

let cs = CGColorSpace(name: CGColorSpace.sRGB)!
func color(_ hex: UInt32, _ a: CGFloat = 1) -> CGColor {
    CGColor(colorSpace: cs, components: [CGFloat((hex >> 16) & 0xFF) / 255, CGFloat((hex >> 8) & 0xFF) / 255,
                                         CGFloat(hex & 0xFF) / 255, a])!
}
func gradient(_ stops: [(UInt32, CGFloat, CGFloat)]) -> CGGradient {
    CGGradient(colorsSpace: cs, colors: stops.map { color($0.0, $0.1) } as CFArray, locations: stops.map(\.2))!
}

/// A teardrop with its tip up: the tip at `tip`, a round bulb of radius r at c.
func teardrop(tip: CGPoint, c: CGPoint, r: CGFloat) -> CGMutablePath {
    let d = hypot(tip.x - c.x, tip.y - c.y)
    let theta = atan2(tip.y - c.y, tip.x - c.x)
    let alpha = acos(r / d)
    let t1 = CGPoint(x: c.x + r * cos(theta + alpha), y: c.y + r * sin(theta + alpha))
    let t2 = CGPoint(x: c.x + r * cos(theta - alpha), y: c.y + r * sin(theta - alpha))
    let p = CGMutablePath()
    p.move(to: tip)
    // Slightly convex shoulders read as liquid rather than a cone. The second
    // control point lies on the tangent line, so the shoulder meets the bulb smoothly.
    func shoulder(_ t: CGPoint, _ side: CGFloat) -> (CGPoint, CGPoint) {
        let nx = -(t.y - tip.y), ny = t.x - tip.x, n = hypot(nx, ny)
        let c1 = CGPoint(x: tip.x + (t.x - tip.x) * 0.35 + side * nx / n * r * 0.10,
                         y: tip.y + (t.y - tip.y) * 0.35 + side * ny / n * r * 0.10)
        let c2 = CGPoint(x: t.x + (tip.x - t.x) * 0.35, y: t.y + (tip.y - t.y) * 0.35)
        return (c1, c2)
    }
    let s2 = shoulder(t2, -1)
    p.addCurve(to: t2, control1: s2.0, control2: s2.1)
    p.addArc(center: c, radius: r, startAngle: theta - alpha, endAngle: theta + alpha - 2 * .pi, clockwise: true)
    let s1 = shoulder(t1, 1)
    p.addCurve(to: tip, control1: s1.1, control2: s1.0)
    p.closeSubpath()
    return p
}

func wPath(in rect: CGRect) -> CGPath {
    let font = NSFont.systemFont(ofSize: rect.height, weight: .black)
    let ctFont = font as CTFont
    var glyph = CGGlyph()
    var ch: UniChar = UniChar(UInt8(ascii: "W"))
    CTFontGetGlyphsForCharacters(ctFont, &ch, &glyph, 1)
    let g = CTFontCreatePathForGlyph(ctFont, glyph, nil)!
    let b = g.boundingBoxOfPath
    let k = min(rect.width / b.width, rect.height / b.height)
    // Glyphs are y-up; the canvas is flipped to y-down.
    var t = CGAffineTransform(translationX: rect.midX, y: rect.midY)
        .scaledBy(x: k, y: -k)
        .translatedBy(x: -b.midX, y: -b.midY)
    return g.copy(using: &t)!
}

func drawIcon(_ px: Int, plate: Bool = true) -> NSBitmapImageRep {
    let s = CGFloat(px)
    let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: px, pixelsHigh: px, bitsPerSample: 8,
                               samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
                               bytesPerRow: 0, bitsPerPixel: 0)!
    rep.size = NSSize(width: s, height: s)
    NSGraphicsContext.saveGraphicsState()
    let ctx = NSGraphicsContext(bitmapImageRep: rep)!.cgContext
    ctx.translateBy(x: 0, y: s)
    ctx.scaleBy(x: 1, y: -1)  // top-left origin

    let inset = plate ? s * 100 / 1024 : 0
    let box = CGRect(x: inset, y: inset, width: s - 2 * inset, height: s - 2 * inset)
    let u = box.width

    if plate {
        let squircle = CGPath(roundedRect: box, cornerWidth: u * 0.225, cornerHeight: u * 0.225, transform: nil)
        ctx.saveGState()
        ctx.setShadow(offset: CGSize(width: 0, height: -s * 0.018), blur: s * 0.035, color: color(0x000000, 0.4))
        ctx.addPath(squircle); ctx.setFillColor(color(0x050B24)); ctx.fillPath()
        ctx.restoreGState()

        ctx.saveGState()
        ctx.addPath(squircle); ctx.clip()
        // Deep ocean.
        ctx.drawLinearGradient(gradient([(0x0D1E5C, 1, 0), (0x071140, 1, 0.5), (0x030720, 1, 1)]),
                               start: CGPoint(x: box.minX, y: box.minY), end: CGPoint(x: box.maxX, y: box.maxY), options: [])
        // Electric glow welling up from below the drop.
        let gc = CGPoint(x: box.midX, y: box.minY + u * 0.80)
        ctx.drawRadialGradient(gradient([(0x2F7BFF, 0.75, 0), (0x2F7BFF, 0.22, 0.45), (0x2F7BFF, 0, 1)]),
                               startCenter: gc, startRadius: 0, endCenter: gc, endRadius: u * 0.62, options: [])
        // Cyan rim light top-left.
        let tc = CGPoint(x: box.minX + u * 0.15, y: box.minY + u * 0.05)
        ctx.drawRadialGradient(gradient([(0x7FDBFF, 0.25, 0), (0x7FDBFF, 0, 1)]),
                               startCenter: tc, startRadius: 0, endCenter: tc, endRadius: u * 0.55, options: [])
        // Ripples where the drop lands.
        for (i, a) in [(0, 0.55), (1, 0.32), (2, 0.16)] as [(CGFloat, CGFloat)] {
            let w = u * (0.50 + 0.17 * i), h = w * 0.17
            ctx.setStrokeColor(color(0x7FDBFF, a))
            ctx.setLineWidth(max(0.6, u * (0.012 - 0.003 * i)))
            ctx.strokeEllipse(in: CGRect(x: box.midX - w / 2, y: box.minY + u * 0.855 - h / 2, width: w, height: h))
        }
        // Glass rim.
        ctx.addPath(squircle); ctx.setStrokeColor(color(0xFFFFFF, 0.16)); ctx.setLineWidth(max(1, s * 0.008)); ctx.strokePath()
        ctx.restoreGState()
    }

    // The drop.
    let r = u * (plate ? 0.255 : 0.31)
    let c = CGPoint(x: box.midX, y: box.minY + u * (plate ? 0.555 : 0.62))
    let tip = CGPoint(x: box.midX, y: box.minY + u * (plate ? 0.12 : 0.02))
    let drop = teardrop(tip: tip, c: c, r: r)

    ctx.saveGState()
    ctx.setShadow(offset: CGSize(width: 0, height: u * 0.03), blur: u * 0.07, color: color(0x1F6BFF, 0.75))
    ctx.addPath(drop); ctx.setFillColor(color(0x2F7BFF)); ctx.fillPath()
    ctx.restoreGState()

    ctx.saveGState()
    ctx.addPath(drop); ctx.clip()
    ctx.drawLinearGradient(gradient([(0xB5F0FF, 1, 0), (0x5CC2FF, 1, 0.35), (0x2F7BFF, 1, 0.7), (0x1440C8, 1, 1)]),
                           start: tip, end: CGPoint(x: c.x, y: c.y + r), options: [])
    // Inner depth: darker towards the lower right.
    let dc = CGPoint(x: c.x + r * 0.55, y: c.y + r * 0.5)
    ctx.drawRadialGradient(gradient([(0x0A2A9E, 0.55, 0), (0x0A2A9E, 0, 1)]),
                           startCenter: dc, startRadius: 0, endCenter: dc, endRadius: r * 1.1, options: [])
    // Caustic glow on the bottom inside edge (light passing through water).
    let bc = CGPoint(x: c.x, y: c.y + r * 0.95)
    ctx.drawRadialGradient(gradient([(0xA8F4FF, 0.75, 0), (0xA8F4FF, 0, 1)]),
                           startCenter: bc, startRadius: 0, endCenter: bc, endRadius: r * 0.65, options: [])
    ctx.restoreGState()

    // The heavy W, embossed in white.
    let wRect = CGRect(x: c.x - r * 0.66, y: c.y - r * 0.40, width: r * 1.32, height: r * 0.86)
    let w = wPath(in: wRect)
    ctx.saveGState()
    ctx.setShadow(offset: CGSize(width: 0, height: u * 0.012), blur: u * 0.02, color: color(0x061A6B, 0.7))
    ctx.addPath(w); ctx.setFillColor(color(0xFFFFFF)); ctx.fillPath()
    ctx.restoreGState()
    ctx.saveGState()
    ctx.addPath(w); ctx.clip()
    ctx.drawLinearGradient(gradient([(0xFFFFFF, 1, 0), (0xDDF4FF, 1, 1)]),
                           start: CGPoint(x: 0, y: wRect.minY), end: CGPoint(x: 0, y: wRect.maxY), options: [])
    ctx.restoreGState()

    // Specular highlights: a long crescent on the left and a sparkle.
    ctx.saveGState()
    ctx.addPath(drop); ctx.clip()
    let hl = CGMutablePath()
    hl.addArc(center: c, radius: r * 0.80, startAngle: .pi * 0.95, endAngle: .pi * 1.38, clockwise: false)
    ctx.addPath(hl)
    ctx.setStrokeColor(color(0xFFFFFF, 0.75)); ctx.setLineWidth(r * 0.11); ctx.setLineCap(.round); ctx.strokePath()
    ctx.setFillColor(color(0xFFFFFF, 0.9))
    let sp = CGPoint(x: c.x - r * 0.30, y: c.y - r * 0.92)
    ctx.fillEllipse(in: CGRect(x: sp.x - r * 0.07, y: sp.y - r * 0.07, width: r * 0.14, height: r * 0.14))
    ctx.restoreGState()

    // Crisp edge for small sizes.
    ctx.addPath(drop); ctx.setStrokeColor(color(0xFFFFFF, 0.35)); ctx.setLineWidth(max(0.6, u * 0.006)); ctx.strokePath()

    NSGraphicsContext.restoreGraphicsState()
    return rep
}

let fm = FileManager.default
func png(_ rep: NSBitmapImageRep, _ path: String) throws {
    try rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: path))
}

let iconset = URL(fileURLWithPath: NSTemporaryDirectory()).appendingPathComponent("Waji-\(getpid()).iconset")
try? fm.removeItem(at: iconset)
try fm.createDirectory(at: iconset, withIntermediateDirectories: true)
for pt in [16, 32, 128, 256, 512] {
    for scale in [1, 2] {
        try png(drawIcon(pt * scale), iconset.appendingPathComponent("icon_\(pt)x\(pt)\(scale == 2 ? "@2x" : "").png").path)
    }
}
let proc = Process()
proc.executableURL = URL(fileURLWithPath: "/usr/bin/iconutil")
proc.arguments = ["-c", "icns", iconset.path, "-o", icnsPath]
try proc.run()
proc.waitUntilExit()
try? fm.removeItem(at: iconset)

try fm.createDirectory(atPath: pngDir, withIntermediateDirectories: true)
try png(drawIcon(1024), "\(pngDir)/waji-icon-1024.png")
try png(drawIcon(512, plate: false), "\(pngDir)/waji-drop-512.png")
try png(drawIcon(64), "\(pngDir)/waji-favicon-64.png")
print("wrote \(icnsPath) and PNGs in \(pngDir)")
