# SPDX-License-Identifier: GPL-3.0-or-later
"""Loaded with -rm by test_tour.py: writes down whether the guide has opened by itself, then ends KLayout."""
import json
import os
from pathlib import Path
import time

import pya

window = pya.MainWindow.instance()
began = time.monotonic()


def look():
    from penguin import ui
    panel = ui.panel
    if panel.first.waiting and time.monotonic() - began < 60:
        return
    if panel.first.waiting is False and time.monotonic() - look.done < 1:
        return
    timer.stop()
    cells = [window.view(k).active_cellview().cell_name for k in range(window.views())]
    Path(os.environ["PENGUIN_TOUR_OUT"]).write_text(json.dumps({"guide": panel.tour is not None, "cells": cells}))
    if os.environ.get("PENGUIN_TOUR_CRASH"):
        os._exit(0)
    while window.views():
        window.close_current_view()  # Or the window asks about the practice drawing.
    window.exit()  # This writes the settings.


look.done = began + 3
timer = pya.QTimer(window)
timer.timeout = look
timer.start(200)
