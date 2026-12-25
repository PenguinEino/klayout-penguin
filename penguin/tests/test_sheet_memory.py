# SPDX-License-Identifier: GPL-3.0-or-later
"""#415 Drawing in one tab and then in another leaves no widget, no picture and no memory behind.

The canvas owns the transparent sheets for lines and marks. PYA keeps such a widget in Python with all it
holds, also after _destroy(). A sheet for every change of the tab was a picture of the whole canvas each time.
The soak finds this too, but only at the end of the complete run (nav/soak.sh).
"""
# penguin: default mode
from collections import Counter
import ctypes
import gc
from pathlib import Path
import sys
import unittest
import weakref

import pya

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_path_keepout as base
from test_path_keepout import B, app, gui, hooks, panel, qt, window
from penguin import ratsnest, snap_marks


class Statistics(ctypes.Structure):
    """malloc_statistics_t of macOS."""
    _fields_ = [("blocks", ctypes.c_uint), ("live", ctypes.c_size_t),
                ("max_live", ctypes.c_size_t), ("allocated", ctypes.c_size_t)]


class Arenas(ctypes.Structure):
    """struct mallinfo2 of glibc. The large pictures are in mapped, all else is in used."""
    _fields_ = [(name, ctypes.c_size_t) for name in (
        "arena", "ordblks", "smblks", "hblks", "mapped", "usmblks", "fsmblks", "used", "free", "keepcost")]


def heap():
    if sys.platform != "darwin":
        info = ctypes.CDLL(None).mallinfo2
        info.restype = Arenas
        found = info()
        return found.used + found.mapped
    zone = ctypes.CDLL(None).malloc_zone_statistics
    zone.argtypes, zone.restype = (ctypes.c_void_p, ctypes.POINTER(Statistics)), None
    found = Statistics()
    zone(None, ctypes.byref(found))
    return found.live


def kept():
    """All widgets and pictures that Python still knows."""
    gui.settle()
    app.sendPostedEvents(None, int(pya.QEvent.DeferredDelete))
    gc.collect()
    return Counter(type(o).__module__ + "." + type(o).__name__ for o in gc.get_objects()
                   if isinstance(o, (pya.QWidget, pya.QImage, pya.QPixmap)))


class SheetMemory(base.PathKeepout):
    def draw(self, tab, tool):
        """One drawing with the gray area, its lines and a mark. Returns the sheet of the lines."""
        self.view, self.ed = tab
        window.current_view_index = window.index_of(self.view)
        gui.settle()
        panel.tick()
        self.canvas = next(w for w in app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.view.switch_mode(tool)
        gui.settle()
        self.mouse(-17, 0)
        self.mouse(-12, 6, click=False)
        self.mouse(-4, 1, click=False)
        self.canvas.grab()
        sheet = hooks.area.lines.sheet
        self.assertEqual(sheet.view, self.view)
        self.assertIsNotNone(sheet.image, tool)
        self.key(qt.Key_Escape)
        self.key(qt.Key_Escape)
        panel.tick()
        self.assertIsNone(sheet.image, "Nothing is drawn, but the picture is still there")
        return sheet

    def test_two_tabs(self):
        tabs = []
        for layer in ("M1", "M2"):
            self.start(layer, [B(0, -4000, 4000, 4000)])
            tabs.append((self.view, self.ed))
        seen, sizes, sheets = [], [], []
        for i in range(18):
            sheets.append(weakref.ref(self.draw(tabs[i % 2], ("path", "box", "polygon")[i % 3])))
            if i % 6 == 5:
                seen.append(kept())
                sizes.append(heap())
        self.assertEqual(seen[1] - seen[0], Counter())
        self.assertEqual(seen[2] - seen[1], Counter())
        self.assertEqual(len({id(ref()) for ref in sheets}), 2)
        picture = 4 * self.view.viewport_width() * self.view.viewport_height()
        print(f"RATE sheets: heap {sizes[0] / 1e6:.1f}, {sizes[1] / 1e6:.1f}, {sizes[2] / 1e6:.1f} MB, one picture {picture / 1e6:.1f} MB")
        # Six more drawings keep less than one picture.
        self.assertLess(sizes[2] - sizes[1], picture)
        sheets += [weakref.ref(s) for s in ratsnest._sheets + snap_marks._sheets if s.view in [view for view, _ in tabs]]
        self.assertGreater(len({id(ref()) for ref in sheets}), 2)
        # The end of a tab frees its sheets of every kind.
        self.view = self.ed = None
        tabs.clear()
        self.doCleanups()
        hooks.area.lines.sheet = None
        for module in (ratsnest, snap_marks):
            module._sheets[:] = [s for s in module._sheets if not s._destroyed()]
        hooks.area.lines.sheets[:] = [s for s in hooks.area.lines.sheets if not s._destroyed()]
        kept()
        self.assertEqual([ref() for ref in sheets if ref() is not None], [])


if __name__ == "__main__":
    suite = unittest.TestSuite([SheetMemory("test_two_tabs")])
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Sheet memory failed")
