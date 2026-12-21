"""Renders macOS SF Symbols to small PNG files for the menu bar and menu.

rumps only takes image files, so each symbol is drawn once at 2x resolution
into data/icons/. The images are used as "template" images: macOS recolours
them to match a light or dark menu bar."""
from __future__ import annotations

import logging
from pathlib import Path

log = logging.getLogger(__name__)

# Menu bar states
STATUS_IDLE = "envelope"
STATUS_QUEUED = "envelope.badge"            # dot = emails waiting to go out
STATUS_PAUSED = "envelope.open"             # nothing will send while paused
STATUS_ATTENTION = "exclamationmark.triangle"  # Gmail disconnected

# Menu items
SEND = "paperplane"
QUEUE = "tray.full"
CLOCK = "clock"
RECENT = "clock.arrow.circlepath"
TEMPLATE = "doc.text"
PAUSE = "pause.circle"
RESUME = "play.circle"
DASHBOARD = "chart.bar.xaxis"
ACCOUNT = "person.crop.circle"
ACCOUNT_WARN = "person.crop.circle.badge.exclamationmark"
SETTINGS = "gearshape"
SENT = "checkmark.circle"
FAILED = "xmark.circle"
WAITING = "hourglass"
QUIT = "power"

ALL = [v for k, v in dict(globals()).items() if k.isupper() and isinstance(v, str)]


def _render(name: str, px: int, path: Path) -> bool:
    from AppKit import (NSBitmapImageFileTypePNG, NSBitmapImageRep, NSCompositingOperationSourceOver,
                        NSDeviceRGBColorSpace, NSFontWeightRegular, NSGraphicsContext, NSImage,
                        NSImageSymbolConfiguration, NSMakeRect, NSZeroRect)

    img = NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, None)
    if img is None:
        return False
    cfg = NSImageSymbolConfiguration.configurationWithPointSize_weight_(px * 0.8, NSFontWeightRegular)
    img = img.imageWithSymbolConfiguration_(cfg)
    w, h = img.size()

    rep = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
        None, px, px, 8, 4, True, False, NSDeviceRGBColorSpace, 0, 0)
    ctx = NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep)
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.setCurrentContext_(ctx)
    scale = min(px * 0.86 / w, px * 0.86 / h)  # fit the glyph with a little padding
    dw, dh = w * scale, h * scale
    img.drawInRect_fromRect_operation_fraction_(
        NSMakeRect((px - dw) / 2, (px - dh) / 2, dw, dh), NSZeroRect, NSCompositingOperationSourceOver, 1.0)
    NSGraphicsContext.restoreGraphicsState()

    data = rep.representationUsingType_properties_(NSBitmapImageFileTypePNG, {})
    return bool(data and data.writeToFile_atomically_(str(path), True))


class Icons:
    """Maps symbol names to PNG paths; returns None if a symbol can't be drawn
    (very old macOS), so callers fall back to text."""

    def __init__(self, folder: Path, px: int = 40):
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True)
        self.paths: dict[str, str] = {}
        for name in ALL:
            path = folder / f"{name}.png"
            try:
                if path.exists() or _render(name, px, path):
                    self.paths[name] = str(path)
            except Exception:
                log.exception("Could not render icon %s", name)

    def __getitem__(self, name: str) -> str | None:
        return self.paths.get(name)
