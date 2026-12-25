# SPDX-License-Identifier: GPL-3.0-or-later
"""The mark on a label that names hand-drawn metal. Older versions bound metal with it."""
from . import editor

# GDS property on the label only. Neither a regular text nor a property
# belonging to another application is permission to rename or erase it.
MANUAL = 119
PREFIX = editor.PREFIX + "manual-v1:"


def is_manual(shape):
    return shape.is_text() and shape.property(MANUAL) == PREFIX + shape.text_string
