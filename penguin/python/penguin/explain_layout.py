# SPDX-License-Identifier: GPL-3.0-or-later
"""What is placed in a layout that may be damaged, compared with its schematic."""
from collections import defaultdict
from functools import cached_property
from typing import NamedTuple

from . import device_copy, device_edit, schematic
from .physical import Physical
from .tech import pya
from .wording import say

RED, GOLD, BLUE, TEAL, VIOLET = 0xFF495B, 0xFFBB47, 0x5BBEFF, 0x36E7BD, 0xD08BFF
SIDES = (GOLD, BLUE, TEAL, VIOLET)


class Mark(NamedTuple):
    color: int
    shape: object
    width: int = 2
    fill: bool = False


class Problem(NamedTuple):
    kind: str
    title: str
    body: tuple  # Paragraphs. What is wrong.
    repair: str
    box: pya.Box = pya.Box()
    marks: tuple = ()
    legend: tuple = ()  # (color, text)
    net: str = ""
    terminal: str = ""
    instance: str = ""
    places: tuple = ()  # Several markers of one design rule.
    key: tuple = ()  # Equal for one mistake seen in each use of a block.
    scopes: tuple = ()  # The uses of that block, only if the mistake is inside it.
    fix: tuple = ()  # What the result screen can put back, see rebuild.
    brief: str = ""  # The row of the list: a name and a state, no sentence.
    names: tuple = ()  # (color, text) of the marked pieces, written beside them.
    pieces: tuple = ()  # (name, shapes, target) of each separate part of a net.
    links: tuple = ()  # (edge, piece, piece) for each missing connection, at the closest metal.
    target: str = ""  # The devices, terminals and pins in question, if the fields above do not tell.
    limit: tuple = ()  # (sign, value in µm, "width", "space" or "enclosure", comparison) of a design rule.
    sizes: tuple = ()  # Size of each wrong side of a device, for an arrow. Without one the row says it.


class Size(NamedTuple):
    """The two edges of a device that are too near or too far apart."""
    first: pya.Edge
    second: pya.Edge
    now: str
    wanted: str
    goals: tuple  # Where the schematic has those of the two edges that are elsewhere.


class Fault(NamedTuple):
    kind: str
    label: str
    spec: dict
    box: pya.Box
    key: tuple
    scopes: tuple


class Scope(NamedTuple):
    """One use of a block, or the top cell under the name ""."""
    cell: object
    trans: object
    names: dict  # Net of the block -> net of the top cell.
    fixed: bool  # A reviewed macro. Its devices have no generated shape to compare with.


def words():
    """Names and advice for this process, if it has any."""
    return getattr(schematic.process, "wording", None)


def model_name(name):
    return words().model(name) if words() else name


def layer_name(name):
    return words().layer(name) if words() else name


def terminal_name(label):
    """M2.D[1] and x1/M2.D read as a device and its pin."""
    device, _, pin = label.rpartition(".")
    scope, _, name = device.rpartition("/")
    place = scope + "/" if scope else ""
    if name == "port":
        return say(f"ピン {place}{pin}", f"port {place}{pin}")
    text = words().pin(pin) if words() else pin
    return say(f"{place}{name} の{text}", f"{place}{name} {text}")


def short_terminal(label):
    """M2.D and x1/M2.D stay as they are. A pin has only its name."""
    scope, _, name = label.rpartition("/")
    name = name.removeprefix("port.")
    return f"{scope}/{name}" if scope else name


def target_name(label):
    """The same in a list, where the name alone would read as a net."""
    pin = label.rpartition("/")[2].startswith("port.")
    return (say("ピン ", "port ") if pin else "") + short_terminal(label)


def listing(items, limit=6):
    items = list(dict.fromkeys(items))
    text = say("、", ", ").join(items[:limit])
    more = len(items) - limit
    return text if more <= 0 else say(f"{text}（ほか {more} 個）", f"{text} and {more} more")


def _size(d):
    fingers = f" nf={d['nf']}" if d.get("nf", 1) > 1 else ""
    return f"W={d['w']:g} L={d['l']:g} µm{fingers}"


def scope_of(labels):
    """The deepest block that contains all of these terminals or devices."""
    paths = [label.split("/")[:-1] for label in labels]
    common = []
    for names in zip(*paths):
        if len(set(names)) > 1:
            break
        common.append(names[0])
    return "/".join(common)


def _bound(cell, layer, prefix=schematic._PREFIX):
    number = cell.layout().find_layer(*layer)
    found = defaultdict(list)
    if number is not None:
        for shape in cell.shapes(number).each():
            uid = shape.property(schematic._ID)
            if isinstance(uid, str) and uid.startswith(prefix):
                found[uid].append(shape)
    return found


class Terminals:
    """Terminal positions of a layout that may be damaged.

    schematic.anchors stops at the first damaged device. An explanation has to
    list every damage and still use the remaining terminals.
    """
    def __init__(self, top, project):
        self.anchors, self.faults, self.placed, self.boxes = [], [], {}, {}
        self.scopes, self.labels = {}, {}
        self.resized = {}  # Label -> the device with the size that it has, where only that differs.
        self.recounted = {}  # Label -> fault, for those with another number of gates.
        self.project, self.reason = project, ""
        self._matches = {}  # Many devices share one cell. Compare it once for each size.
        self._visit(top, project, "", pya.ICplxTrans(), {n: n for n in schematic.nets(project)})
        self.anchors = schematic.tied(top, self.anchors)
        if any(scope.fixed for scope in self.scopes.values()):
            # A reviewed macro has no generated wrapper to measure.
            try:
                self.anchors = schematic.anchors(top, project)
            except ValueError as exc:
                self.reason = str(exc)
                if self.scopes[""].fixed:
                    self.anchors = []

    def owner(self, instances, shape):
        """The device or port that a shape belongs to, and the block that contains it."""
        scope = ""
        for inst in instances:
            label = self.labels.get((scope, inst.property(schematic._ID)))
            if label:
                return label, scope
            name = schematic.instance_name(inst)
            if name is None:
                return "", scope  # A cell that the user has placed, e.g. a contact.
            child = f"{scope}/{name}" if scope else name
            if child not in self.scopes:
                return child, scope
            scope = child
        return self.labels.get((scope, shape.property(schematic._ID)), ""), scope

    def _matches_plain(self, cell, d):
        key = cell.cell_index(), schematic._size(d)
        if key not in self._matches:
            self._matches[key] = schematic.matches_plain(cell, d)
        return self._matches[key]

    def _visit(self, cell, spec, prefix, trans, names):
        ly, fixed, scope = cell.layout(), "fixed_masters" in spec, prefix.rstrip("/")
        self.scopes[scope] = Scope(cell, trans, names, fixed)
        active = schematic._active_instance_ids(spec)
        found = {}
        for inst in cell.each_inst():
            name = schematic.instance_name(inst)
            if name is None:
                continue
            uid, box = inst.property(schematic._ID), trans * inst.bbox()
            if uid not in active:
                self._fault("removed", prefix + name, {}, box, cell, uid)
            elif uid in found:
                self._fault("duplicate", prefix + name, {}, box, cell, uid)
            else:
                found[uid] = inst
        for uid, d, label in schematic._devices(spec):
            self.labels[scope, uid] = prefix + label
            inst = found.get(uid)
            if inst is None:
                self._fault("missing", prefix + label, d, pya.Box(), cell, uid)
                continue
            self.placed[prefix + label] = (d, trans * inst.cplx_trans)
            self.boxes[prefix + label] = trans * inst.bbox()
            if fixed:
                continue
            plain, form = schematic.is_plain(inst, d), d
            if (not self._matches_plain(inst.cell, d) if plain else
                    inst.cell.name != schematic.process.wrapper_name(d) and not device_copy.is_copy(inst)):
                fault = self._describe("stale", prefix + label, d, trans * inst.bbox(), cell, uid)
                if not (plain and device_edit.changed(inst)):
                    self.faults.append(fault)
                if size := schematic.other_size(inst, d):
                    # Its terminals are where this size has them.
                    self.resized[prefix + label] = form = size
                    if size.get("nf", 1) != d.get("nf", 1):
                        self.recounted[prefix + label] = fault
            if plain:
                terminals = schematic.process.plain_points(form, ly.dbu)
            else:
                terminals = {name: (schematic.process.PORT_LAYER, point)
                             for name, point in schematic.process.points(form, ly.dbu).items()}
            for terminal, (layer, point) in terminals.items():
                formal = terminal.split("[", 1)[0]
                net, other = names[d["pins"][formal]], names.get(schematic._other_net(d, formal), "")
                self.anchors.append((net, layer, trans * inst.cplx_trans * point, prefix + label + "." + terminal,
                                     "" if other == net else other))
        for port in spec["ports"]:
            self.labels[scope, schematic._uid(port["name"], "port")] = prefix + "port." + port["net"]
        if not fixed:
            self._ports(cell, spec, prefix, trans, names)
        for block in spec.get("blocks", []):
            uid, child = schematic._uid(block["name"], "block"), block["project"]
            inst = found.get(uid)
            if inst is None or inst.cell.name != child["cell"]:
                box = pya.Box() if inst is None else trans * inst.bbox()
                self._fault("missing" if inst is None else "stale", prefix + block["name"], block, box, cell, uid)
                continue
            mapped = {n: names[schematic._parent_net(block, n)] for n in schematic.nets(child)}
            self._visit(inst.cell, child, prefix + block["name"] + "/", trans * inst.cplx_trans, mapped)

    def _ports(self, cell, spec, prefix, trans, names):
        pads, labels = _bound(cell, schematic._M1), _bound(cell, schematic._PIN)
        for port in spec["ports"]:
            uid, net = schematic._uid(port["name"], "port"), port["net"]
            pad = pads[uid][0] if len(pads[uid]) == 1 else None
            texts = [s for s in labels[uid] if s.is_text()]
            label = texts[0] if len(texts) == 1 else None
            point = label.text.trans.disp.to_p() if label else pad.bbox().center() if pad else None
            box = pya.Box()
            if point:
                box = trans * (pad.bbox() if pad else pya.Box(point, point))
                self.anchors.append((names[net], schematic.process.PORT_LAYER, trans * point, prefix + "port." + net, ""))
            if len(pads[uid]) > 1 or len(texts) > 1:
                kind = "port duplicate"
            elif pad is None and label is None:
                kind = "port missing"
            elif label is None:
                kind = "port label"
            elif pad is None:
                kind = "port pad"
            elif not schematic.spice.same_name(label.text_string, net):
                kind = "port renamed"
            elif not pad.polygon.inside(point):
                kind = "port apart"
            else:
                continue
            spec_text = dict(port, text=label.text_string if label else "")
            self._fault(kind, prefix + "port." + net, spec_text, box, cell, uid)

    @staticmethod
    def _describe(kind, label, spec, box, cell, uid):
        scope = scope_of([label])
        return Fault(kind, label, spec, box, (kind, cell.cell_index(), uid), (scope,) if scope else ())

    def _fault(self, *what):
        self.faults.append(self._describe(*what))


def undo():
    return say("消したばかりなら、取り消し(⌘Z または Ctrl+Z)で戻せます。",
               "If you have just deleted it, undo with ⌘Z or Ctrl+Z.")


def put_back():
    return say("「元の位置に作り直す」を押してください。", "Press “Rebuild in place”.")


def _differences(spec, size):
    """W (回路図 3.4、実際 6) of each value that differs."""
    pairs = [(say("ゲートの本数", "gate count"), spec.get("nf", 1), size.get("nf", 1)),
             ("W", spec["w"], size["w"]), ("L", spec["l"], size["l"])]
    pairs = [pair for pair in pairs if pair[1] != pair[2]]
    return f"{pairs[0][0]} (" + ", ".join(
        (f"{name}: " if k else "") + say(f"回路図 {want:g}、実際 {have:g}", f"schematic {want:g}; actual {have:g}")
        for k, (name, want, have) in enumerate(pairs)) + ")"


def fault_problem(fault, size=None):
    """``size`` is the device as it is, if only its size differs from the schematic."""
    kind, label, spec, box = fault.kind, fault.label, fault.spec, fault.box
    marks = () if box.empty() else (Mark(RED, box, 3),)
    if kind.startswith("port"):
        name = label.replace("port.", "")
        texts = {
            "port missing": (("ピン {n} がレイアウトにない", "Port {n} is missing from the layout"),
                             ("回路図のピン {n} に対応する金属と名前が、どちらもありません。",
                              "Neither the metal nor the name of schematic port {n} exists.")),
            "port label": (("ピン {n} の名前が消えている", "The name of port {n} is missing"),
                           ("金属はありますが、「{n}」という文字がありません。検証ツールは、どの配線が {n} なのか判断できません。",
                            "The metal is here, but the text “{n}” is not. The verifier cannot tell which wire is {n}.")),
            "port pad": (("ピン {n} の金属が消えている", "The metal of port {n} is missing"),
                         ("「{n}」の文字はありますが、その下にピンの金属がありません。",
                          "The text “{n}” is here, but the port metal under it is not.")),
            "port renamed": (("ピンの名前が {n} ではない", "The port name is not {n}"),
                             ("回路図では {n} ですが、レイアウトの文字は「{t}」です。",
                              "The schematic says {n}, but the layout text says “{t}”.")),
            "port apart": (("ピン {n} の名前が金属から外れている", "The name of port {n} is off its metal"),
                           ("「{n}」の文字が、ピンの金属の上に載っていません。",
                            "The text “{n}” does not lie on the port metal.")),
            "port duplicate": (("ピン {n} が 2 つ以上ある", "Port {n} exists more than once"),
                               ("コピーしたピンが残っています。", "A copied port is left over.")),
        }
        repairs = {
            "port renamed": ("文字を「{n}」に直してください。回路図の名前を変えたのなら、「Update」を押してください。",
                             "Change the text to “{n}”. If you renamed it in the schematic, press Update."),
            "port apart": ("文字と金属を重ねてください。動かすときは両方を選びます。",
                           "Put the text back on the metal. Select both when you move a port."),
            "port duplicate": ("余分な方の金属と文字を消してください。", "Delete the extra metal and text."),
        }
        fill = dict(n=name, t=spec["text"])
        title, body = (say(*pair).format(**fill) for pair in texts[kind])
        repair = say(*repairs[kind]).format(**fill) if kind in repairs else put_back()
        brief = {"port missing": ("ピンがない ({n})", "missing port ({n})"),
                 "port label": ("ピンの名前がない ({n})", "port without name ({n})"),
                 "port pad": ("ピンの金属がない ({n})", "port without metal ({n})"),
                 "port renamed": ("ピンの名前 (回路図 {n}、実際 {t})", "port name (schematic {n}; actual {t})"),
                 "port apart": ("金属から外れたピンの名前 ({n})", "port name off its metal ({n})"),
                 "port duplicate": ("ピンの重複 ({n})", "duplicate port ({n})")}[kind]
        return Problem("port", title, (body,), repair, box, marks, terminal=label, brief=say(*brief).format(**fill),
                       key=fault.key, scopes=fault.scopes, fix=() if kind in repairs else fault.key)
    model = spec.get("model")
    what = model_name(model) if model else say("ブロック", "block")
    if kind == "missing":
        size = f" {_size(spec)}" if model else ""
        return Problem("missing", say(f"{label} がレイアウトにない", f"{label} is missing from the layout"),
                       (say(f"回路図には {label}({what}{size})がありますが、レイアウトには置かれていません。",
                            f"The schematic has {label} ({what}{size}), but it is not placed in the layout."),),
                       put_back(), instance=label.split("[")[0], key=fault.key, scopes=fault.scopes, fix=fault.key,
                       brief=say(f"素子がない ({label})", f"missing device ({label})"))
    if kind == "stale":
        now = say(f"回路図では {what} {_size(spec)} です。", f"The schematic has {what} {_size(spec)}.") if model else ""
        return Problem("stale", say(f"{label} が回路図と違う形になっている", f"{label} does not match the schematic"),
                       (say("レイアウトに置かれている素子は、回路図から作られるものと別の種類か寸法です。",
                            "The placed device has a different type or size from the schematic.") + now,),
                       say("「Update」を押して、回路図の変更を取り込んでください。",
                           "Press Update to apply the schematic change."), box, marks,
                       instance=label.split("[")[0], key=fault.key, scopes=fault.scopes,
                       brief=say(f"{label} の ", f"{label} ") + _differences(spec, size) if size else
                       say(f"回路図と違う素子 ({label})", f"device differs from schematic ({label})"))
    if kind == "removed":
        return Problem("extra", say(f"回路図にない {label} が残っている", f"{label} is no longer in the schematic"),
                       (say("回路図から消した素子が、レイアウトに残っています。",
                            "This device was removed from the schematic but is still in the layout."),),
                       say("要らなければ消してください。", "Delete it if you no longer need it."), box, marks,
                       key=fault.key, scopes=fault.scopes,
                       brief=say(f"回路図にない素子 ({label})", f"device not in schematic ({label})"))
    return Problem("extra", say(f"{label} が 2 つ以上ある", f"{label} exists more than once"),
                   (say(f"回路図の {label} は 1 つですが、レイアウトに同じものがもう 1 つあります。",
                        f"The schematic has one {label}, but the layout has another copy."),),
                   say("余分な方を消してください。", "Delete the extra copy."), box, marks, key=fault.key, scopes=fault.scopes,
                   brief=say(f"素子の重複 ({label})", f"duplicate device ({label})"))


class Check:
    """A layout next to its schematic. A block can be looked at on its own."""
    channels = None  # Transistors, see explain_devices.

    def __init__(self, top, project, blocks=None):
        self.top, self.project = top, project
        self.terminals = Terminals(top, project)
        self._blocks = {} if blocks is None else blocks

    @cached_property
    def state(self):
        return Physical(self.top, self.terminals.anchors)

    @cached_property
    def layers(self):
        found = {}
        for name, spec in schematic.TECH.layers.items():
            number = self.top.layout().find_layer(*spec)
            found[name] = pya.Region() if number is None else pya.Region(self.top.begin_shapes_rec(number)).merged()
        return found

    def block(self, scope):
        """The same comparison without anything drawn outside of the block.

        Only a mistake that is also here can be repaired once for every use.
        """
        cell = self.terminals.scopes[scope].cell
        if cell.cell_index() not in self._blocks:
            project = self.project
            for name in scope.split("/"):
                project = next(b["project"] for b in project["blocks"] if b["name"] == name)
            self._blocks[cell.cell_index()] = Check(cell, project, self._blocks)
        return self._blocks[cell.cell_index()]


def enclosing(scope):
    """The block and all blocks around it, from the inside out, without the top cell."""
    names = scope.split("/") if scope else []
    return ["/".join(names[:n]) for n in range(len(names), 0, -1)]
