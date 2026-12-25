"""Draw the picture behind the disk image's window, at normal and double size, into the given folder."""
import sys
from pathlib import Path

import AppKit
from Foundation import NSMakePoint, NSMakeRect, NSString

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from make_icon import STRIPES  # noqa: E402

WIDTH, HEIGHT = 660, 440  # same as window_rect in dmg.py


def colour(r, g, b):
    return AppKit.NSColor.colorWithSRGBRed_green_blue_alpha_(r / 255, g / 255, b / 255, 1)


def write(text, top, size, weight, shade):
    font = AppKit.NSFont.systemFontOfSize_weight_(size, weight)
    style = {AppKit.NSFontAttributeName: font, AppKit.NSForegroundColorAttributeName: colour(shade, shade, shade)}
    text = NSString.stringWithString_(text)
    text.drawAtPoint_withAttributes_(NSMakePoint((WIDTH - text.sizeWithAttributes_(style).width) / 2, HEIGHT - top), style)


def draw():
    colour(228, 231, 239).set()  # light, as Finder writes the names under the icons in black
    AppKit.NSRectFill(NSMakeRect(0, 0, WIDTH, HEIGHT))
    start = 0
    for end, stripe in STRIPES:  # the logo's colours, across the top
        colour(*stripe).set()
        AppKit.NSRectFill(NSMakeRect(start * WIDTH / 32, HEIGHT - 10, (end - start) * WIDTH / 32, 10))
        start = end
    write("Drag Framekeep into Applications", 70, 20, AppKit.NSFontWeightSemibold, 31)
    arrow = AppKit.NSBezierPath.bezierPath()
    for point in ((296, 235), (364, 235)):
        (arrow.lineToPoint_ if arrow.elementCount() else arrow.moveToPoint_)(NSMakePoint(*point))
    arrow.moveToPoint_(NSMakePoint(345, 254))
    arrow.lineToPoint_(NSMakePoint(364, 235))
    arrow.lineToPoint_(NSMakePoint(345, 216))
    arrow.setLineWidth_(5)
    arrow.setLineCapStyle_(AppKit.NSLineCapStyleRound)
    arrow.setLineJoinStyle_(AppKit.NSLineJoinStyleRound)
    colour(120, 120, 120).set()
    arrow.stroke()
    write("The first time you open it, your Mac will block it. To allow it, open System Settings,", 362, 13, AppKit.NSFontWeightRegular, 70)
    write("choose Privacy & Security, scroll down and click Open Anyway.", 382, 13, AppKit.NSFontWeightRegular, 70)


for scale, name in ((1, "background.png"), (2, "background@2x.png")):
    picture = AppKit.NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
        None, WIDTH * scale, HEIGHT * scale, 8, 4, True, False, AppKit.NSDeviceRGBColorSpace, 0, 0)
    picture.setSize_((WIDTH, HEIGHT))
    AppKit.NSGraphicsContext.saveGraphicsState()
    AppKit.NSGraphicsContext.setCurrentContext_(AppKit.NSGraphicsContext.graphicsContextWithBitmapImageRep_(picture))
    draw()
    AppKit.NSGraphicsContext.restoreGraphicsState()
    picture.representationUsingType_properties_(AppKit.NSBitmapImageFileTypePNG, {}).writeToFile_atomically_(str(Path(sys.argv[1]) / name), True)
