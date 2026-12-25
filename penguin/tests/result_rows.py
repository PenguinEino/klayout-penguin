# SPDX-License-Identifier: GPL-3.0-or-later
"""Rows of the two tables of the verification result, as the tests read and select them."""


def select(found, index):
    item = found.nodes[index]
    item.treeWidget().setCurrentItem(item)


def verdict(found):
    return found.lvs.head.text + found.drc.head.text


def items(table):
    """Every row from top to bottom, with the rows that fold others."""
    for i in range(table.tree.topLevelItemCount):
        item = table.tree.topLevelItem(i)
        yield item
        for k in range(item.childCount()):
            yield item.child(k)


def cells(item):
    return [item.text(k) for k in range(item.columnCount())]
