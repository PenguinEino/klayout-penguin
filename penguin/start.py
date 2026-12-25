# SPDX-License-Identifier: GPL-3.0-or-later
"""Load with -rm, before the first layout opens."""
from penguin import connected, overlap, stock_preview, ui

ui.install()
stock_preview.install(ui.panel)
overlap.install(ui.panel)
connected.install(ui.panel)
