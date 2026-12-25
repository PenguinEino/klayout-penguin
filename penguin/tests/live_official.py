# SPDX-License-Identifier: GPL-3.0-or-later
"""Random drawings and edits, judged by the dock and by the official DRC deck.

Every result is copied to its own place in one GDS file, so that one run of the
unmodified deck judges all of them. The drawings go through the calls that the
native tools make at each click, the edits through native transactions.
"""
from collections import Counter, defaultdict
import json
import random
import subprocess
from pathlib import Path
import sys

import pya
from penguin import editor, passing, schematic, stock_preview, twisted, ui, verify
from penguin.physical import Physical
from penguin.tr1um import JUDGED_AS, TR1UM

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1] / "xschem")]
import examples
import plain_circuits as plain
from submission_fixture import DECKS

B, P = pya.Box, pya.Point
window, panel, app = pya.MainWindow.instance(), ui.panel, pya.QApplication
PITCH = 400000  # From one copy to the next, in DBU. Far more than any rule reaches.
COLUMNS = 32
# Distances that the rules of the drawn layers use, in DBU.
STEPS = (0, 400, 800, 1000, 1200, 1400, 1500, 1800, 2000, 2800, 3000, 4000, 5000, 7000, 10000, 12000)
SIZES = {"M1": (1800, 2600, 3400, 12000), "M2": (3000, 3400, 5000, 12000), "GC": (1000, 1400, 2600), "V1": (1400,),
         "CO": (1000,), "AN": (2600, 3400, 7600), "AP": (2600, 3400, 7600), "WN": (8000, 20000)}
WEIGHTS = {"M1": 10, "M2": 7, "V1": 3, "CO": 3, "GC": 4, "AN": 2, "AP": 2, "WN": 2}
# What each drawn layer keeps its distance from.
NEAR = {"M1": ("M1", "CO", "V1"), "M2": ("M2", "V1", "M1"), "GC": ("GC", "AN", "AP", "CO"),
        "V1": ("M1", "CO", "GC", "M2"), "CO": ("M1", "GC", "AN", "AP", "CO"), "AN": ("AN", "AP", "WN", "GC"),
        "AP": ("AN", "AP", "WN", "GC"), "WN": ("WN", "AN", "AP")}


def settle():
    for _ in range(2):
        app.processEvents()
    panel.tick()


def build(case, root):
    """A finished circuit of bare PCells in a new tab. It breaks no rule."""
    spec = schematic.read(examples.make(root)[case])
    cv = window.create_layout(editor.PROCESS.name, 1)
    layout = cv.layout()
    top = cv.cell = layout.create_cell(spec["cell"])
    schematic.apply(top, spec)
    if case == "hierarchy":
        for child in {c["cell"]: c for c in schematic.children(spec)}.values():
            plain.place(layout.cell(child["cell"]), child)
            plain.finish(layout.cell(child["cell"]), child)
        for i, inst in enumerate(schematic._instances(top, spec).values()):
            inst.trans = pya.Trans(i * 40000, 0)
        for i, port in enumerate(spec["ports"]):
            uid = schematic._uid(port["name"], "port")
            here = [s for li in layout.layer_indexes() for s in top.shapes(li).each() if s.property(schematic._ID) == uid]
            at = next(s.bbox().center() for s in here if not s.is_text())
            for s in here:
                s.transform(pya.Trans(P(-60000, i * 8000) - at))
    else:
        plain.place(top, spec)
        plain.finish(top, spec)
    ed = panel.add_editor(window.current_view(), top, spec) or panel.ed
    ed.view.zoom_fit()
    settle()
    return panel.ed


class Batch:
    """Flat copies of whole layouts. Labels of blocks stay out, only those of the top cell name a net."""

    def __init__(self):
        self.layout = pya.Layout()
        self.layout.dbu = .001
        self.top = self.layout.create_cell("LIVE")
        self.count = 0

    def add(self, source, extra=()):
        n, self.count = self.count, self.count + 1
        move = pya.Trans(n % COLUMNS * PITCH, n // COLUMNS * PITCH)
        for name, spec in TR1UM.layers.items():
            index = source.layout().find_layer(*spec)
            target = self.top.shapes(self.layout.layer(*spec))
            if index is not None:
                target.insert(pya.Region(source.begin_shapes_rec(index)).transformed(move))
            for layer, shape in extra:
                if layer == name:
                    target.insert(shape.transformed(move))
        for spec in TR1UM.labels.values():
            index = source.layout().find_layer(*spec)
            for s in source.shapes(index).each() if index is not None else ():
                if s.is_text():
                    self.top.shapes(self.layout.layer(*spec)).insert(s.text.transformed(move))
        return n

    def physical(self, n):
        """The live rules on the same copy."""
        x, y = n % COLUMNS * PITCH, n // COLUMNS * PITCH
        layout = pya.Layout()
        layout.dbu = .001
        cell = layout.create_cell("ONE")
        for spec in (*TR1UM.layers.values(), *TR1UM.labels.values()):
            target = cell.shapes(layout.layer(*spec))
            for s in self.top.shapes(self.layout.layer(*spec)).each_touching(
                    B(x - PITCH // 2, y - PITCH // 2, x + PITCH // 2 - 1, y + PITCH // 2 - 1)):
                target.insert(s, pya.Trans(-x, -y))
        return Physical(cell, [])

    def twisted(self, n):
        x, y = n % COLUMNS * PITCH, n // COLUMNS * PITCH
        around, found = B(x - PITCH // 2, y - PITCH // 2, x + PITCH // 2 - 1, y + PITCH // 2 - 1), []
        for name, spec in TR1UM.layers.items():
            raw = pya.Region()
            raw.merged_semantics = False
            for s in self.top.shapes(self.layout.layer(*spec)).each_touching(around):
                raw.insert(s.polygon)
            found += [(v.rule, v.box.moved(-x, -y)) for v in twisted.faults(name, raw)]
        return found

    def official(self, folder):
        """{copy: [(rule, box)]}, relative to the copy."""
        gds, report = folder / "live.gds", folder / "live.lyrdb"
        self.layout.write(str(gds))
        with (folder / "drc.log").open("w") as log:
            subprocess.run(["klayout", "-b", "-r", str(DECKS / "run.drc"), "-rd", f"input={gds}", "-rd", "top_cell=LIVE",
                            "-rd", f"report={report}"], env=verify.verifier_env(), check=True, cwd=folder,
                           stdout=log, stderr=subprocess.STDOUT)
        db = pya.ReportDatabase("")
        db.load(str(report))
        found = defaultdict(list)
        for item in db.each_item():
            name = db.category_by_id(item.category_id()).name()
            assert db.cell_by_id(item.cell_id()).name() == "LIVE"
            rule = name if name in JUDGED_AS else name.split(":")[0]
            for value in item.each_value():
                v = next((f() for t, f in ((value.is_polygon, value.polygon), (value.is_edge_pair, value.edge_pair),
                                           (value.is_edge, value.edge), (value.is_box, value.box)) if t()), None)
                if v is None:
                    continue
                box = (v if isinstance(v, pya.DBox) else v.bbox()).to_itype(.001)
                c = box.center()
                i, j = (c.x + PITCH // 2) // PITCH, (c.y + PITCH // 2) // PITCH
                found[j * COLUMNS + i].append((rule, box.moved(-i * PITCH, -j * PITCH)))
        return found


def terminals_joined(state, anchors):
    """The sets of nets that metal joins, found without the extraction of Penguin."""
    r, l2n = state.layers, None
    layout = pya.Layout()
    layout.dbu = .001
    cell = layout.create_cell("NETS")
    an, ap, gc, wn = (r[k] for k in ("AN", "AP", "GC", "WN"))
    parts = {"GC": gc, "CO": r["CO"], "M1": r["M1"], "V1": r["V1"], "M2": r["M2"], "WN": wn, "GP": an & wn, "GN": ap - wn,
             "SDP": (ap & wn) - gc, "SDN": (an - wn) - gc}
    index = {}
    for name, region in parts.items():
        index[name] = layout.layer(len(index) + 1, 0)
        cell.shapes(index[name]).insert(region)
    l2n = pya.LayoutToNetlist(pya.RecursiveShapeIterator(layout, cell, []))
    made = {k: l2n.make_layer(i, k) for k, i in index.items()}
    for region in made.values():
        l2n.connect(region)
    for a, b in (("WN", "GP"), *((k, "CO") for k in ("GP", "GN", "SDP", "SDN", "GC", "M1")), ("M1", "V1"), ("V1", "M2")):
        l2n.connect(made[a], made[b])
    l2n.connect_global(made["GN"], "VSS")
    l2n.extract_netlist()
    roles = {"AN": ("SDN",), "AP": ("SDP",), "NTAP": ("GP",), "PTAP": ("GN",)}
    joined = defaultdict(set)
    for a in anchors:
        for k in roles.get(a.layer, (a.layer,)):
            if k in made:
                net = l2n.probe_net(made[k], a.point)
                if net is not None:
                    joined[net.expanded_name()].add(a.net)
    return {frozenset(v) for v in joined.values() if len(v) > 1}


class Trial:
    def __init__(self, case, kind, what, how, stage, before, copy):
        self.case, self.kind, self.what, self.how, self.stage = case, kind, what, how, stage
        self.before, self.copy = before, copy
        self.refusal, self.listed, self.shorts, self.frames = None, [], set(), []


ELECTRICAL = {"SHORT", "UNKNOWN", "INVALID", "DEVICE", "OPEN", "MISSING"}
WAITING = {"GA.CO", "GC.ANT"}  # A gate without its contact is not finished. The list names it.
LOCAL = {**{code: names for code, names in JUDGED_AS.items() if isinstance(names, tuple)}, "ERR02": ("ERR02",)}


class Mark:
    """An official marker, as passing.fresh compares violations."""
    kind = layer = ""
    nets = ()

    def __init__(self, rule, box):
        self.rule, self.box = rule, box


def near(box, others):
    around = box.enlarged(2000)
    return any(around.touches(o) for o in others)


def judge(trials, official):
    """Differences as (table, rule, trial, detail)."""
    found, joined = [], {t.copy: t.joined for t in trials}
    for t in trials:
        marks = [(r, b) for r, b in official[t.copy] if r in LOCAL]
        new = passing.fresh([Mark(*m) for m in official[t.before] if m[0] in LOCAL], [Mark(*m) for m in marks])
        # A drawing may not make an old violation larger either.
        worse = [m for m in marks if m not in official[t.before] and
                 not any(r == m[0] and m[1].inside(b) for r, b in official[t.before])]
        codes = {c for r, _ in marks for c in LOCAL[r]}
        # The rules themselves, whatever the dock does with them.
        local = defaultdict(list)
        for r, b in t.local:
            local[r].append(b)
        for r in sorted({r for r, b in marks if not any(near(b, local[c]) for c in LOCAL[r])}):
            found.append(("rule missed", r, t, ""))
        for r in sorted(local):
            if r not in ELECTRICAL and r not in codes:
                found.append(("rule false", r, t, ""))
        for r in sorted({r for r, _ in official[t.copy]} - LOCAL.keys()):
            found.append(("not judged", r, t, ""))
        said = {frozenset(n) for n in t.shorts}
        if t.kind == "draw":
            if t.stage:
                rule = t.refusal.rule if t.refusal else "?"
                if rule == "SHORT":
                    if not any(set(t.refusal.nets) & j for j in t.joined):
                        found.append(("draw refused, legal", rule, t, t.refusal.message))
                elif rule in WAITING and rule in {r for r, _ in worse}:
                    found.append(("draw refused, floating gate", rule, t, ""))
                elif t.joined <= joined.get(t.before, set()) and not any(r not in WAITING for r, _ in worse):
                    found.append(("draw refused, legal", rule, t, t.refusal.message if t.refusal else ""))
            else:
                listed = {r for r, _ in t.listed}
                for r in sorted({m.rule for m in new}):
                    kind = "draw passed, listed" if listed & set(LOCAL[r]) else "draw passed, silent"
                    found.append((kind, r, t, ""))
        else:
            if t.stage:
                found.append(("edit refused", t.refusal.rule if t.refusal else "?", t, ""))
                continue
            listed = {r for r, _ in t.listed}
            for r in sorted({m.rule for m in new if not near(m.box, [b for b, rules in t.frames
                                                                      if set(rules) & set(LOCAL[m.rule])])}):
                if r in WAITING and t.open:
                    found.append(("edit, open wire shown", r, t, ""))
                    continue
                kind = "edit unmarked, listed" if listed & set(LOCAL[r]) else "edit unmarked, silent"
                found.append((kind, r, t, ""))
            for box, rules in t.frames:
                for r in rules:
                    if r not in ELECTRICAL and not near(box, [b for o, b in marks if r in LOCAL[o]]):
                        found.append(("edit marked, legal", r, t, str(box)))
                    elif r not in ELECTRICAL and not near(box, [m.box for m in new if r in LOCAL[m.rule]]):
                        found.append(("edit marked, old", r, t, str(box)))
        if not t.stage and said != t.joined:
            # A PMOS outside a well waits for one. Until then the deck takes its drain for a tap.
            waits = any(r == "GA.BG" for r, _ in marks)
            found.append(("short, PMOS without well" if waits else "short differs", "SHORT", t, f"dock {sorted(map(sorted, said))} real {sorted(map(sorted, t.joined))}"))
    return found


class Live:
    """Random work on one circuit. Every trial starts from the same clean layout, unless it is a chain."""

    def __init__(self, ed, case, batch, rng):
        self.ed, self.case, self.batch, self.rng = ed, case, batch, rng
        self.trials = []
        hooks = self.hooks = stock_preview.hooks
        self.refusal = None
        plain_reject = hooks._reject

        def reject(ed, blocked, parent_veto):
            self.refusal = blocked
            return plain_reject(ed, blocked, parent_veto)
        hooks._reject = reject
        self.free = self.regions()
        self.base = batch.add(ed.top)

    def regions(self):
        state = self.ed.base
        return {k: state.layers[k].merged() for k in WEIGHTS}

    def grid(self, v):
        return round(v / 50) * 50

    # Where to draw

    def beside(self, layer):
        """A box at one of the distances of the rules from an edge that is there."""
        rng = self.rng
        others = [k for k in NEAR[layer] if not self.free[k].is_empty()]
        edges = [e for e in self.free[rng.choice(others)].edges().each() if not (e.dx() and e.dy())]
        edge = rng.choice(edges)
        size = rng.choice(SIZES[layer]) + (rng.choice((-50, 50, 400)) if rng.random() < .2 else 0)
        across = size if layer in ("V1", "CO") else max(size, self.grid(rng.uniform(1000, 14000)))
        gap = rng.choice(STEPS) + rng.choice((-50, 0, 0, 50, self.grid(rng.uniform(-600, 600))))
        inside = rng.random() < .3  # Behind the edge: enclosures, overlaps and extensions.
        center, along = edge.bbox().center(), self.grid(rng.uniform(-.5, .5) * (edge.length() + across))
        if rng.random() < .5:
            size, across = across, size
        if layer in ("V1", "CO") and rng.random() < .1:
            across += rng.choice((-50, 50, 1000))
        # The outside of a hull edge is on its left, seen along its direction.
        d = pya.Vector(edge.dx(), edge.dy())
        nx, ny = (-d.y // abs(d.y) if d.y else 0), (d.x // abs(d.x) if d.x else 0)
        if inside:
            nx, ny = -nx, -ny
        near = P(center.x + nx * gap + (along if ny else 0), center.y + ny * gap + (along if nx else 0))
        half = across // 100 * 50
        if nx:
            box = B(near.x, near.y - half, near.x + nx * size, near.y - half + across)
        else:
            box = B(near.x - half, near.y, near.x - half + across, near.y + ny * size)
        return B(*(self.grid(v) for v in (box.left, box.bottom, box.right, box.top)))

    def wire(self, layer):
        rng, width = self.rng, self.rng.choice(SIZES[layer][:3])
        if width % 100:
            width += 50
        start = self.beside(layer).center()
        if rng.random() < .6:
            box = rng.choice([p.bbox() for p in self.free[layer].each()] or [B(start, start)])
            start = P(rng.randint(box.left, box.right), rng.randint(box.bottom, box.top))
        points = [P(self.grid(start.x), self.grid(start.y))]
        for _ in range(rng.randint(1, 3)):
            dx, dy = rng.choice(((1, 0), (0, 1), (-1, 0), (0, -1)) * 3 + ((1, 1), (1, -1), (-1, 1), (-1, -1)))
            n = self.grid(rng.uniform(1000, 14000))
            points.append(points[-1] + pya.Vector(dx * n, dy * n))
        return pya.Path(points, width, width // 2, width // 2)

    # Drawing

    def place(self, before=None):
        """A via, a contact or a cell of the PDK in one click, checked by the guard."""
        rng, ed, top = self.rng, self.ed, self.ed.top
        kind = rng.choice(("Via", "Via", "Contact", "cont_g", "cont_n", "cont_p", "fet_n", "fet_p"))
        near_ = {"Via": "M1", "Contact": "GC", "cont_g": "GC", "cont_n": "AN", "cont_p": "AP", "fet_n": "AN", "fet_p": "AP"}
        if kind in ("Via", "Contact") and rng.random() < .5:
            box = rng.choice([p.bbox() for p in self.free[near_[kind]].each()])
            at = P(rng.randint(box.left, box.right), rng.randint(box.bottom, box.top))
        else:
            at = self.beside(near_[kind]).center()
        at, extra = P(self.grid(at.x), self.grid(at.y)), []
        ed.view.switch_mode("select")
        self.refusal, revision = None, verify.revision(top)
        ed.view.transaction("Create instance" if "_" in kind else "Create path")
        if "_" in kind:
            library = schematic._library()
            cell = top.layout().cell(top.layout().add_pcell_variant(library, library.layout().pcell_id(kind), {}))
            top.insert(pya.CellInstArray(cell.cell_index(), pya.Trans(at - P())))
            for k, spec in TR1UM.layers.items():
                index = top.layout().find_layer(*spec)
                if index is not None:
                    extra += [(k, p.transformed(pya.Trans(at - P()))) for p in pya.Region(cell.begin_shapes_rec(index)).each()]
        else:
            for k, region in ed.base.landing(kind, at).items():
                for p in region.each():
                    top.shapes(top.layout().layer(*editor.LAYERS[k])).insert(p)
                    extra.append((k, p.dup()))
        ed.view.commit()
        stage = "guard" if ed.guard.vetoed else ""
        assert bool(stage) == (verify.revision(top) == revision)
        if stage:
            self.refusal = ed.last_fault
        return self.finish("draw", "place " + kind, str(at), stage, extra if stage else (), before)

    def draw(self, before=None):
        rng = self.rng
        layer = rng.choices(list(WEIGHTS), WEIGHTS.values())[0]
        tool = "path" if layer in ("M1", "M2", "GC") and rng.random() < .5 else "box"
        return self.perform(tool, layer, self.wire(layer) if tool == "path" else self.beside(layer), before)

    def perform(self, tool, layer, shape, before=None):
        """All clicks of this shape. The first refusal ends it."""
        view, top = self.ed.view, self.ed.top
        index = top.layout().layer(*editor.LAYERS[layer])
        node = view.begin_layers()
        while (node.current().source_layer, node.current().source_datatype) != editor.LAYERS[layer]:
            node.next()
        view.current_layer = node
        view.switch_mode(tool)
        self.refusal, stage = None, ""
        hooks, trans, held = self.hooks, view.viewport_trans(), pya.Shapes()
        hooks.begin_create_shapes(view.active_cellview(), node.current())
        assert hooks.ed is self.ed
        if tool == "box":
            clicks = [("box-start", B(shape.p1, shape.p1))]
        else:
            points = list(shape.each_point())
            clicks = [("path-start", pya.Path(points[:1], shape.width, shape.bgn_ext, shape.end_ext))]
            clicks += [("path", pya.Path(points[:n], shape.width, shape.bgn_ext, shape.end_ext))
                       for n in range(2, len(points))]
        result = shape
        if tool == "path":
            exact = hooks.path_polygon(shape, trans)
            result = exact if exact.num_points() else shape
        for i, (name, part) in enumerate(clicks):
            if hooks.veto_point(name, held.insert(part), trans):
                stage = f"click {i + 1}"
                break
        if not stage:
            last = held.insert(result)
            hooks.create_shape(last, trans)
            if tool == "path" and hooks.veto_point("path", held.insert(shape), trans) or \
                    hooks.veto_shapes(view.active_cellview(), index, [], [last]):
                stage = "finish"
        if not stage:
            view.transaction("Create " + tool)
            top.shapes(index).insert(result)
            view.commit()
            if self.ed.guard.vetoed:
                stage, self.refusal = "guard", self.ed.last_fault
        hooks.end_create_shapes()
        area = pya.Region(result.polygon() if isinstance(result, pya.Path) else pya.Polygon(result)
                          if isinstance(result, B) else result)
        return self.finish("draw", f"{tool} {layer}", str(result) + (f" from {shape}" if result is not shape else ""), stage, [(layer, area)] if stage else (), before)

    def finish(self, kind, what, how, stage, extra=(), before=None):
        ed = self.ed
        settle()
        assert panel.ed is ed and not ed.dirty, panel.status.text
        n = self.batch.add(ed.top, extra)
        trial = Trial(self.case, kind, what, how, stage, self.base if before is None else before, n)
        trial.refusal = self.refusal if stage else None
        state = self.batch.physical(n)
        trial.local = [(v.rule, v.box) for v in state.report(True)] + self.batch.twisted(n)
        trial.joined = terminals_joined(state, ed.base.anchors)
        if not stage:
            trial.open = any(v.rule == "OPEN" for v in ed.issues) or bool(ed.notices)
            trial.listed = [(v.rule, v.box) for v in ed.issues]
            trial.shorts = {frozenset(v.nets) for v in ed.issues if v.rule == "SHORT"}
        trial.frames = [(box, sorted({f.rule for f in faults})) for box, faults in panel.passing.marked]
        self.trials.append(trial)
        return trial

    # Editing

    def objects(self):
        """What a user can grab in this cell. The label moves with its port."""
        layout, top = self.ed.top.layout(), self.ed.top
        names = {layout.find_layer(*spec): k for k, spec in TR1UM.layers.items()}
        ports = defaultdict(list)
        found = [("cell " + i.cell.basic_name(), [i]) for i in top.each_inst()]
        for index in layout.layer_indexes():
            for s in top.shapes(index).each():
                uid = s.property(schematic._ID)
                if uid is not None:
                    ports[uid].append(s)
                elif index in names:
                    found.append((names[index], [s]))
        return found + [("port", shapes) for shapes in ports.values()]

    def distance(self):
        rng = self.rng
        n = rng.choice(STEPS) + rng.choice((-50, 0, 50)) if rng.random() < .5 else self.grid(rng.uniform(-9000, 9000))
        return rng.choice((-1, 1)) * n

    def edit(self, before=None):
        rng, ed, view = self.rng, self.ed, self.ed.view
        name, group = rng.choice(self.objects())
        what = str(group[0])
        operation = rng.choices(("move", "copy", "delete", "turn", "stretch"), (8, 3, 2, 2, 5))[0]
        first = group[0]
        if operation == "turn" and not isinstance(first, pya.Instance) or \
                operation == "stretch" and not (isinstance(first, pya.Shape) and len(group) == 1 and
                                                (first.is_box() or first.is_path())):
            operation = "move"
        view.switch_mode("select")
        panel.passing.clear_frames()
        dx, dy = rng.choice(((1, 0), (0, 1), (1, 1)))
        by = pya.Vector(dx * self.distance(), dy * self.distance())
        self.refusal = None
        view.transaction({"move": "Move", "copy": "Paste", "delete": "Delete", "turn": "Rotate",
                          "stretch": "Partial"}[operation])
        if operation == "move":
            for o in group:
                o.transform(pya.Trans(by))
        elif operation == "copy":
            for o in group:
                if isinstance(o, pya.Instance):
                    ed.top.insert(pya.CellInstArray(o.cell_index, pya.Trans(by) * o.trans))
                elif not o.is_text():
                    ed.top.shapes(o.layer).insert(o.polygon.transformed(pya.Trans(by)))
        elif operation == "delete":
            for o in group:
                o.delete()
        elif operation == "turn":
            turn, center = rng.choice((pya.Trans.R90, pya.Trans.R180, pya.Trans.M0, pya.Trans.M90)), first.bbox().center()
            to_center = pya.Trans(P(self.grid(center.x), self.grid(center.y)) - P())
            first.transform(to_center * pya.Trans(turn) * to_center.inverted())
            by = turn
        elif first.is_box():
            side, box = rng.choice(("left", "bottom", "right", "top")), first.box
            by = self.distance()
            setattr(box, side, getattr(box, side) + by)
            first.box, by = box, f"{side} {by}"
        else:
            path = first.path
            points = list(path.each_point())
            end = rng.choice((0, -1))
            points[end] += by
            path.points = points
            first.path = path
        view.commit()
        stage = "guard" if ed.guard.vetoed else ""
        if stage:
            self.refusal = ed.last_fault
        return self.finish("edit", f"{operation} {name}", f"{what} by {by}", stage, before=before)

    def undo(self, revision):
        while verify.revision(self.ed.top) != revision:
            window.call_menu("cm_undo")
            settle()
