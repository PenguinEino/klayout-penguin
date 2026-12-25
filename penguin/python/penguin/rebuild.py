# SPDX-License-Identifier: GPL-3.0-or-later
"""Put a deleted device, block or port back where it was.

Update only applies schematic changes, so it does not restore a device that
the schematic never lost. The dock remembers the last position of every bound
object while the design is attached. Export also writes them to the sidecar, so
that a layout saved with a deleted object can be opened again for repair.
"""
import json
from pathlib import Path
from types import SimpleNamespace
from typing import NamedTuple

from . import editor, explain_layout, schematic, verify
from .explain_layout import target_name
from .physical import Physical
from .tech import pya
from .wording import say

_NEAR = 5  # µm. Half a side of the frame for an object whose place is unknown.
KINDS = ("missing", "port missing", "port label", "port pad")


def _definitions(top, project):
    """Every schematic definition once, with its layout cell if that still exists."""
    seen, pending = set(), [project]
    while pending:
        spec = pending.pop()
        if spec["cell"] in seen:
            continue
        seen.add(spec["cell"])
        cell = top if spec is project else top.layout().cell(spec["cell"])
        if cell is not None:
            yield cell, spec
        pending.extend(schematic.children(spec))


def remember(ed):
    """Record positions. An object that is gone keeps its last known one."""
    if ed.parent or not ed.project or "fixed_masters" in ed.project:
        return
    places = ed.__dict__.setdefault("places", {})
    for cell, spec in _definitions(ed.top, ed.project):
        found = {}
        for inst in cell.each_inst():
            if schematic.instance_name(inst) and not inst.is_regular_array():
                found.setdefault(inst.property(schematic._ID), []).append(inst)
        for uid, items in found.items():
            if len(items) == 1:
                places[cell.name, uid] = items[0].cplx_trans.dup()
        for part, layer in (("pad", schematic._M1), ("text", schematic._PIN)):
            for uid, shapes in explain_layout._bound(cell, layer).items():
                if len(shapes) == 1 and shapes[0].is_text() == (part == "text"):
                    value = shapes[0].text.dup() if part == "text" else shapes[0].polygon.dup()
                    places[cell.name, uid, part] = value


def record(ed):
    """Positions for the sidecar. Text, because GDS and OASIS lose nothing of it."""
    now = SimpleNamespace(parent=ed.parent, project=ed.project, top=ed.top)
    remember(now)
    rows = []
    for (cell, uid, *part), value in getattr(now, "places", {}).items():
        part = part[0] if part else "instance"
        if _TYPES[part].from_s(str(value)) == value:
            rows.append([cell, uid, part, str(value)])
    return sorted(rows)


_TYPES = {"instance": pya.ICplxTrans, "pad": pya.Polygon, "text": pya.Text}


class Repair(NamedTuple):
    places: dict
    base: object  # Extraction of the completed copy.
    layout: object  # Keeps the cells of that copy alive.
    missing: tuple


def _moved(top, project, places):
    """{label: (then, now)} in µm of the devices, blocks and ports that are not where the sidecar has them."""
    now = SimpleNamespace(parent=None, project=project, top=top)
    remember(now)
    dbu, found = top.layout().dbu, {}
    for cell, spec in _definitions(top, project):
        names = {uid: label for uid, _, label in schematic._devices(spec)}
        names.update((schematic._uid(b["name"], "block"), b["name"]) for b in spec.get("blocks", ()))
        keys = {(cell.name, uid): label for uid, label in names.items()}
        keys.update(((cell.name, schematic._uid(p["name"], "port"), "text"), target_name("port." + p["net"]))
                    for p in spec["ports"])
        for key, label in keys.items():
            if cell != top:
                label = say(f"{cell.name} の {label}", f"{label} in {cell.name}")
            then, here = places.get(key), now.places.get(key)
            if then is None or here is None:
                continue
            if len(key) == 3:
                then, here = then.trans.disp, here.trans.disp
                if then != here:
                    found[label] = then.to_dtype(dbu), here.to_dtype(dbu)
            elif then != here:
                found[label] = then.disp * dbu, here.disp * dbu
    return found


def _refusal(top, project, places, cause):
    """What to do about a layout that another program has changed. None if only the cause can tell."""
    unit, dbu = pya.Technology.technology_by_name(project["pdk"]).dbu, top.layout().dbu
    if abs(dbu - unit) > 1e-9:  # Every place in the sidecar counts in this unit.
        return say(f"このファイルのデータベース単位が {dbu:g} µm に変わっています。素の KLayout で開き、保存の画面で "
                   f"Database unit を {unit:g} µm にして保存し直してから、もう一度 Attach を押してください。",
                   f"The database unit of this file is now {dbu:g} µm. Open it in the stock KLayout, save it with a "
                   f"database unit of {unit:g} µm, then press Attach again.")
    faults = [f for f in explain_layout.Terminals(top, project).faults if f.kind not in KINDS]
    if faults:
        fault = faults[0]
        problem = explain_layout.fault_problem(fault)
        # Update needs an attached design, so it is no way out here.
        repair = {"stale": say("回路図と同じ素子に戻してください。", "Put back the device of the schematic."),
                  "port renamed": say(f"文字を「{fault.spec.get('net', '')}」に戻してください。",
                                      f"Change the text back to “{fault.spec.get('net', '')}”."),
                  "removed": say("消してください。", "Delete it.")}.get(fault.kind, problem.repair)
        more = say(f"（ほか {len(faults) - 1} 件）", f" (and {len(faults) - 1} more)") if len(faults) > 1 else ""
        return say(f"{problem.title}{more}。{repair}その後、もう一度 Attach を押してください。",
                   f"{cause} · {problem.title}{more}. {repair} Then press Attach again.")
    moved = _moved(top, project, places)
    if not moved:
        return None
    names = explain_layout.listing(moved, 3)
    label, (then, _) = next(iter(moved.items()))
    return say(f"{names} が、前に Penguin で保存した時の位置にありません。元の位置（{label} は x {then.x:g}、y {then.y:g} µm）"
               "に戻してから、もう一度 Attach を押してください。動かすのは Attach の後にします。",
               f"{cause} {names} moved since the last save with Penguin. Put it back ({label} was at x {then.x:g}, "
               f"y {then.y:g} µm), press Attach again, and move it after that.")


def reopen(path, top, cause):
    """Open a layout that only lacks some of its bound objects, or say what stops it."""
    try:
        return _reopen(path, top, cause)
    except (ValueError, RuntimeError) as exc:
        if exc is not cause:
            raise
    text = None
    try:
        saved = json.loads(Path(path).read_text(encoding="utf-8"))
        if "fixed_masters" not in saved and editor.current(top).name == saved["pdk"]:
            _, rows = schematic.split(saved)
            text = _refusal(top, saved, _places(rows or ()), cause)
    except (ValueError, RuntimeError, TypeError, KeyError, AttributeError):
        pass  # Such a sidecar explains nothing.
    if text is None and str(cause).startswith("Layout bindings differ"):
        text = say("レイアウトと、隣の .penguin.json が合いません。Penguin で一緒に保存した組のファイルを開いてください。", str(cause))
    raise ValueError(text or str(cause)) from cause


def _places(rows):
    return {(cell, uid) if part == "instance" else (cell, uid, part): _TYPES[part].from_s(text)
            for cell, uid, part, text in rows}


def _reopen(path, top, cause):
    """Open a layout that only lacks some of its bound objects.

    Nothing is taken on trust. Put the recorded objects back in a copy, which
    must then pass the unchanged match with the sidecar and the schematic.
    Any other layout or sidecar is refused with the original reason.
    """
    project = schematic.load(path)
    if top.name != project["cell"]:
        if top.layout().cell(project["cell"]) is None:
            raise ValueError(say(f"このファイルに、回路図のトップセル {project['cell']} がありません。名前を変えたのなら、"
                                 f"{project['cell']} に戻してから Attach を押してください。",
                                 f"This file has no cell {project['cell']}, the schematic's top cell. If it was renamed, "
                                 "rename it back, then press Attach")) from cause
        raise ValueError(say(f"回路図のトップセル {project['cell']} を表示してから Attach を押してください。",
                             f"Show the schematic's top cell {project['cell']}, then press Attach")) from cause
    digest, rows = schematic.split(json.loads(Path(path).read_text(encoding="utf-8")))
    if not digest or not rows or "fixed_masters" in project or editor.current(top).name != project["pdk"]:
        raise cause
    try:
        places = _places(rows)
        layout = editor._trial_layout(top)
        copy = SimpleNamespace(top=layout.cell(top.cell_index()), project=project, places=places)
        found = explain_layout.Terminals(copy.top, project)
        if not found.placed and not any(explain_layout._bound(copy.top, layer)
                                        for layer in (schematic._M1, schematic._PIN)):
            raise cause  # Nothing links this layout to the schematic.
        missing, done = [], set()
        while found.faults:
            fault = found.faults[0]
            if fault.kind not in KINDS or fault.key in done:
                raise cause
            done.add(fault.key)
            cell, spec, d, label = _find(copy, fault.key)
            _insert(copy, cell, spec, d, label, fault.key)
            missing.append(fault.label)
            found = explain_layout.Terminals(copy.top, project)
        if not missing or not schematic.is_bound(copy.top, project, digest):
            raise cause
        schematic.authenticate(copy.top, project)
        base = editor.snapshot(copy.top, project)
    except (ValueError, RuntimeError, TypeError, KeyError, AttributeError) as exc:
        raise cause from (None if exc is cause else exc)
    if project.get("pending"):
        raise ValueError(say(f"{explain_layout.listing(missing)} が消えていますが、回路図も保存した後に変わっています。"
                             "回路図を元に戻してから Attach を押し、先にレイアウトを直してください。",
                             f"{explain_layout.listing(missing)} is missing, and the schematic has changed since the "
                             "export. Restore the schematic, press Attach and repair the layout first"))
    return project, Repair(places, base, layout, tuple(missing))


def complete(ed):
    """The digest and positions of this design with its missing objects put back.

    An export of a layout with deleted devices needs both to be opened again.
    """
    layout = editor._trial_layout(ed.top)
    copy = SimpleNamespace(top=layout.cell(ed.top.cell_index()), project=ed.project, parent=None,
                           places=dict(getattr(ed, "places", {})))
    done = set()
    while faults := explain_layout.Terminals(copy.top, copy.project).faults:
        fault = faults[0]
        if fault.kind not in KINDS or fault.key in done:
            problem = explain_layout.fault_problem(fault)
            raise ValueError(f"{problem.title} · {problem.repair}")
        done.add(fault.key)
        cell, spec, d, label = _find(copy, fault.key)
        _insert(copy, cell, spec, d, label, fault.key)
    return schematic._binding_digest(copy.top, copy.project), record(copy)


def notice(repair, free=False):
    names = explain_layout.listing(repair.missing)
    return say(f"{names} が消えています。LVS を押し、結果画面の「元の位置に作り直す」で直してください。"
               + ("" if free else "直るまで、ほかの編集はできません。"),
               f"{names} is missing. Press LVS, then Rebuild in place in the result screen."
               + ("" if free else " Other edits wait until the layout is complete."))


def _find(ed, fix):
    """The definition and the schematic object behind a problem of the result screen."""
    kind, index, uid = fix
    for cell, spec in _definitions(ed.top, ed.project):
        if cell.cell_index() != index:
            continue
        for item, d, label in schematic._devices(spec):
            if item == uid:
                return cell, spec, d, label
        for group, suffix in (("blocks", "block"), ("ports", "port")):
            for d in spec.get(group, ()):
                if schematic._uid(d["name"], suffix) == uid:
                    return cell, spec, d, d["net"] if group == "ports" else d["name"]
    raise ValueError(say("回路図にもうありません。Update を押してください。", "No longer in the schematic. Press Update"))


def _unknown(label):
    return ValueError(say(f"{label} の元の位置が分かりません。取り消し(⌘Z または Ctrl+Z)で戻してください。",
                          f"The previous place of {label} is unknown. Undo its deletion"))


def _wrapper(cell, spec, d, label):
    """The generated cell of a device, or the shared cell of a block."""
    layout = cell.layout()
    if "model" in d:
        return schematic.device_cell(layout, schematic._library(), d, schematic.rebuilds_plain(cell, spec, d))
    child = layout.cell(d["project"]["cell"])
    if child is None or child.bbox().empty():
        raise ValueError(say(f"ブロック {label} の中身も消えています。取り消し(⌘Z または Ctrl+Z)で戻してください。",
                             f"The contents of block {label} are gone as well. Undo the deletion"))
    return child


def outline(ed, fix):
    """Where the object was, in the top cell. Empty if unknown."""
    cell, spec, d, _ = _find(ed, fix)
    uid, places = fix[2], getattr(ed, "places", {})
    if "net" in d:
        pad = places.get((cell.name, uid, "pad"))
        box = pad.bbox() if pad else pya.Box()
    else:
        trans = places.get((cell.name, uid))
        if trans and "model" in d and schematic.rebuilds_plain(cell, spec, d):
            box = trans * schematic.plain_box(cell.layout(), d)
        else:
            name = d["project"]["cell"] if "project" in d else schematic.process.wrapper_name(d)
            master = cell.layout().cell(name)
            box = trans * master.bbox() if trans and master else pya.Box()
    if box.empty() or cell.cell_index() == ed.top.cell_index():
        return box
    walk = pya.RecursiveInstanceIterator(ed.top.layout(), ed.top)
    walk.targets = [cell.cell_index()]
    if walk.at_end():
        return pya.Box()
    return walk.trans() * walk.current_inst_element().specific_cplx_trans() * box


def near(ed, fix):
    """A free place beside what the lost object connects to, for one whose own place is unknown.

    Only to show something. Nothing is ever put there.
    """
    found = explain_layout.Terminals(ed.top, ed.project)
    label = next((f.label for f in found.faults if f.key == tuple(fix)), None)
    if label is None:
        return pya.Box()
    d, scope = _find(ed, fix)[2], label.rpartition("/")[0]
    names = found.scopes[scope].names
    if "net" in d:
        nets = {names[d["net"]]}
    elif "project" in d:
        nets = {names[schematic._parent_net(d, p["net"])] for p in d["project"]["ports"]}
    else:
        nets = {names[net] for net in d["pins"].values()}
    points = [a[2] for a in found.anchors if a[0] in nets]
    if not points:
        return pya.Box()
    middle = pya.Point(sum(p.x for p in points) // len(points), sum(p.y for p in points) // len(points))
    middle = min(points, key=lambda p: (p - middle).length())
    half = round(_NEAR / ed.dbu)
    taken = pya.Region(list(found.boxes.values()) + [pya.Box(a[2], a[2]) for a in found.anchors]).sized(half // 4)
    for ring in range(20):
        steps = [(x, y) for x in range(-ring, ring + 1) for y in range(-ring, ring + 1) if max(abs(x), abs(y)) == ring]
        for x, y in sorted(steps, key=lambda s: s[0] ** 2 + s[1] ** 2):
            center = middle + pya.Vector(x * half, y * half)
            box = pya.Box(center, center).enlarged(half)
            if (taken & pya.Region(box)).is_empty():
                return box
    return pya.Box(middle, middle).enlarged(half)


def _unbound(cell, d, master, trans):
    """The same device or block at this very place, which only lost its link to the schematic."""
    def same(inst):
        if "model" in d and schematic.is_plain(inst, d):
            return schematic.matches_plain(inst.cell, d)
        return inst.cell.name == master.name
    return next((i for i in cell.each_inst() if i.property(schematic._ID) is None and not i.is_regular_array()
                 and i.cplx_trans == trans and same(i)), None)


def _grouped(ed, cell, uid):
    """The cell below this one, unknown to the schematic, that now holds the object at its old place."""
    trans = getattr(ed, "places", {}).get((cell.name, uid))
    known = {c.cell_index() for c, _ in _definitions(ed.top, ed.project)}
    walk = pya.RecursiveInstanceIterator(cell.layout(), cell)
    while trans is not None and not walk.at_end():
        inst = walk.current_inst_element()
        inside = inst.inst().parent_cell
        if (inside.cell_index() not in known and not inst.inst().is_regular_array()
                and inst.inst().property(schematic._ID) == uid
                and walk.trans() * inst.inst().cplx_trans == trans):
            return inside
        walk.next()
    return None


def _unbound_shape(cell, layer, same):
    index = cell.layout().find_layer(*layer)
    return None if index is None else next(
        (s for s in cell.shapes(index).each() if s.property(schematic._ID) is None and same(s)), None)


def _insert(ed, cell, spec, d, label, fix):
    """Put the object there. If it is there and only lacks its link, as after typing a label again, link it."""
    kind, _, uid = fix
    places, layout = getattr(ed, "places", {}), cell.layout()
    if kind == "missing":
        trans = places.get((cell.name, uid))
        if trans is None:
            raise _unknown(label)
        master = _wrapper(cell, spec, d, label)
        if there := _unbound(cell, d, master, trans):
            there.set_property(schematic._ID, uid)
            return
        # KLayout stores a simple transformation unless there is an angle or a scale.
        simple = trans.s_trans()
        inst = cell.insert(pya.CellInstArray(master.cell_index(),
                                             simple if pya.ICplxTrans(simple) == trans else trans))
        inst.set_property(schematic._ID, uid)
        return
    pads, texts = (explain_layout._bound(cell, layer)[uid] for layer in (schematic._M1, schematic._PIN))
    text, pad = places.get((cell.name, uid, "text")), places.get((cell.name, uid, "pad"))
    if pads:
        # The other half may have moved since. Keep the pair together.
        box = pads[0].bbox()
        if text is None or not box.contains(text.trans.disp.to_p()):
            center = box.center()
            text = pya.Text(d["net"], pya.Trans(center.x, center.y))
    elif texts:
        point = texts[0].text.trans.disp.to_p()
        if pad is None or not pad.bbox().contains(point):
            half = round(schematic.process.PAD_HALF_UM / layout.dbu)
            pad = pya.Polygon(pya.Box(point, point).enlarged(half))
    if (not pads and pad is None) or (not texts and text is None):
        raise _unknown(label)
    if not pads:
        shape = pad.bbox() if pad.is_box() else pad
        there = _unbound_shape(cell, schematic._M1, lambda s: (s.is_box() or s.is_polygon()) and s.polygon == pad)
        (there or cell.shapes(layout.layer(*schematic._M1)).insert(shape)).set_property(schematic._ID, uid)
    if not texts:
        text = text.dup()
        text.string = d["net"]
        there = _unbound_shape(cell, schematic._PIN, lambda s: s.is_text() and s.text.trans.disp == text.trans.disp
                               and schematic.spice.same_name(s.text_string, d["net"]))
        (there or cell.shapes(layout.layer(*schematic._PIN)).insert(text)).set_property(schematic._ID, uid)


def _state(ed):
    """Extraction that also works while other objects are still missing."""
    terminals = explain_layout.Terminals(ed.top, ed.project)
    state = Physical(ed.top, [editor.Anchor(*a) for a in terminals.anchors], ed.tech)
    state.allowed_labels = frozenset(schematic.nets(ed.project))
    return state, terminals.faults


def place(ed, fix):
    """Restore one object in one undo step, or change nothing and say why.

    What it meets there stops it only in a mode that holds edits.
    """
    if fix[0] not in KINDS or ed.parent or not ed.project or "fixed_masters" in ed.project:
        raise ValueError(say("この項目は作り直せません。", "This cannot be rebuilt"))
    ed._require_idle()
    ed.fresh(allow_repair=True)
    cell, spec, d, label = _find(ed, fix)
    before, faults = _state(ed)
    if not any(f.key == tuple(fix) for f in faults):
        raise ValueError(say(f"{label} はもうレイアウトにあります。", f"{label} is already in the layout"))
    if group := _grouped(ed, cell, fix[2]):
        raise ValueError(say(f"{label} は、回路図にないセル {group.name} の中にあります。{group.name} を選び、"
                             "Edit > Selection > Flatten Instances の First hierarchy level でばらしてください。",
                             f"{label} is inside the cell {group.name}, which the schematic does not have. Select "
                             f"{group.name} and use Edit > Selection > Flatten Instances, First hierarchy level"))
    if ed.free:
        with ed.change(f"rebuild {label}"):
            _insert(ed, cell, spec, d, label, fix)
        return label
    damaged = verify.revision(ed.top)
    # The guard needs an intact design on both sides and would refuse every
    # repair. The checks here replace it for this one transaction.
    protect, ed.protect = ed.protect, False
    try:
        ed.view.transaction(f"Penguin rebuild {label}")
        try:
            _insert(ed, cell, spec, d, label, fix)
            after, left = _state(ed)
            problems = after.new_issues(before, True)
            if not problems and not left:
                editor.snapshot(ed.top, ed.project)  # Devices that lie on each other.
            if problems:
                fault = problems[0]
                error = ValueError(say(f"{label} の元の場所に、ほかの図形があります。先にどけてください · {fault.message}",
                                       f"Something else is where {label} was. Move it away first · {fault.message}"))
                error.box = fault.box
                raise error
            ed.view.add_missing_layers()
        except BaseException:
            ed.view.cancel_transaction()
            raise
        ed.view.commit()
    finally:
        ed.protect = protect
        ed.invalidate()
    # Undo and Redo compare both sides too. These exact layouts have been here.
    ed.__dict__.setdefault("rebuilt", set()).update((damaged, verify.revision(ed.top)))
    if left:
        return label
    ed.refresh()
    return label


def known_state(ed, top):
    """Is this exactly a layout before or after a rebuild? Undo and Redo may return to it."""
    known = getattr(ed, "rebuilt", ())
    if not known:
        return False
    # Writing a layout touches it, which history validation does not allow.
    copy = editor._trial_layout(top)
    return verify.revision(copy.cell(top.cell_index())) in known
