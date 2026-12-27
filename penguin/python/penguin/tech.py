# SPDX-License-Identifier: GPL-3.0-or-later
"""Process boundary. Profiles contain microns and GDS layer/datatype pairs.

Geometry, connectivity and search work in DBU. Only a process adapter should
know what constitutes a device or how to launch the foundry's verification.
"""
from dataclasses import dataclass, field
from functools import wraps
from itertools import groupby
import math
import os
from types import MappingProxyType
from typing import Callable, Mapping, NamedTuple, Optional

try:
    import pya
except ImportError:
    import klayout.db as pya


class Violation(NamedTuple):
    rule: str
    message: str
    layer: str
    box: pya.Box
    nets: tuple = ()
    edges: tuple = ()
    kind: str = ""
    # Exact polygon identity for delta checks. The displayed box may cover only part.
    residual: tuple = ()
    # Disjoint Manhattan edge intervals (dx, dy, Euclidean minimum), in DBU.
    corner: tuple = ()
    # Another shape can still complete this. Shown and listed, but never a veto.
    later: bool = False
    # Schematic devices that the edit would change, as (cell, instance ID).
    devices: tuple = ()
    # What the check compares: the sign (≥, = or ≤), the limit and the measured size in µm.
    limit: tuple = ()

    @property
    def blocking(self):
        """Unauthorised or ambiguous connectivity, independent of DRD mode."""
        return self.rule in ("SHORT", "UNKNOWN", "UNSUPPORTED", "EMPTY", "INVALID", "DEVICE")


def same_polygons(merged, other):
    # A merged snapshot contains distinct polygons. With equal counts,
    # finding every one in the other region proves exact equality, even
    # if the live input can contain duplicates. Region == compares wrappers.
    return merged.count() == other.count() and merged.not_members_of(other).is_empty()


def detached(issues):
    """Copies that nobody else can move."""
    return tuple(v._replace(box=v.box.dup(), edges=tuple(e.dup() for e in v.edges)) for v in issues)


def _place(v):
    b = v.box
    edges = tuple((e.x1, e.y1, e.x2, e.y2) for e in v.edges)
    return b.left, b.bottom, b.right, b.top, edges, v.residual, v.corner


def in_place_order(check):
    """Sort each run of one rule by position.

    KLayout's checks between two regions return markers in an order that
    depends on memory addresses. The order of the rules stays as written.
    """
    @wraps(check)
    def ordered(*args, **kwargs):
        for _, run in groupby(check(*args, **kwargs), key=lambda v: (v.rule, v.layer, v.kind)):
            yield from sorted(run, key=_place)
    return ordered


class Reads(dict):
    """The regions around a drawing. They note which of them each part of the rules reads, see part().

    ``known`` holds what the parts have read and found. A part that has read none of the ``changed`` layers finds
    the same as long as only these are different, and is not run again. Of the others only that they do is noted.
    """
    def __init__(self, regions, known, changed):
        super().__init__(regions)
        self.known, self.changed, self.open = known, changed, []

    def _note(self, layers):
        for seen in self.open:
            seen.update(layers)

    def __getitem__(self, layer):
        self._note((layer,))
        return super().__getitem__(layer)

    def _all(name):
        def method(self, *args):
            self._note(super().keys())
            return getattr(super(), name)(*args)
        return method

    __iter__, keys, values, items, get = map(_all, ("__iter__", "keys", "values", "items", "get"))

    def part(self, name, check):
        """What ``check`` finds in these regions. It has to depend on nothing else but the names of the changed layers."""
        if name not in self.known:
            seen = set()
            self.open.append(seen)
            try:
                found = tuple(check(self))
            finally:
                self.open.pop()
            self.known[name] = seen, found if seen.isdisjoint(self.changed) else None
            return iter(found)
        seen, found = self.known[name]
        if found is None:
            return check(self)
        self._note(seen)  # For a part around this one.
        return iter(found)


def rule_part(rule):
    """A method of the rules that is a part of its own, see Reads.part()."""
    @wraps(rule)
    def run(self, r, *args):
        if isinstance(r, Reads):
            return r.part(rule.__name__, lambda r: rule(self, r, *args))
        return rule(self, r, *args)
    return run


def eroded(region, radius):
    """Region.sized(-radius), which is slow for long wires. Those that are too narrow anywhere leave nothing."""
    return region.with_bbox_min(2 * radius, None, False).sized(-radius)


class Submission(NamedTuple):
    """What the shuttle checks again after a design has been handed in."""
    mask_deck: str  # Generates the mask layers from the drawn layers.
    check_deck: str  # Checks the generated layers.
    dbu: float  # µm
    die: float  # Side of the square die, centered on the origin. µm
    frames: tuple  # Cells, one of which every chip contains.
    prefix: str  # Of the top cell of a chip.
    forbidden: str  # Cell name that is refused, also behind the prefix "library__".
    lvs_options: tuple  # Of the LVS deck, for the names that Xschem gives the ESD devices.
    models: tuple  # Devices that the deck then reads from the schematic of a chip.


class RouteVia(NamedTuple):
    target: str
    width: int
    side: int
    pitch: int
    pads: dict  # metal layer -> half side in DBU
    landing: str = "Via"

    def geometry(self, single):
        if self.side == 1:
            return single
        cut, = set(single) - self.pads.keys()
        box = single[cut].bbox()
        center = box.center()
        span = (self.side - 1) * self.pitch
        offsets = range(-span // 2, span // 2 + 1, self.pitch)
        cuts = pya.Region()
        for x in offsets:
            for y in offsets:
                cuts.insert(box.moved(x, y))
        return {cut: cuts, **{k: pya.Region(pya.Box(center, center).enlarged(r))
                              for k, r in self.pads.items()}}


class Cover(NamedTuple):
    """A mask that a drawing on some layer covers as a whole or stays away from. All distances in DBU."""
    mask: str        # A drawn one, or one of snap_mask.
    space: int       # The distance of what does not cover it.
    by: object       # How far a drawing that covers it reaches past it. None if nothing may.
    apart: bool      # The distance itself is not enough, unless other metal already keeps it.
    known: tuple     # The layers that make the mask part of something, which has rules of its own.


class ProcessRules:
    """Basic wiring process. Override hooks for derived layers and foundry rules."""
    def __init__(self, physical):
        self.layers = physical.layers
        self.rules = physical.rules
        self.grid = physical.grid
        self.dbu = physical.dbu
        self.tech = physical.tech
        self.pending = {}
        self.shapes = None  # Only the full extraction has the individual layout records.

    def _u(self, um):
        return round(um / self.dbu)

    def route_vias(self, layer, width):
        """Default to a single cut and the destination layer minimum."""
        choices = []
        for name, (lower, cut, upper) in self.tech.transitions.items():
            if layer in (lower, upper):
                target = upper if layer == lower else lower
                pads = {k: self._u(r) for k, r in self.tech.landings[name] if k != cut}
                choices.append(RouteVia(target, self.rules[target].width, 1, 0, pads, name))
        return choices

    # Conductor layer -> masks that can make its metal part of a device or a pad.
    # A layer that is not listed never counts as plain unconnected metal.
    terminal_masks = {}
    grid_rule = ""  # The code for a vertex off the manufacturing grid.

    code_layers = {}  # Names in the codes of rules that are no drawn layer, and what they are made of.

    def fault_layers(self, fault):
        """The drawn layers that a violation is about, by the code of its rule, such as WN.AN."""
        names = {fault.layer}.union(*(self.code_layers.get(n, (n,)) for n in fault.rule.split(".")))
        return names & self.tech.layers.keys()

    def conductors(self):
        return {name: self.layers[name] for name in self.rules}

    def keepouts(self, layer):
        """(mask, distance in DBU) that a drawing on this layer always keeps from another mask, whatever its net."""
        return ()

    def crossings(self, layer):
        """The same for masks that a drawing may cross, but neither end in nor pass closer than this."""
        return ()

    def covers(self, layer):
        """The Covers of a layer, for wires that are too narrow for them."""
        return ()

    def mask_keepouts(self, layer, window, margin, shapes):
        """Owner-independent exclusions for route centerlines."""
        return ()

    def extra_obstacles(self, layer, window, half):
        """Other masks that keep the centerline of a route away, whatever its net."""
        return pya.Region()

    def wide_clearances(self, layer, window):
        """Metal polygons with their growth and a clearance larger than the spacing of the layer."""
        return ()

    def forbidden(self, layer):
        """Area in which routing_errors refuses any new shape of this layer."""
        return pya.Region()

    def max_width(self, layer):
        """Largest width of ordinary metal in DBU, or None without a rule."""
        return None

    def routing_errors(self, layer, added, original):
        return ()

    remote_rules = frozenset()  # Rules a detached click check cannot confirm.

    def click_context(self, layer, region, context, find):
        """Complete masks for confirming a violation locally, or None for a full check.

        context(additions) supplies the ordinary DRC surroundings. find(layer, boxes)
        fetches whole polygons for dependencies beyond those surroundings.
        """
        return None

    def isolated_metal(self, layer, window, index):
        """Can this closed neighborhood be checked on one metal layer alone?"""
        return False

    # Layers whose edits net_window may judge without the rest of the layout.
    # An adapter lists a layer only if no rule on it depends on distant masks
    # that _drc_context and beyond() leave out.
    local_layers = frozenset()
    role_masks = {}  # Derived conductor -> drawn mask
    split_masks = {}  # Drawn mask -> masks that divide it into conductors
    antenna_bridges = ()  # (bridge, contact) layers that join nets for the antenna check only
    whole_masks = ()  # A rule that starts at one of their ends can describe the other
    shape_layers = ()  # Changes here can also affect checks on the constituent polygons.

    def guard_masks(self):
        """Masks that wired_device_drc needs in addition to the touched nets."""
        return {}

    def wired_device_drc(self):
        """Device rules that follow wires, for the nets in self.layers."""
        return ()

    def decided_near(self, areas, connected):
        """Whether the touched nets and masks decide every rule on these edited layers."""
        return True

    def beyond(self, bounds):
        """Values that depend on the whole layout but not on an edit in these bounds.

        None if the edit could change one of them.
        """
        return {}

    scope_masks = frozenset()
    # Layers that form a device, and what else to collect around a drawing.
    device_layers = ()  # The same and every other layer that can change a device.
    device_masks = ()
    role_contacts = ()  # Layers beside these that decide what a diffusion is.

    def changes_device(self, layer, delta, body):
        """Whether a difference on one layer changes a device with these masks."""
        return False

    def drawn_devices(self, r):
        """Yield name, layer and region of every device these masks form."""
        return ()

    def scope_fault(self, layer, mask):
        """A drawing that would change which area the rules cover."""

    def awaits(self, fault, added, removed):
        """Whether a later shape can complete what this fault misses.

        added and removed name the layers that this edit changed.
        """
        return False

    def stays_apart(self, fault, layer):
        """Whether drawing more on this layer can never repair the fault."""
        return False

    def roles(self, r):
        """Conductors that device layers form."""
        return {}

    def device_context(self, find, additions):
        """Every mask that can matter to a drawing on a device layer."""
        return dict(self.layers)

    def correction_minimum(self, fault):
        """Optional axial repair distance in DBU, subject to exact replay."""
        return None

    def needs_snap_replay(self, layer, bounds):
        """Whether derived rules require a detached trial before snapping."""
        return False

    def width_code(self, layer):
        return layer + ".W"

    def partial_spacing(self, layer):
        """Default same-layer rule and search distance for edge edits, in DBU."""
        if layer in self.tech.routing:
            return layer + ".S", self.rules[layer].space

    def partial_limits(self, layer, source, faults=()):
        """Yield rule, signed DBU distance and reference region for this edge.

        Positive distances separate opposing edges. Negative distances
        enclose an inner edge. None selects the same-layer physical index.
        """
        rule, distance = self.partial_spacing(layer)
        yield rule, distance, None

    def mask_change(self, layer, previous, delta):
        """Non-routing layers are protected unless the process proves the edit safe."""
        return Violation("UNSUPPORTED", f"Protected device layer {layer}", layer, delta.bbox())

    def snap_layers(self, layer):
        """Layers whose shapes are worth aligning this layer with."""
        names = {layer}
        for landing in self.tech.landings.values():
            stack = {name for name, _ in landing}
            if layer in stack:
                names |= stack
        if layer not in self.tech.routing:
            for a, b in self.tech.connections:
                if layer in (a, b):
                    names |= {a, b}
        return names

    def snap_limits(self, layer, bounds):
        """Yield rule, relation, distance (DBU) and mask that can stop an edge.

        bounds is the extent of the edited shape.

        "space" keeps a distance from the mask, "inside" keeps the edge inside
        it and "cover" keeps the mask inside the edited shape. These only
        propose positions. The complete check decides.
        """
        if layer in self.rules:
            yield layer + ".S", "space", self.rules[layer].space, layer

    def spacings(self, layer):
        """(other layer, distance in DBU) that routing metal of this layer keeps, for the dimensions."""
        return ((layer, self.rules[layer].space),) if layer in self.rules else ()

    def snap_mask(self, name):
        """The region of a mask named by snap_limits, or None."""
        return self.layers.get(name)

    def snap_holds(self, layer, other, polygon):
        """Whether a shape of the layer may surround this polygon of a mask with a "cover" rule."""
        return True

    def drawn_layer(self, mask):
        """The layer on which a mask of snap_limits is drawn."""
        return self.move_masks.get(mask, mask)

    def snap_width(self, layer, bounds):
        """The minimum width a new box can stop at, or 0. bounds is its extent now."""
        return self.rules[layer].width if layer in self.rules else 0

    def move_spacings(self):
        """(rule, moved layer, other layer, distance) for devices, see device_snap."""
        for layer, rule in self.rules.items():
            yield layer + ".S", layer, layer, rule.space

    shared_layers = ()  # Active areas that two devices can have in common.
    move_masks = {}  # Masks of move_spacings that are parts of a drawn layer, with this layer.

    def move_mask(self, name, region, find, still=False):
        """The part of ``region``, the drawn layer, that is this mask. ``find`` returns other layers.

        ``still`` tells what stays from the devices in the hand, whose surroundings are not known.
        """
        return region

    well_layers = ()  # Areas that a well can hold. With them, a technology has the well_ methods of tr1um.

    instance_layers = ()
    contact_masks = ()  # Drawn device layers that a snap may neither join nor overlap.

    def wire_exclusions(self):
        """Layer -> region where overlapping wires or cuts belong to a drawn device."""
        return {}

    completion_rules = frozenset()
    body_layers = {}  # Conductors of a device body that the user draws, with their names.

    def completion_identity(self, fault):
        """An unfinished island that stays with a device when it moves."""
        return None

    def extended_completion(self, fault, current, previous):
        """The matching marker on a longer, still unfinished wire before Undo."""
        return None

    def completion_step(self, fault, previous, *, undo):
        """Did this edit add to that same island, or take such an addition back?"""
        return False

    def text_inputs(self, top):
        """Immutable process evidence not represented by conductor polygons."""
        return ()

    def shape_inputs(self, top):
        """Individual polygons needed in addition to the merged masks."""
        return None

    def shape_drc(self, additions=None):
        """Checks whose search depends on the original partition into shapes."""
        return ()

    def repartitioned_drc(self, previous):
        """Which edges would appear just from a new partition of the old masks?"""
        return ()

    def completion(self, physical, additions=None):
        """Whole-component conditions evaluated at the end of a route."""
        return ()

    def lost_connections(self, previous):
        """Reject newly disconnected terminals even when a pending open is allowed."""
        return ()

    def device_drc(self, r=None):
        return ()

    def reuse_checks(self, previous):
        """Optionally retain detached rule results, subject to an exact input check."""
        pass

    def preview_move(self, previous):
        """Prepare checks on a detached device placement used only for the live preview."""
        pass

    def extra_drc_windows(self, local, additions, index):
        """Additional bounds for checks that depend on a whole nearby device."""
        return ()

    def classification_windows(self, local, additions):
        """Layer-specific context for devices found by extra_drc_windows."""
        return {}

    @in_place_order
    def drc(self, regions, changed):
        for layer in changed:
            region, rule = regions[layer], self.rules[layer]
            for pair in region.grid_check(self.grid, self.grid).each():
                yield Violation("GRID", f"Snap to {self.tech.grid_um:g} µm", layer, pair.bbox())
            for pair in region.width_check(rule.width).each():
                yield self._gauge(self.width_code(layer), layer, "width", pair, rule.width*self.dbu)
            for pair in region.space_check(rule.space).each():
                yield self._gauge(layer + ".S", layer, "space", pair, rule.space*self.dbu, spacing=True)

    def _gauge(self, code, layer, kind, pair, minimum, *, spacing=False, exact=False):
        """Measure the finite marker edges. Integer EdgePair.distance rounds
        to whole DBU and a clipped pair may even contain two distinct points.
        """
        a, b = pair.first, pair.second
        box = pair.bbox()
        action = {"width": "Widen", "enclosure": "Extend landing"}.get(kind, "Separate")
        left, right = a.bbox(), b.bbox()
        if (not left.width() and not right.width()
                and max(left.bottom, right.bottom) <= min(left.top, right.top)):
            axial = abs(left.left - right.left)
        elif (not left.height() and not right.height()
              and max(left.left, right.left) <= min(left.right, right.right)):
            axial = abs(left.bottom - right.bottom)
        else:
            axial = None

        if axial is not None:
            distance = axial
        elif a.is_degenerate() and b.is_degenerate():
            distance = math.hypot(a.p1.x - b.p1.x, a.p1.y - b.p1.y)
        elif a.is_degenerate() or b.is_degenerate():
            point, edge = (a.p1, b) if a.is_degenerate() else (b.p1, a)
            distance = edge.to_dtype(1).euclidian_distance(point.to_dtype(1))
        else:
            distance = pair.to_dtype(1).distance()

        actual = f"{distance * self.dbu:.10g}"
        target = f"{minimum:.10g}"
        # Nobody can draw below 1 nm. Only a value that would then look legal keeps its other digits.
        short = f"{round(distance * self.dbu, 3):.10g}"
        if float(short) < float(target):
            actual = short
        if float(actual) >= float(target):
            # Rounding clipped edge endpoints to DBU can hide a sub-DBU
            # deficit. Keep KLayout's verdict, never print “1.4 < 1.4”.
            reading = f"limit {target} µm, rounded marker ≈ {actual} µm"
        else:
            reading = f"{actual} < {target} µm"

        if kind == "cut width":
            repair = f"Use a {target} × {target} µm square"
        elif kind == "notch":
            repair = f"Fill notch or open to ≥ {target} µm"
        elif (kind == "width" and distance == 0 and not a.is_parallel(b)
              and (a.p1 in (b.p1, b.p2) or a.p2 in (b.p1, b.p2))):
            tip = a.p1 if a.p1 in (b.p1, b.p2) else a.p2
            box = pya.Box(tip, tip).enlarged(self.grid)
            repair = f"Blunt tip to ≥ {target} µm"
        elif axial is not None and axial % self.grid == 0 and axial < self._u(minimum):
            missing = math.ceil((self._u(minimum) - axial) / self.grid)
            repair = f"{action} by ≥ {missing * self.grid * self.dbu:.10g} µm"
        else:
            # A Euclidean deficit is not an x/y move on the routing grid.
            repair = f"{action} to ≥ {target} µm"
        corner = ()
        if spacing and all(not e.dx() or not e.dy() for e in (a, b)):
            # Marker edges may extend away from the nearest vertices.
            dx = max(left.left - right.right, right.left - left.right)
            dy = max(left.bottom - right.top, right.bottom - left.top)
            if dx > 0 and dy > 0:
                corner = dx, dy, self._u(minimum)
        deficit = minimum - distance * self.dbu
        deficit = math.ceil(deficit * 1000 - 1e-6) / 1000  # Never less than what is missing.
        delta = (f"Δ ≥ {deficit:.10g} µm" if float(actual) < float(target)
                 else "Δ unresolved at marker precision")
        # KLayout may return the same pair in either order. Keep one order, so
        # an unchanged finding still equals itself in another extraction.
        edges = tuple(sorted((a.dup(), b.dup()), key=lambda e: (e.x1, e.y1, e.x2, e.y2)))
        return Violation(code, f"{code} {kind} {reading} · {delta}. {repair}", layer, box,
                         edges=edges, kind=kind, corner=corner,
                         limit=("=" if exact else "≥", minimum, distance * self.dbu))

    def wide_region(self, layer, region):
        radius = self._u(self.tech.wide[layer][0] / 2)
        return eroded(region, radius).merged().sized(radius).merged()


@dataclass(frozen=True)
class Technology:
    name: str
    grid_um: float
    layers: Mapping[str, tuple]
    widths_spaces: Mapping[str, tuple]
    routing: tuple
    labels: Mapping[str, tuple]
    connections: tuple = ()
    globals: Mapping[str, str] = field(default_factory=dict)
    rules_type: type = ProcessRules
    landings: Mapping[str, tuple] = field(default_factory=dict)
    wide: Mapping[str, tuple] = field(default_factory=dict)
    halo_um: float = 0
    channel_gap_um: float = 0
    movable: frozenset = frozenset()
    internal: frozenset = frozenset()
    devices_module: str = ""
    demo_schematic: str = ""
    drc_deck: str = ""
    lvs_deck: str = ""
    lvs_options: tuple = ()
    compare_lvs: Optional[Callable] = None
    submission: Optional[Submission] = None

    # Ordered bottom to top in routing. Contacts are separate device landings.
    via_names: Optional[tuple] = None
    transitions: Mapping[str, tuple] = field(init=False, repr=False)
    cut_metals: Mapping[str, frozenset] = field(init=False, repr=False)
    device_step_um: Optional[float] = None
    bare_dimension_um: float = 1e6  # SPICE defaults to metres

    def __post_init__(self):
        for key in ("layers", "widths_spaces", "labels", "globals", "wide", "landings"):
            object.__setattr__(self, key, MappingProxyType(dict(getattr(self, key))))
        specs = list(self.layers.values()) + list(self.labels.values())
        if len(set(specs)) != len(specs):
            raise ValueError("Ambiguous layer/datatype")
        if not (set(self.labels) <= set(self.routing) <= self.widths_spaces.keys() <= self.layers.keys()):
            raise ValueError("Missing routing layer or rule")
        if not self.routing or not math.isfinite(self.grid_um) or self.grid_um <= 0:
            raise ValueError("Missing routing layer or positive grid")
        for pair in self.widths_spaces.values():
            if len(pair) != 2 or any(not math.isfinite(n) or n <= 0 for n in pair):
                raise ValueError("Invalid width/space")
        for pads in self.landings.values():
            if any(k not in self.widths_spaces or not math.isfinite(r) or r <= 0 for k, r in pads):
                raise ValueError("Invalid landing")
        if len(set(self.routing)) != len(self.routing):
            raise ValueError("Duplicate routing layer")
        for unit in (self.bare_dimension_um, self.dimension_step):
            if not math.isfinite(unit) or unit <= 0:
                raise ValueError("Invalid device dimension unit or step")
        object.__setattr__(self, "transitions", MappingProxyType(self._transitions()))
        object.__setattr__(self, "cut_metals", MappingProxyType(self._cut_metals()))
        object.__setattr__(self, "halo_um", max(self.halo_um, *(s for _, s in self.widths_spaces.values()),
                                               *(s for _, s in self.wide.values())))

    def _neighbors(self, cut):
        return {b if a == cut else a for a, b in self.connections if cut in (a, b)}

    def _cut_metals(self):
        """Routing layers connected through each via or device contact in a landing."""
        cuts = {}
        for pads in self.landings.values():
            layers = {name for name, _ in pads}
            for cut in layers.difference(self.routing):
                for metal in self._neighbors(cut).intersection(layers, self.routing):
                    cuts.setdefault(cut, set()).add(metal)
        return {cut: frozenset(metals) for cut, metals in cuts.items()}

    def _transitions(self):
        names = self.via_names
        if names is None:
            names = ("Via",) if "Via" in self.landings else ()
        if any(a in self.routing and b in self.routing for a, b in self.connections):
            raise ValueError("Metal connections require an intervening cut")
        transitions = {}
        for name in names:
            stack = dict(self.landings.get(name, ()))
            metals = [k for k in self.routing if k in stack]
            if len(metals) != 2 or len(stack) != 3 or len(self.landings[name]) != 3:
                raise ValueError(f"{name} needs two metals and one cut")
            lower, upper = metals
            cut, = stack.keys() - set(metals)
            if (self.routing.index(upper) != self.routing.index(lower) + 1
                    or self._neighbors(cut) != set(metals)):
                raise ValueError(f"{name} must connect adjacent metals through {cut}")
            transitions[name] = lower, cut, upper
        return transitions

    @property
    def dimension_step(self):
        return 2 * self.grid_um if self.device_step_um is None else self.device_step_um

    def device_dimension(self, um):
        """Quantize only roundoff from SPICE unit conversion."""
        step = self.dimension_step
        if math.isfinite(um / step):
            count = round(um / step)
            if count > 0 and abs(um - count * step) <= 1e-8:
                return float(f"{count * step:.14g}")
        raise ValueError(f"{self.name} dimension {um:g} µm must be positive and a multiple of {step:g} µm")

    def via_name(self, layer=None):
        """One-click tools use the upward pair, or downward at the top."""
        if len(self.transitions) == 1 and layer is None:
            return next(iter(self.transitions))
        for index in (0, 2):
            for name, stack in self.transitions.items():
                if layer == stack[index]:
                    return name
        raise ValueError(f"Choose an adjacent via metal in {self.name}")

    def grid(self, dbu):
        units = round(self.grid_um / dbu)
        if units <= 0 or abs(units * dbu - self.grid_um) > 1e-9:
            raise ValueError(f"{self.name} requires a DBU that divides {self.grid_um:g} µm")
        return units


PDK_METADATA = "penguin:pdk"
_adapters = {}


def register(tech):
    """Install an explicit wiring adapter without replacing an existing process."""
    from .tr1um import TR1UM
    if not tech.name or tech.name == TR1UM.name or tech.name in _adapters:
        raise ValueError(f"Invalid or duplicate process name {tech.name!r}")
    _adapters[tech.name] = tech


def registered():
    """The built-in process followed by all explicitly registered adapters."""
    from .tr1um import TR1UM
    return (TR1UM, *_adapters.values())


def current(top=None):
    from .tr1um import TR1UM
    name = os.environ.get("PDK") or TR1UM.name
    if top is not None:
        layout = top.layout()
        saved = layout.meta_info_value(PDK_METADATA)
        if saved is not None and (not isinstance(saved, str) or not saved):
            raise ValueError("Invalid saved Penguin PDK")
        if saved and layout.technology_name and saved != layout.technology_name:
            raise ValueError(f"Saved PDK {saved} differs from layout technology {layout.technology_name}")
        name = layout.technology_name or saved or name
        if name in _adapters:
            return _adapters[name]
    if name != TR1UM.name:
        raise ValueError(f"No Penguin process adapter for {name}")
    return TR1UM
