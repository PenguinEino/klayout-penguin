# SPDX-License-Identifier: GPL-3.0-or-later
"""Navigate official DRC markers and LVS cross-reference mismatches."""
from collections import defaultdict
from functools import cached_property
from html import escape
from pathlib import Path
import traceback
from typing import NamedTuple

from . import deck_rules, dimension, explain, explain_submission, probe, rebuild, result_marks, schematic, schematic_spice, submission, unconnected, verify
from .tech import pya
from .wording import say


class Finding(NamedTuple):
    code: str
    detail: str
    where: str
    box: pya.Box
    net: str = ""
    terminal: str = ""
    instance: str = ""
    markers: tuple = ()
    text: str = ""  # The official rule text without measurements.
    measure: float = None  # Distance of an official edge pair, in µm.
    items: frozenset = frozenset()  # Numbers of the official markers that this place stands for.
    also: tuple = ()  # Findings of other official rules at the same place.
    formula: str = ""  # What the deck computes for this rule.


class Occurrence(NamedTuple):
    prefix: str
    transform: object
    project: dict
    nets: dict


def _occurrences(ed):
    # The report names a definition. Show each transformed occurrence separately.
    results = defaultdict(list)
    def walk(cell, spec, prefix, trans, names):
        results[cell.name].append(Occurrence(prefix, trans, spec, names))
        blocks = {b["name"]: b for b in spec.get("blocks", [])}
        for inst in cell.each_inst():
            name = schematic.instance_name(inst)
            if name not in blocks:
                continue
            block = blocks[name]
            child = block["project"]
            mapped = {n: names[schematic._parent_net(block, n)] for n in schematic.nets(child)}
            walk(inst.cell, child, prefix + name + "/", trans * inst.cplx_trans, mapped)
    if not ed.project:  # Only the submission check works without a schematic.
        return {ed.top.name: [Occurrence("", pya.ICplxTrans(), {}, {})]}
    walk(ed.top, ed.project, "", pya.ICplxTrans(), {n: n for n in schematic.nets(ed.project)})
    return results


def _uses(ed, name):
    """Where a generated cell sits. The deck reports a fault inside it only once."""
    layout = ed.top.layout()
    cell = layout.cell(name)
    if cell is None:
        return ()
    walk = pya.RecursiveInstanceIterator(layout, ed.top)
    walk.targets = [cell.cell_index()]
    found = []
    while not walk.at_end():
        path = [schematic.instance_name(step.inst()) for step in walk.path()]
        prefix = "/".join(filter(None, path))
        step = walk.current_inst_element()
        found.append(Occurrence(prefix + "/" if prefix else "", walk.trans() * step.specific_cplx_trans(), {}, {}))
        walk.next()
    return found


def _unique(name, options):
    hits = [n for n in options if n.lstrip("#").casefold() == name.lstrip("#").casefold()]
    return hits[0] if name and len(hits) == 1 else ""


def _geometry(value):
    if value.is_edge_pair():
        pair = value.edge_pair()
        yield pair.first
        yield pair.second
    elif value.is_edge():
        yield value.edge()
    elif value.is_box():
        yield value.box()
    elif value.is_polygon():
        yield value.polygon()
    elif value.is_path():
        yield value.path().polygon()


def _owner(inspection, rule, markers):
    ed = inspection.ed
    if getattr(ed, "dirty", False):
        return "", ""  # Failed refresh: the previous extraction is stale.
    layer = rule.split(".", 1)[0]
    if layer not in ed.base.tech.routing:
        return "", ""
    owners = set()
    for marker in markers:
        if isinstance(marker, pya.Edge):
            points = [marker.p1, marker.p2, marker.bbox().center()]
        elif isinstance(marker, pya.Box):
            points = [marker.p1, marker.p2]
        else:
            points = list(marker.each_point_hull())
        found = set()
        for point in points:
            found.update(ed.base.probe(layer, point))
        if len(found) != 1:
            return "", ""
        owners.update(found)
    if len(owners) != 1:
        return "", ""
    net = owners.pop()
    # Do not infer a pin from its proximity to another object.
    def includes(m, point):
        if isinstance(m, (pya.Box, pya.Edge)):
            return m.contains(point)
        return m.inside(point)
    pins = [a.label for a in inspection.pins.get((layer, net), ()) if any(includes(m, a.point) for m in markers)]
    return net, pins[0] if len(pins) == 1 and pins[0] in inspection.terminals else ""


def _drc(inspection, path, *, mask=False):
    ed = inspection.ed
    occurrences = {ed.top.name: [Occurrence("", pya.ICplxTrans(), {}, {})]} if mask else inspection.occurrences
    db = pya.ReportDatabase("DRC")
    db.load(path)
    formulas = deck_rules.expressions(db, inspection.report["input_sha256"])
    categories, cells = {}, {}
    for number, item in enumerate(db.each_item()):
        key, cell_id = item.category_id(), item.cell_id()
        if key not in categories:
            category = db.category_by_id(key)
            name = category.name()
            rule, _, explanation = name.partition(":")
            categories[key] = rule, explanation.strip(), category.description, formulas.get(deck_rules.key(name), "")
        rule, explanation, description, formula = categories[key]
        if cell_id not in cells:
            cell = db.cell_by_id(cell_id).name()
            cells[cell_id] = cell, occurrences[cell] if cell in occurrences else _uses(ed, cell)
        cell, uses = cells[cell_id]
        objects, extra, measure = [], [], None
        for value in item.each_value():
            objects.extend(_geometry(value))
            if value.is_edge_pair():
                measure = value.edge_pair().distance()
                extra.append(f"{measure:g} µm")
            elif value.is_string():
                extra.append(value.string())
        text = " · ".join(filter(None, [explanation, description, *extra]))
        if not uses:
            yield Finding(rule, text, cell, pya.Box(), text=explanation, measure=measure,
                          items=frozenset((number,)), formula=formula)
        for occ in uses:
            markers = tuple(occ.transform * obj.to_itype(ed.dbu) for obj in objects)
            box = pya.Box()
            for obj in markers:
                box += obj if isinstance(obj, pya.Box) else obj.bbox()
            net, terminal = ("", "") if mask else _owner(inspection, rule, markers)
            yield Finding(rule, text, occ.prefix + cell, box, net, terminal, markers=markers,
                          text=explanation, measure=measure, items=frozenset((number,)), formula=formula)


def _name(item):
    if item is None:
        return ""
    return item.name() if callable(item.name) else item.name


def _display(item):
    if item is not None and hasattr(item, "expanded_name"):
        return item.expanded_name()
    return _name(item) or "—"


def _lvs_location(ed, db, kind, layout, ref, occ):
    net = terminal = instance = ""
    box = pya.Box()
    ref_name = _name(ref)
    if kind in ("NET", "PIN"):
        # A reported short (e.g. GND,Y) is not uniquely assignable.
        local = _unique(ref_name, occ.nets)
        if local and (layout is None or not _name(layout) or _unique(_name(layout), occ.nets) == local):
            net = occ.nets[local]
            port = occ.prefix + "port." + local
            if kind == "PIN" and port in schematic.terminal_map(ed.project):
                terminal = port
        if kind == "NET" and layout:
            for layer in db.layer_indexes():
                part = db.polygons_of_net(layout, layer, True).bbox()
                if not part.empty():
                    box += occ.transform * part.to_dtype(db.internal_layout().dbu).to_itype(ed.dbu)
        if box.empty() and net and not getattr(ed, "dirty", False):
            for a in ed.base.anchors:
                if a.net == net and a.label.startswith(occ.prefix) and (not terminal or a.label == terminal):
                    box += a.point
    elif kind in ("DEVICE", "BLOCK"):
        group = "devices" if kind == "DEVICE" else "blocks"
        local = _unique(ref_name, (d["name"] for d in occ.project.get(group, [])))
        if local:
            instance = occ.prefix + local
            try:
                for part in probe._instances(ed.top, ed.project, instance):
                    box += part
            except ValueError:
                pass  # A duplicated or removed device. The explanation names it.
        if layout is not None and kind == "DEVICE":
            box += occ.transform * layout.trans.disp.to_p().to_itype(ed.dbu)
    return box, net, terminal, instance


def _lvs(ed, db, occurrences):
    xref = db.xref()
    kinds = (("NET", xref.each_net_pair), ("PIN", xref.each_pin_pair),
             ("DEVICE", xref.each_device_pair), ("BLOCK", xref.each_subcircuit_pair))
    for cp in xref.each_circuit_pair():
        cell = _name(cp.first()) or _name(cp.second())
        name = _unique(cell, occurrences)
        found = False
        for kind, pairs in kinds:
            for pair in pairs(cp):
                if pair.status() == pya.NetlistCrossReference.Match:
                    continue
                found = True
                layout, ref = pair.first(), pair.second()
                code = "LVS." + kind
                detail = f"{pair.status()} · layout {_display(layout)} · reference {_display(ref)}"
                if not name:
                    yield Finding(code, detail, cell, pya.Box())
                for occ in occurrences.get(name, ()):
                    yield Finding(code, detail, occ.prefix + name, *_lvs_location(ed, db, kind, layout, ref, occ))
        if not found and cp.status() != pya.NetlistCrossReference.Match:
            if not name:
                yield Finding("LVS.CIRCUIT", str(cp.status()), cell, pya.Box())
            for occ in occurrences.get(name, []):
                box = occ.transform * ed.top.layout().cell(name).bbox()
                yield Finding("LVS.CIRCUIT", str(cp.status()), occ.prefix + name, box)


def _bound_shapes(top, pair):
    index = top.layout().find_layer(*pair)
    shapes = defaultdict(list)
    if index is not None:
        for shape in top.shapes(index).each():
            uid = shape.property(schematic._ID)
            if uid is not None:
                shapes[uid].append(shape)
    return shapes


def _missing_ports(ed, report):
    # The strict deck can reject a missing label with an entirely matched
    # object xref. Only the top header declares ports, never device nodes.
    path = Path(report["directory"]) / "layout.extracted"
    if str(path) not in report["report_sha256"]:
        return
    try:
        circuits = schematic_spice._circuits(path.read_text(encoding="utf-8"))
    except (ValueError, IndexError):
        return  # Keep the original diagnostic for malformed extraction.
    if ed.top.name not in circuits:
        return
    extracted = {n.casefold() for n in circuits[ed.top.name][0]}
    missing = [p for p in ed.project["ports"] if p["net"].casefold() not in extracted]
    if not missing:
        return
    all_pads = _bound_shapes(ed.top, schematic._M1)
    all_labels = _bound_shapes(ed.top, schematic._PIN)
    used = {n for group in ("devices", "blocks") for d in ed.project.get(group, ()) for n in d["pins"].values()}
    for port in missing:
        net = port["net"]
        uid = schematic._uid(port["name"], "port")
        pads, labels = all_pads[uid], all_labels[uid]
        # An unused, intact pin may legitimately be omitted by extraction.
        valid_label = len(labels) == 1 and labels[0].is_text() and schematic_spice.same_name(labels[0].text_string, net)
        if net not in used and len(pads) == 1 and valid_label:
            continue
        detail = f"{net} missing from extracted .SUBCKT {ed.top.name} · expected by Xschem"
        box = pya.Box()
        if len(pads) == 1 and (pads[0].is_box() or (pads[0].is_polygon() and pads[0].polygon.is_box())):
            box = pads[0].bbox()
            detail += " · candidate: bound port pad"
        elif not pads and valid_label:
            point = labels[0].text.trans.disp.to_p()
            box = pya.Box(point, point)
            detail += " · missing pad · candidate: bound port label"
        else:
            detail += " · no unique rectangular port pad with the schematic ID"
        if report["port_error"]:
            detail += " · " + report["port_error"]
        # Do not paint by name or use stale anchors from before label removal.
        yield Finding("LVS.PORTS", detail, ed.top.name, box, terminal="port." + net)


class _Inspection:
    """One opening of Findings. The official rows and their explanations read the same database."""

    def __init__(self, ed, report):
        self.ed, self.report = ed, report

    @cached_property
    def occurrences(self):
        return _occurrences(self.ed)

    @cached_property
    def pins(self):
        pins = defaultdict(list)
        for a in self.ed.base.anchors:
            if a.label != "wire":
                pins[a.layer, a.net].append(a)
        return pins

    @cached_property
    def terminals(self):
        return schematic.terminal_map(self.ed.project) if self.ed.project else {}

    @cached_property
    def database(self):
        db = pya.LayoutVsSchematic()
        db.read(self.report["lvs_report"])
        return db


def findings(ed, report, inspection=None):
    inspection = inspection or _Inspection(ed, report)
    if report["drc_count"] is not None:  # None: DRC did not run.
        yield from _drc(inspection, report["drc_report"])
    if report["lvs_match"] is not False:  # None: LVS did not run.
        return
    # The sheet of a chip is no Penguin project, so its pins have no shapes to look up.
    ports = [] if _of_chip(report) else list(_missing_ports(ed, report))
    yield from ports
    if report.get("port_error"):
        if not ports:
            yield Finding("LVS.PORTS", report["port_error"], ed.top.name, pya.Box())
    else:
        rows = list(_lvs(ed, inspection.database, inspection.occurrences))
        yield from rows
        if not rows and not ports:
            yield Finding("LVS", "No object mapping · inspect LVS list", ed.top.name, pya.Box())


def mask_findings(ed, report):
    """The generated layers are flat and use the coordinates of the top cell."""
    where = say("製造用の層", "mask layers")
    for finding in _drc(_Inspection(ed, report), report["submission"]["mask_report"], mask=True):
        yield finding._replace(where=f"{where} · {finding.where}")


def _of_chip(report):
    return bool(report.get("submission", {}).get("schematic"))


def _connections(ed, report, official, inspection):
    if _of_chip(report):
        return [explain_submission.chip_mismatch(ed.top.name, official, report)]
    found, reason = explain.connections(ed.top, ed.project, inspection.database, inspection.occurrences)
    if not found:
        first = next((f.detail for f in official if f.code.startswith("LVS")), "")
        found = [explain.unknown(reason, first)]
    return found


def problems(ed, report, official, inspection=None):
    """What to repair, most fundamental first.

    The verdict stays official. A failure in here must not hide a violation.
    """
    connections, rules = [], []
    if report["lvs_match"] is False:
        try:
            connections = _connections(ed, report, official, inspection or _Inspection(ed, report))
        except Exception as exc:
            traceback.print_exc()
            connections = [explain.unknown(str(exc), "")]
    if report["drc_count"]:
        try:
            rules = list(explain.rules(f for f in official if not f.code.startswith("LVS")))
        except Exception:
            traceback.print_exc()
        rules = rules or [explain.unexplained_rules(report["drc_count"])]
    return connections, rules


def _mask_problems(official):
    """A failure in here must not hide a violation either."""
    if not official:
        return []
    try:
        return list(explain.rules(official, explain_submission.mask_rule, explain_submission.mask_brief))
    except Exception:
        traceback.print_exc()
        return [explain.unexplained_rules(len(official))]


def _verdict(report, connections):
    """One sentence from the official counts alone. Explanations only add detail."""
    if report["lvs_match"] and report["drc_count"] == 0:
        return say("回路図と一致しています。設計規則の違反もありません。",
                   "The layout matches the schematic and has no design rule violations.")
    known = sum(p.kind != "unknown" for p in connections)
    if report["lvs_match"] is None:
        first = say("回路図とは比べていません", "The layout was not compared with the schematic")
    elif report["lvs_match"]:
        first = say("回路図とは一致しています", "The layout matches the schematic")
    elif known:
        first = say(f"回路図と一致していません(直すところが {known} つあります)",
                    f"The layout does not match the schematic ({known} to repair)")
    else:
        first = say("回路図と一致していません(原因は特定できていません)",
                    "The layout does not match the schematic (cause unknown)")
    count = report["drc_count"]
    second = (say("設計規則は調べていません", "design rules were not checked") if count is None
              else say(f"設計規則の違反が {count} か所あります", f"{count} design rule violations") if count
              else say("設計規則の違反はありません", "no design rule violations"))
    return first + say("。", " · ") + second + say("。", "")


def _rows(rows, official):
    """What the headline counts. A failed check never shows as nothing, whatever the list explains."""
    if any(p.kind == "rule" and not p.places for p in rows):
        return official  # The list could not tell the places apart.
    return max(1, len(rows)) if official else 0


def headline(report, connections, rules, masks, running=()):
    """The heads of both tables. Counts only, one for each row. A check that runs now has no verdict yet.

    The bottom line shows the official number, so the head names it too where the rows differ from it.
    """
    left, right = [], []
    extra = report.get("submission")
    if extra and (bad := sum(not c["ok"] for c in extra["checks"])):
        left.append(("✕", say("名前と大きさ", "Names and sizes"), bad))
    lvs = report["lvs_match"]
    left.append(("", "LVS " + say("検証中", "running"), 0) if "LVS" in running
                else ("△", "LVS " + say("未実行", "not run"), 0) if lvs is None
                else ("✓", "LVS", 0) if lvs else ("✕", "LVS", max(1, len(connections))))

    def deck(name, rows, official):
        if name in running:
            return right.append(("", f"{name} " + say("検証中", "running"), 0))
        if official is None:
            return right.append(("△", f"{name} " + say("未実行", "not run"), 0))
        shown = _rows(rows, official)
        right.append(("✕" if official else "✓", name, shown if shown == official else
                      say(f"{shown}（公式 {official}）", f"{shown} (deck {official})")))

    deck("DRC", rules, report["drc_count"])
    if extra:
        deck("MDP", masks, extra["mask_count"])
    colors = {"✓": ' style="color:#2f9e63"', "△": ' style="color:#d98a00"', "✕": ' style="color:#e5484d"', "": ""}
    return ['<span style="font-size:15pt">' + " &nbsp; ".join(
        f'<span{colors[mark]}><b>{f"{mark} " if mark else ""}{escape(name)}{f" {count}" if count else ""}</b></span>'
        for mark, name, count in parts) + "</span>" for parts in (left, right)]


def _rule_cells(problem):
    """Rule, text and formula of every official rule behind a row. None of them is left out."""
    if not problem.places:
        return "", "", ""
    first = problem.places[0]
    rules = list(dict.fromkeys((f.code, f.text, f.formula) for f in (first, *first.also)))
    return [" / ".join(dict.fromkeys(filter(None, texts))) for texts in zip(*rules)]


class _Table:
    """The rows of one check below its verdict. Without rows only the verdict stays."""

    def __init__(self, window, columns):
        self.window = window
        self.rows, self.items = None, []  # The texts on display, and the item of each one.
        self.panel = pya.QWidget()
        col = pya.QVBoxLayout(self.panel)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(3)
        self.head = pya.QLabel()
        self.head.alignment = pya.Qt.AlignTop
        col.addWidget(self.head)
        self.tree = tree = pya.QTreeWidget()
        tree.columnCount = len(columns)
        tree.setHeaderLabels([name for name, _ in columns])
        for k, (_, width) in enumerate(columns):
            tree.setColumnWidth(k, width)
        tree.uniformRowHeights = True
        tree.allColumnsShowFocus = True
        tree.expandsOnDoubleClick = False  # The click already does it.
        tree.setMinimumHeight(60)
        tree.currentItemChanged += lambda *_: window._chosen(self)
        # The row is already current: show it again after Esc.
        tree.itemClicked += lambda *_: window._clicked(self)
        col.addWidget(tree, 1)

    def clear(self):
        self.rows, self.items = None, []
        self.tree.clear()
        self.tree.setSortingEnabled(False)
        # No column is sorted at first. The most fundamental problem comes first.
        self.tree.header.setSortIndicator(-1, pya.Qt.AscendingOrder)
        self.head.text = ""

    def title(self, text):
        """The verdict. A check that passed leaves its place to the other one."""
        if self.head.text != text:
            self.head.text = text
        width = 16777215 if self.rows else self.head.sizeHint().width + 12
        if self.panel.maximumWidth != width:
            self.panel.setMaximumWidth(width)

    def fill(self, lists, many, cells):
        """Rows of one kind stand together. More than a few get a row above them that folds them.

        Rows that are the same as before stay as they are, with the choice, the order and the folding.
        """
        first, kinds = len(self.window.entries), []
        for parts in lists:
            of_kind = defaultdict(list)
            for part in parts:
                of_kind[explain.group(part)].append(part)
            kinds.extend(of_kind.items())
        rows = [(name, [cells(part) for part in members]) for name, members in kinds]
        if rows != self.rows:
            self.clear()
            for name, members in rows:
                above = self._add(None, [f"{name}  {len(members)}"], -1) if len(members) > _FEW else None
                self.items.extend(self._add(above, texts, -1) for texts in members)
                if above is not None:
                    above.setExpanded(not (many and len(members) > _LONG))
            self.rows = rows
        for k, item in enumerate(self.items):
            item.setData(0, int(pya.Qt.UserRole), first + k)
        self.window.nodes.extend(self.items)
        self.window.entries.extend(part for _, members in kinds for part in members)
        self.tree.setSortingEnabled(True)
        self.tree.rootIsDecorated = any(self.tree.topLevelItem(k).childCount() for k in range(self.tree.topLevelItemCount))
        self.tree.setVisible(any(lists))

    def _add(self, above, texts, index):
        # The deck pads its lines. The tip shows them as they are.
        item = pya.QTreeWidgetItem(above if above is not None else self.tree, [" ".join(t.split()) for t in texts])
        for k, text in enumerate(texts):
            item.setToolTip(k, text)
        item.setData(0, int(pya.Qt.UserRole), index)
        return item

    def current(self):
        item = self.tree.currentItem
        return -1 if item is None else item.data(0, int(pya.Qt.UserRole))


class _Escape(pya.QObject):
    """Esc on the canvas or in a list ends the marks of the selected row."""

    def __init__(self, dialog):
        super().__init__()
        self.dialog, self.canvas = dialog, None

    def watch(self, canvas):
        """The canvas of another tab replaces the one before."""
        old = self.canvas
        if canvas is not None and (old is None or old._destroyed() or old != canvas):
            if old is not None and not old._destroyed():
                old.removeEventFilter(self)
            canvas.installEventFilter(self)
            self.canvas = canvas

    def eventFilter(self, obj, event):
        try:
            kind = event.type()
            if (kind not in (pya.QEvent.ShortcutOverride, pya.QEvent.KeyPress)
                    or event.key() != int(pya.Qt.Key_Escape) or not self.dialog.marked):
                return False
            self.dialog.unmark()
            if all(obj != table.tree for table in self.dialog.tables):
                return False  # Keep native cancellation.
            event.accept()
            return True
        except Exception as exc:
            pya.Logger.warn(f"Result marks key unavailable · {exc}")
            return False


_FEW = 3  # Rows of one kind that need no row above them.
_MANY, _LONG = 40, 10  # A list of this many rows starts with its long kinds folded.


class Dialog:
    """The verification result: one short row for each problem. Its marks appear in the layout."""
    def __init__(self, dock):
        self.dock = dock
        self.ed = self.report = None
        self.entries, self.chosen = [], -1
        self.marked, self.filling = None, False
        # Below the canvas, so the list never covers the marked place.
        self.dialog = pya.QDockWidget(say("検証結果", "Verification result"), dock.window)
        self.dialog.objectName = "penguin_results"
        self.dialog.setAllowedAreas(pya.Qt.BottomDockWidgetArea | pya.Qt.TopDockWidgetArea)
        self.body = body = pya.QWidget()
        col = pya.QVBoxLayout(body)
        col.setContentsMargins(8, 6, 8, 6)
        col.setSpacing(5)
        self.summary = pya.QLabel()
        self.summary.wordWrap = True
        col.addWidget(self.summary)
        self.split = split = pya.QSplitter(pya.Qt.Horizontal)
        problem, place = (say("内容", "Problem"), 210), (say("座標 (µm)", "Position (µm)"), 110)
        self.lvs = _Table(self, (problem, (say("対象", "Objects"), 170), place))
        self.drc = _Table(self, (problem, (say("規則", "Rule"), 120), (say("デッキの説明", "Deck text"), 180),
                                 (say("論理式", "Expression"), 220), place))
        self.tables = self.lvs, self.drc
        self.escape = _Escape(self)
        for table in self.tables:
            table.tree.installEventFilter(self.escape)
            split.addWidget(table.panel)
        self.about = pya.QTextBrowser()
        split.addWidget(self.about)
        for k in range(3):
            split.setStretchFactor(k, 1)
        split.setSizes([520, 880, 500])
        col.addWidget(split, 1)
        row = pya.QHBoxLayout()
        self.more = pya.QPushButton(say("詳しく", "Details"))
        self.more.checkable = True
        self.more.toggled += lambda *_: self._switch()
        row.addWidget(self.more)
        self.official = pya.QPushButton(say("公式の結果", "Official result"))
        self.official.checkable = True
        self.official.toggled += lambda *_: self._switch()
        row.addWidget(self.official)
        self.fix = self._button(row, say("元の位置に作り直す", "Rebuild in place"), self.rebuild)
        self.local = pya.QPushButton(say("いまの違反と未配線", "Local issues"))
        self.local.toolTip = say("公式の検証を待たずに、編集のたびに調べた結果です。",
                                 "What the checks after each edit found, without the official decks.")
        self.local.checkable = True
        self.local.toggled += lambda *_: self._switch()
        row.addWidget(self.local)
        row.addStretch()
        self.again = self._button(row, say("もう一度検証", "Verify again"), dock.restart_verify)
        col.addLayout(row)
        self.panel = pya.QWidget()
        inner = pya.QVBoxLayout(self.panel)
        inner.setContentsMargins(0, 0, 0, 0)
        self.search = pya.QLineEdit()
        self.search.placeholderText = say("規則・セル・ネット・素子で絞り込む", "Filter by rule, cell, net or device")
        self.search.textChanged += lambda *_: self.filter()
        line = pya.QHBoxLayout()
        line.addWidget(self.search, 1)
        inner.addLayout(line)
        self.items = pya.QListWidget()
        # The list scrolls. It must not make the main window taller.
        self.items.setMinimumHeight(60)
        self.items.itemClicked += lambda *_: dock.call(self.locate)
        inner.addWidget(self.items, 1)
        self.detail = pya.QLabel()
        self.detail.wordWrap = True
        inner.addWidget(self.detail)
        self.button = pya.QPushButton(say("この行の場所を見る", "Locate this row"))
        self.button.clicked += lambda *_: dock.call(self.locate)
        line.addWidget(self.button)
        col.addWidget(self.panel, 1)
        dock.issues.setMinimumHeight(60)
        col.addWidget(dock.issues, 1)
        self.dialog.setWidget(body)
        self.dialog.setMinimumHeight(170)
        self._switch()
        dock.window.addDockWidget(pya.Qt.BottomDockWidgetArea, self.dialog)
        self.dialog.hide()

    def _switch(self):
        """Sentences, the official report and the local list appear only on request.

        Without an official result the local list is all there is.
        """
        reported = self.report is not None
        local = not reported or self.local.checked
        more = not local and self.more.checked
        official = more and self.official.checked
        self.local.setVisible(reported)
        self.again.setVisible(reported)
        self.more.setVisible(not local)
        self.fix.setVisible(not local and self._fixable())
        self.summary.setVisible(more or not reported)
        self.official.setVisible(more)
        self.about.setVisible(more)
        self.panel.setVisible(official)
        self.split.setVisible(not local and not official)
        self.dock.issues.setVisible(local)

    def _button(self, row, text, action):
        button = pya.QPushButton(text)
        button.autoDefault = False
        button.clicked += lambda *_: self.dock.call(action)
        row.addWidget(button)
        return button

    def _check(self):
        try:
            self._require_current()
        except (ValueError, RuntimeError, OSError) as exc:
            # A detached dialog may still have an old report. Never
            # discard a newer result while refusing that stale action.
            if (self.report is not None and self.dock.report is self.report
                    and self.dock.ed is self.ed and self.dock.owner is self.ed):
                self.dock.invalidate_report("Report changed · rerun verification")
            self.clear()
            if isinstance(exc, OSError):
                raise ValueError("Verification file unavailable. Rerun verification") from exc
            raise

    def _require_current(self):
        ed, report = self.ed, self.report
        if (self.dock.require() is not ed or not report or self.dock.report is not report
                or self.dock.owner is not ed or not verify.same_source(ed.project, report)):
            raise ValueError("Run DRC and LVS for this layout and reopen Findings")
        self.dock.still(ed, report)
        if verify.revision(ed.top) != report["layout_sha256"] or not submission.current_for(ed, report):
            raise ValueError("Layout changed. Rerun verification")
        for path, digest in {**report["input_sha256"], **report["report_sha256"]}.items():
            if verify.digest(path) != digest:
                raise ValueError("Verification inputs or reports changed. Rerun verification")

    def clear(self, *, hide=True):
        """Forget the report. A list that stays open shows what the editor knows by itself."""
        self.unmark()
        if hide:
            self.dialog.hide()
        self.ed = self.report = None
        self.results = []
        self.rows = []
        self.entries = []
        self.nodes = []  # The tree item of each entry.
        self.chosen = -1
        self.items.clear()
        self.filling = True  # Clearing a table is no choice of the user.
        try:
            for table in self.tables:
                table.clear()
        finally:
            self.filling = False
        self.about.clear()
        self.summary.text = ""
        self.detail.text = ""
        self.button.enabled = False
        if not hide:
            self._switch()
            self.count_local()

    def open(self, *, again=False):
        """``again`` puts a new report into the open list. What both have in common stays as it is."""
        if self.dock.ed is None or not again:
            self.clear(hide=self.dock.ed is None)
            self.local.checked = False
        self.ed = self.dock.require()
        self.report = self.dock.report
        self._switch()
        if self.report is None:
            return self._open_local()
        self._check()
        inspection = _Inspection(self.ed, self.report)
        self.drawn = list(findings(self.ed, self.report, inspection))
        self.masks = list(mask_findings(self.ed, self.report)) if "submission" in self.report else []
        self.results = self.drawn + self.masks
        state = verify.signoff.summary(self.report)
        self.counts = f"{self.ed.top.name} · {verify.headline(self.report)}"
        if "submission" in self.report:
            self.counts = self.ed.top.name + " · " + explain_submission.headline(self.report).format(
                self.report["drc_count"], state)
        self.detail.text = (say("行を選ぶと、ここに詳しい内容が出ます。", "Select a finding to inspect it.") if self.results
                            else say("違反はありません。", "No reported violations."))
        if self.search.text:
            self.search.clear()  # Calls filter() through textChanged.
        else:
            self.filter()
        self._explain(inspection)
        self.dialog.show()
        self.dialog.raise_()

    def _open_local(self):
        self.dialog.show()
        self.count_local()
        self.dialog.raise_()

    def count_local(self):
        """The violations and open connections of the design on display. The list follows each edit."""
        ed, listed = self.dock.ed, self.dock.listed
        if self.report is not None or self.dialog.isHidden():
            return
        if ed is None:
            return self.dialog.hide()
        loose = sum(v.rule == unconnected.RULE for v in listed)
        opens = sum(v.rule == "OPEN" for v in ed.issues)
        faults, others = len(ed.issues) - opens, len(listed) - len(ed.issues) - loose
        self.dialog.windowTitle = say("いまの違反と未配線", "Local issues") + " · " + ed.top.name
        self.summary.text = " · ".join(filter(None, (
            say(f"違反 {faults}", f"{faults} violations"), say(f"未配線 {opens}", f"{opens} open nets"),
            loose and say(f"つながっていない図形 {loose}", f"{loose} unconnected"),
            others and say(f"回路図と違う素子 {others}", f"{others} devices unlike the schematic"),
            say("公式の DRC と LVS はまだです", "before the official DRC and LVS"))))

    def _explain(self, inspection):
        connections, rules = problems(self.ed, self.report, self.drawn, inspection)
        extra = self.report.get("submission")
        basics = list(explain_submission.basics(extra)) if extra else []
        masks = _mask_problems(self.masks)
        self.filling = True
        self.entries, self.nodes = [], []
        try:
            lists = [[part for problem in problems for part in explain.split(problem)]
                     for problems in (basics, connections, rules, masks)]
            many = sum(map(len, lists)) > _MANY
            # Opening on its own selects nothing: the view must not move under the pointer.
            self.lvs.fill(lists[:2], many, lambda p: (explain.row(p), explain.target(p), self._position(p)))
            self.drc.fill(lists[2:], many, lambda p: (explain.row(p), *_rule_cells(p), self._position(p)))
        finally:
            self.filling = False
        self.parts = lists[1:]
        self.heads()
        self.chosen = next((k for table in self.tables if (k := table.current()) >= 0), -1)
        if self.chosen < 0:
            self.unmark()
        text = _verdict(self.report, lists[1])
        if extra:
            warnings = sum(f.code.startswith("WAR") for f in self.masks)
            _, text = explain_submission.verdict(self.report, submission.passed(self.report), warnings)
        self.drc.head.toolTip = self._counted(lists).strip()
        self.dialog.windowTitle = say("検証結果", "Verification result") + " · " + self.ed.top.name
        self.summary.text = text + "\n" + self.counts + self._counted(lists)
        self.describe()

    def heads(self):
        """Above each table how its check ended, or that it runs."""
        if self.report is None:
            return
        job = self.dock.jobs.get(self.ed)
        for table, text in zip(self.tables, headline(self.report, *self.parts, job.checks if job else ())):
            table.title(text)

    def _position(self, problem):
        """The middle of the place. Something that is gone has the place where it was."""
        box = next((p.box for p in problem.places[:1] if not p.box.empty()), problem.box)
        if box.empty() and problem.fix:
            try:
                box = rebuild.outline(self.ed, problem.fix)
            except (ValueError, RuntimeError):
                return ""
        if box.empty():
            return ""
        center = box.center().to_dtype(self.ed.dbu)
        return f"{dimension.number(center.x)}, {dimension.number(center.y)}"

    def _clicked(self, table):
        item = table.tree.currentItem
        if item is not None and item.childCount():
            item.setExpanded(not item.isExpanded())
        elif not self.marked:
            self.dock.call(self.show)

    def _counted(self, lists):
        """Say why the list and the official count differ."""
        shown, count = len(lists[2]), self.report["drc_count"]
        if not count or shown == count or any(not p.places for p in lists[2]):
            return ""
        return "\n" + say(f"公式 DRC の件数は {count}、この一覧では {shown} 行です。公式は同じ場所を別の規則でも数え、"
                          "何度も使うセルの中は 1 回だけ数えます。",
                          f"The official DRC counts {count}, this list has {shown} rows. The deck counts one place under "
                          "several rules, and a cell used many times only once.")

    def _problem(self):
        return self.entries[self.chosen] if 0 <= self.chosen < len(self.entries) else None

    def _fixable(self):
        problem = self._problem()
        return problem is not None and bool(problem.fix)

    def _enable(self):
        self.fix.setVisible(self._fixable() and not self.local.checked)

    def _chosen(self, table):
        """A click or an arrow key. Shows the row in the layout at once."""
        if self.filling:
            return
        self.filling = True
        try:
            for other in self.tables:
                if other is not table:
                    other.tree.setCurrentItem(None)  # One row in both tables.
        finally:
            self.filling = False
        self.chosen = table.current()
        self.unmark()
        self.describe()
        if self._problem() is not None:
            self.dock.call(self.show)

    def unmark(self, *_):
        """Forget the marks of the row, e.g. because the layout has changed below them."""
        view, self.marked = self.marked, None
        if view is not None:
            if not view._destroyed():
                view.on_geometry_changed -= self.unmark
            self.dock.clear(self.dock.focus)

    def describe(self):
        problem = self._problem()
        if problem is None:
            self.about.html = "<p>" + escape(say("行を選ぶと、ここに説明が出ます。", "Select a row for its explanation.")
                                             if self.entries else
                                             say("直すところはありません。", "Nothing to repair.")) + "</p>"
            self._enable()
            return
        html = [f"<h3>{escape(problem.title)}</h3>"]
        if problem.legend:
            html.append("<p>" + " &nbsp; ".join(
                f'<span style="color:#{color:06x}">■</span> {escape(text)}' for color, text in problem.legend) + "</p>")
        # The repair comes early. The window is low and a list of pins can be long.
        details = [f"<p>{escape(text)}</p>" for text in problem.body]
        html.extend(details[:1])
        html.append(f"<p><b>{escape(say('直し方', 'How to repair it'))}</b><br>{escape(problem.repair)}</p>")
        html.extend(details[1:])
        if problem.places:
            spot = problem.places[0]
            facts = [explain.row(problem)]
            if not spot.box.empty():
                center = spot.box.center().to_dtype(self.ed.dbu)
                facts.append(f"({center.x:g}, {center.y:g}) µm")
            if spot.net:
                facts.append(say(f"{spot.net} の配線", f"net {spot.net}"))
            html.append(f"<p>{escape(' · '.join(facts))}</p>")
        if problem.places:
            html.append(f'<p style="color:gray">{escape(say("公式の規則", "Official rule"))}: '
                        f"{escape(spot.code)} · {escape(spot.text)}</p>")
            if spot.also:
                codes = ", ".join(dict.fromkeys(f.code for f in (spot, *spot.also)))
                html.append("<p>" + escape(say(f"公式はこの場所を {len(spot.items)} 件に数えています ({codes})。",
                                               f"The official deck counts this place {len(spot.items)} times ({codes}).")) + "</p>")
        self.about.html = "".join(html)
        self._enable()

    def show(self):
        """Mark the selected problem in the layout and in Xschem."""
        self._check()
        problem = self._problem()
        if problem is None:
            return
        ed, dock = self.ed, self.dock
        self.unmark()
        dock.clear(dock.focus)
        dock.clear(dock.lines)
        dock.passing.clear_frames()  # Only the selected row is marked.
        spot = problem.places[0] if problem.places else problem
        if ed.bridge:
            if spot.terminal:
                ed.bridge.highlight_terminal(spot.terminal)
            elif spot.instance:
                ed.bridge.highlight_instance(spot.instance)
            else:
                ed.bridge.highlight(spot.net)
        if problem.box.empty() and problem.fix:
            box, lost = rebuild.outline(ed, problem.fix), ""
            if box.empty():
                box, lost = rebuild.near(ed, problem.fix), say("、元の場所は不明", ", place unknown")
            problem = problem._replace(box=box, brief=problem.brief + lost)
        result_marks.show(dock, problem, spot)
        self.marked = ed.view
        ed.view.on_geometry_changed += self.unmark
        self.escape.watch(dimension.canvas(ed.view))
        dock.say(explain.row(problem))

    def rebuild(self):
        """Put the selected object back and verify again."""
        self._check()
        problem, dock, ed = self._problem(), self.dock, self.ed
        if problem is None or not problem.fix:
            return
        try:
            label = rebuild.place(ed, problem.fix)
        except ValueError as exc:
            box = getattr(exc, "box", None)
            if box:
                dock.clear(dock.focus)
                dock.mark(dock.focus, box.enlarged(ed.base.grid), explain.RED, 3)
                ed.view.zoom_box(box.to_dtype(ed.dbu).enlarged(10))
            raise
        dock.invalidate_report("Layout changed · full verification pending")
        done = say(f"{label} を元の位置に作り直しました。取り消し(⌘Z または Ctrl+Z)で戻せます。",
                   f"{label} is back in place. Undo with ⌘Z or Ctrl+Z.")
        if ed in dock.verify_folders and not dock.restore.worker:
            if dock.job and dock.other_half:  # The list is open during a run. This edit ends both halves.
                dock.verify_kinds[ed] = verify.Job
            dock.restart_verify()
            done += say("もう一度検証しています。", " Verifying again.")
        dock.say(done)

    def filter(self):
        self.items.clear()
        self.rows = []
        query, labels = self.search.text.strip().casefold(), []
        for row in self.results:
            target = row.terminal or row.instance or row.net
            position = ""
            if not row.box.empty():
                center = row.box.center().to_dtype(self.ed.dbu)
                position = f"({center.x:g}, {center.y:g}) µm"
            text = "   ".join(filter(None, [row.code, row.where, target, position, row.detail]))
            if not query or query in text.casefold():
                self.rows.append(row)
                labels.append(text)
        self.items.addItems(labels)
        self.button.enabled = bool(self.rows)
        if self.rows:
            self.items.currentRow = 0

    def locate(self):
        self._check()
        index = self.items.currentRow
        if index < 0:
            return
        row = self.rows[index]
        ed, dock = self.ed, self.dock
        self.unmark()
        dock.clear(dock.focus)
        if row.code == "LVS.PORTS":
            dock.clear(dock.lines)
        else:
            dock.paint(row.net)
        if row.net:
            dock.net.currentText = row.net
        if ed.bridge:
            if row.terminal:
                ed.bridge.highlight_terminal(row.terminal)
            elif row.instance:
                ed.bridge.highlight_instance(row.instance)
            else:
                ed.bridge.highlight(row.net)
        self.detail.text = row.detail
        if not row.box.empty():
            for shape in row.markers or (row.box.enlarged(ed.base.grid),):
                dock.mark(dock.focus, shape, 0xFF495B, 3)
            ed.view.zoom_box(row.box.to_dtype(ed.dbu).enlarged(6))
        else:
            self.detail.text += say(" · 場所を 1 つに決められません。「公式の結果」で確かめてください。",
                                    " · No unambiguous location. Open the full report.")
        dock.say(row.code + " · " + self.detail.text)
