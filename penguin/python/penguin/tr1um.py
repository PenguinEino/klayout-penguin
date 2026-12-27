#  The rule IDs, rule values, layer numbers and rule conditions in this file
#  come from the OpenSUSI TR-1um PDK.
#
#  Copyright 2025 OpenSUSI ( https://www.opensusi.org/ )
#  Copyright 2025 ISHI-KAI ( https://ishi-kai.org/ )
#  Copyright 2025 TOKAI RIKA CO., LTD
#  The DRC and LVS decks name jun1okamura as the author of the original version.
#
#  Licensed under the Apache License, Version 2.0 (the "License");
#  you may not use this file except in compliance with the License.
#  You may obtain a copy of the License at
#
#      http://www.apache.org/licenses/LICENSE-2.0
#
#  Unless required by applicable law or agreed to in writing, software
#  distributed under the License is distributed on an "AS IS" BASIS,
#  WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
#  See the License for the specific language governing permissions and
#  limitations under the License.
#
#  The notice above covers the parts from the PDK. The rest of the file is under
#  the license of KLayout Penguin, see LICENSE and COPYRIGHT.
#  SPDX-License-Identifier: GPL-3.0-or-later AND Apache-2.0
#  Modified for the Penguin KLayout fork since 2026-12-20, last 2026-12-28.
#  TR-1um, https://github.com/OpenSUSI/TR-1um
#  commit 2872e411554dd9bb9f9026a57c76228ce8782b0b
#  Adapted from run.drc and 00_Layers.drc to 04_TapeOut.drc in
#  libs.tech/klayout/tech/drc, and the messages of libs.tech/klayout/tech/lvs.
#  Rewritten from the KLayout DRC language in Python for checks while drawing.
#  The deck itself is not included. The size of the die and the names of the
#  frames come from scripts/pre_check.py and pdk/profiles/tr1um.yaml of
#  https://github.com/OpenSUSI/TR-1um_MPW_template_2027, commit
#  b5a006b1b3d7cb0165630a634f01ae3deabd270f, with the same copyright holders
#  and license.
"""OpenSUSI TR-1um. Rule IDs and values follow the PDK's run.drc and 02_Device.drc."""
from bisect import bisect_left, bisect_right
from collections import Counter
from functools import cached_property, lru_cache
import math

from .tech import (Cover, ProcessRules, Reads, Submission, Technology, Violation, detached, eroded, in_place_order, pya,
                   rule_part, same_polygons)


LAYERS = {"M1": (13, 0), "V1": (19, 0), "M2": (20, 0), "CO": (11, 0),
          "GC": (8, 1), "GR": (8, 2), "AN": (3, 2), "AP": (3, 1),
          "WN": (140, 0), "PO": (14, 0), "AR": (3, 3), "AC": (3, 4),
          "ESD": (63, 2), "PTECT": (63, 1), "SCRB": (80, 0)}
# Minimum width and space, in micrometres. V1 is a fixed square in routing.
_RULES = {"M1": (1.8, 1.4), "M2": (3.0, 2.0), "V1": (1.4, 1.5),
          "CO": (1.0, 1.0), "GC": (1.0, 1.2)}
_PAD_EXPANSION = 5
_PAD_CLEARANCE = 14
_PAD_CUT_ENCLOSURE = 15
_PAD_SPACE = 64  # PP.S1
_OPENING_SPACE = 20  # PO.S1
_RESISTOR_SPACE = 2  # GR.S1
_VIA_ENCLOSURES = (("V1.M1", "V1.Z1", "V1", "M1", 1),
                   ("M2.V1", "V1.Z2", "V1", "M2", 1))
_MAX_METAL_WIDTH = 45  # M1.W3 and M2.W3, ordinary routing (µm)
_GATE_ACTIVE_SPACE = 0.4  # GA.AN and GA.AP, in µm
_GATE_CAP_SPACE = 1.5  # GA.CX, non-capacitor poly to capacitor well
_AC_EDGES = {"GC": 1.4, "AN": 2.8}  # Exact enclosure and separation in run.drc.
_SCRIBE_SPACE = 5.0  # M1.SCR and M2.SCR
_DIODE_ACTIVE_SPACE = 2.8  # DN.AN and DP.AP, µm
_DIODE_WIDTH = 3.6  # DN.W1 and DP.W1, µm
_MOS_MASKS = ("CO", "GC", "AN", "AP", "WN")
_MOS_INPUTS = _MOS_MASKS + ("ESD", "GR")
_SPECIAL_MASKS = ("AC", "AR", "GR", "ESD")
_MOS_GROUP_THRESHOLD = 256
_WELL_SPACE = 4.0  # WN.S1 applies to all wells, in addition to the pair rules.
_DEVICE_LIMITS = {"WN": (8, _WELL_SPACE), "AN": (1.4, 1.4), "AP": (1.4, 1.4),
                  "AC": (28.5, 6.4), "AR": (None, 4)}
# M denotes WN - WC - WR, including ordinary wells without a transistor.
_ORDINARY_WELLS = ("WN.S7", "M", "M", 12)
_WELL_PAIRS = (("WN.S2", "WR", "M", 9.5), ("WN.S3", "WC", "M", 12),
               ("WN.S4", "WR", "WC", 9.5), ("WN.S5", "WR", "WR", 8),
               ("WN.S6", "WC", "WC", 12), _ORDINARY_WELLS)
_WELL_ENCLOSURES = (("AR.WR", "AR", "WR", 10), ("AN.WR", "AN", "WR", 10),
                    ("AC.WC", "AC", "WC", 8), ("AN.WC", "AN", "WC", 3),
                    ("AP.WN", "AP", "WN", 7), ("AN.WN", "AN", "M", 5))
_WELL_EXTERNAL = (("AP", 5), ("AN", 10))
_STACK = (("M1", "V1"), ("V1", "M2"), ("M1", "CO"), ("GC", "CO"),
          ("AN", "CO"), ("AP", "CO"), ("NTAP", "CO"), ("PTAP", "CO"),
          ("WN", "NTAP"))


# Rule boundaries an edge can stop at, for snapping only. Drawing and the final
# check judge the result, including the conditions that are not listed here.
# snap_limits adds the rules of WN, which depend on the role of each well.
_SNAP_LIMITS = {
    "M1": (("M1.S1", "space", 1.4, "M1"), ("V1.M1", "cover", 1, "V1"), ("M1.CO", "cover", 0.8, "CO")),
    "M2": (("M2.S1", "space", 2, "M2"), ("M2.V1", "cover", 1, "V1")),
    "GC": (("GC.S1", "space", 1.2, "GC"), ("GC.GR", "space", 1.2, "GR"), ("CO.GC", "cover", 0.8, "CO")),
    "V1": (("V1.S1", "space", 1.5, "V1"), ("V1.M1", "inside", 1, "M1"), ("M2.V1", "inside", 1, "M2"),
           ("V1.GA", "space", 1.2, "GC"), ("V1.GA", "space", 1.2, "GR"), ("V1.CO", "space", 1, "CO")),
    "CO": (("CO.S1", "space", 1, "CO"), ("M1.CO", "inside", 0.8, "M1"), ("CO.GC", "inside", 0.8, "GC"),
           ("CO.AN", "inside", 0.8, "AN"), ("CO.AP", "inside", 0.8, "AP"), ("CO.GR", "inside", 0.8, "GR"),
           ("V1.CO", "space", 1, "V1")),
    "AP": (("AP.S1", "space", 1.4, "AP"), ("AP.AN", "space", 2.8, "AN"), ("GR.AP", "space", 2.8, "GR")),
    "AN": (("AN.S1", "space", 1.4, "AN"), ("AN.AP", "space", 2.8, "AP"), ("GR.AN", "space", 2.8, "GR"),
           ("AR.AN", "space", 4, "AR"), ("AC.AN", "space", 2.8, "AC")),
    "AR": (("AR.S1", "space", 4, "AR"), ("AR.AN", "space", 4, "AN"), ("AR.WR", "inside", 10, "WN")),
    "AC": (("AC.S1", "space", 6.4, "AC"), ("AC.AN", "space", 2.8, "AN"), ("AC.WC", "inside", 8, "WN")),
    "GR": (("GC.GR", "space", 1.2, "GC"), ("GR.AP", "space", 2.8, "AP"), ("GR.AN", "space", 2.8, "AN"),
           ("CO.GR", "cover", 0.8, "CO")),
    "PO": (("PO.S1", "space", _OPENING_SPACE, "PO"), ("M1.PO", "inside", 5, "M1"), ("M2.PO", "inside", 5, "M2")),
}


def _points_in(anchors):
    """A search for the anchors inside a polygon, in their order. Many gates stand side by side."""
    order = sorted(range(len(anchors)), key=lambda i: anchors[i].point.x)
    xs = [anchors[i].point.x for i in order]

    def inside(polygon):
        box = polygon.bbox()
        near = order[bisect_left(xs, box.left):bisect_right(xs, box.right)]
        return [anchors[i] for i in sorted(near) if polygon.inside(anchors[i].point)]
    return inside


@lru_cache(maxsize=1 << 16)
def _names_terminal(label):
    """Not the tag of a wire or an imported label. The same labels return with every extraction."""
    return bool(label) and label != "wire" and not any(seg.startswith("label.") for seg in label.split("/"))


def _waiting(layer):
    """A PMOS wholly outside a well waits for one, GA.BG says so.

    Its source and drain are not ties to the substrate, which would short them to every NMOS.
    It has contacts on both sides of a gate. A tap that poly runs into has not,
    and stays a tap. One that the well cuts is judged like in the official deck.
    """
    gate = layer("GC")
    waiting = layer("AP").overlapping(gate).not_overlapping(layer("WN"))
    if not waiting.is_empty():
        waiting = waiting.interacting((waiting - gate).overlapping(layer("CO")), 2)
    return waiting


def active_roles(layer):
    """Split transistor diffusion at gates and identify well/substrate ties."""
    an, ap, gate, well = (layer(k) for k in ("AN", "AP", "GC", "WN"))
    waiting = _waiting(layer)
    inside, outside = ap.andnot(well)
    return dict(AN=(an - gate) - well, AP=(inside + waiting) - gate,
                NTAP=an & well, PTAP=outside - waiting)


# How each output of the official deck is judged while editing. A plain tuple
# names the local codes that report it. A string is the reason it is NOT
# judged here, shown as "Not judged (未判定)".
# test_device_rules compares these keys with the deck, so a new rule fails.
JUDGED_AS = {code: (code,) for code in """
    ERR00 ERR01 ERR03 ER1402 ER1811 ER1812 ER1903 ER1904 ERMP08 ERMP11 ERMN09 ERMN12 ERCSIO06
    ERCSIO13 ERCSIO16 WN.Z1 WN.Z2 WN.Z3 CO.Z1 CO.Z3 V1.Z1 V1.Z2 PO.Z1 PO.Z2 PO.Z3 WN.W1 WN.S1 WN.N1
    WN.S2 WN.S3 WN.S4 WN.S5 WN.S6 WN.S7 WN.AP WN.AN AR.S1 AR.WR AN.WR AR.AN AC.W1 AC.S1 AC.WC AN.WC
    AC.AN AC.GC AC.R1 GA.CX AP.W1 AP.S1 AP.AN AP.WM AP.LM AP.WN DP.W1 DP.S1 DP.AP DP.AN AN.W1 AN.S1
    AN.WM AN.LM AN.WN DN.W1 DN.S1 DN.AP DN.AN GC.W1 GC.S1 GC.GR GA.AP GA.AN GC.EP GC.EN GC.E2 GA.BG
    GA.CO CO.W1 CO.WM CO.WB CO.S1 CO.CL CO.SM CO.WD CO.SD CO.AD CO.AP CO.AN CL.GC CO.GG CO.GC AR.W1
    AR.L1 RR.SZ AR.GC AR.PW AR.XY GC.R1 GC.R2 GC.R3 GR.W1 GR.L1 RS.SZ GR.S1 GR.AP GR.AN CR.W1 CR.W2
    CR.W3 CR.AR CR.AT CR.ASN CR.ASW CC.W1 CO.SC CC.AC CC.AN CO.GR CO.GS CO.RT M1.W1 M1.W3 M1.S1
    M1.SC M1.CO M1.CC M1.CL M1.SW V1.W1 V1.WP V1.S1 V1.M1 V1.GA V1.CO V1.CL M2.W1 M2.W3 M2.S1 M2.V1
    M1.SCR M2.SCR APE.WM APE.LM APE.AN APE.XY APE.CO ANE.WM ANE.LM ANE.AP ANE.XY ANE.CO COE.W1
    COE.S1 COE.SE CDE.GC CSE.GC COE.AP COE.AN COE.APT COE.ANT PO.W1 PO.S1 PP.W1 PP.S1 M1.PO M2.PO
    M1.V1P M2.V1P M1P.AA M2P.AA M1P.GA M2P.GA M1P.M1 M2P.M2 M1P.PE M2P.PE GC.ANT
""".split()}
JUDGED_AS.update({
    "AN.AP": ("AP.AN",), "RR.RT": ("EXT.RR",), "RS.RT": ("EXT.RS",),
    "ER0045": ("M1.S1",), "ER0047": ("M2.S1",),
    "[EXT] merged CO error. Only one merged CO per RS terminal allowed. Use minimum CO space.": ("EXT.CRS",),
    "[EXT] Invalid RS. Check CO spacing and enclosure.": ("EXT.RS",),
    "[EXT] Only one CO per RR terminal allowed.": ("EXT.CO",),
    "[EXT] Invalid RR. Check CO enclosure.": ("EXT.RR",),
    "[EXT] can not extract RR if AR enclosure of CO > 2.0": ("EXT.AR",),
    "[EXT] can not extract RS if GR enclosure of merged CO > 2.0": ("EXT.GR",),
    "ERR02": "needs the raw shapes. The dock checks them on its own, see twisted.py",
    "Warning: missing CSIO CO": "reliability advice on the number of contacts",
    "Warning: missing CSIO guardring CO": "reliability advice on the number of contacts",
    "Warning: missing guardring CO": "reliability advice on the number of contacts",
    "Warning: ESD PMOS source not connected to well tap": "advice that needs the finished wiring",
    "Warning: ESD NMOS source not connected to sub tap": "advice that needs the finished wiring",
})
# TapeOut rules that repeat other rules. Shown only where those are silent.
_REPEATS = {"ER1402": ("M1.SW",), "ER1903": ("M1.W3",), "ER1904": ("M2.W3",), "ER1811": ("M1.V1P",),
            "ER1812": ("M2.V1P",), "ERMP08": ("CO.SM",), "ERMN09": ("CO.SM",), "ERMP11": ("CO.GG",),
            "ERMN12": ("CO.GG",), "ERCSIO06": ("M1.SC",), "ERCSIO13": ("AC.GC", "GA.CX"),
            "ERCSIO16": ("AC.GC", "GA.CX")}
JUDGED_AS.update({code: (code, *first) for code, first in _REPEATS.items()})
# Rules that miss a whole layer. Drawing that layer later can satisfy them, so
# they only warn until then. Too small an enclosure is a violation at once.
_LATER = {rule: frozenset(layers.split()) for layers, rules in {
    "M1": "CO.Z3 V1.Z1 PO.Z1 M1.SC ERCSIO06",
    "M2": "V1.Z2 PO.Z2",
    "V1": "PO.Z3",
    "WN": "GA.BG",
    # Diffusion without a gate counts as a diode.
    "GC": "AR.GC AC.GC ERCSIO16 DN.W1 DN.S1 DN.AN DP.W1 DP.S1 DP.AP CO.WD CO.SD CO.AD",
    "GC WN": "GC.R1",
    "AN": "AC.AN",
    "AN WN": "AC.R1",
    "CO": "RR.SZ RS.SZ AR.L1 AR.W1 GR.L1 GR.W1",
    "CO M1": "GC.R2",
    "GC GR AN AP AC AR": "CO.Z1"}.items() for rule in rules.split()}
# Several shapes together satisfy these. Each one but the last leaves a rest.
_PARTS = frozenset(("CO.SM CO.GG CDE.GC CSE.GC ERMP08 ERMN09 GC.R1 GC.R2 AC.R1 M1.SC ERCSIO06 "
                    "EXT.RR EXT.RS EXT.AR EXT.GR").split())
# Clearance and overlap between different layers. Growing one never helps.
_APART = frozenset(("ERR00 WN.AP WN.AN AP.AN AR.AN GR.AP GR.AN GC.GR GA.CX V1.GA V1.CO V1.CL CL.GC "
                    "M1P.GA M2P.GA M1P.AA M2P.AA APE.AN ANE.AP WN.Z1 WN.Z2 WN.Z3").split())
_RR_WIDTHS = (2.8, 4, 6, 12, 20)
_RS_WIDTHS = (4, 6, 12, 20)


def _mos_bands(pieces, axis, gap):
    """Split between whole polygon bounds, first along Y, then within each band along X."""
    band = []
    for piece in sorted(pieces, key=lambda p: p[axis]):
        if band and piece[axis] > end + gap:
            yield band
            band = []
        end = max(end, piece[axis + 1]) if band else piece[axis + 1]
        band.append(piece)
    if band:
        yield band


def _mos_pieces(masks):
    pieces = []
    for k, polygons in masks.items():
        for p in polygons:
            b = p.bbox()
            pieces.append((b.left, b.right, b.bottom, b.top, k, p))
    return pieces


def _mostly_unique(masks, contacts, gap):
    """Can we prove that over half of all polygons are in groups with no translated match?"""
    def size(piece):
        x0, x1, y0, y1, layer, _ = piece
        return layer, x1 - x0, y1 - y0

    cuts = contacts.non_squares()
    pieces = _mos_pieces({"GC": masks["GC"], "WN": masks["WN"], "CO": cuts.each()})
    counts = Counter(map(size, pieces))

    def unique(piece):
        # GC and WN are complete. No omitted square CO has unequal spans.
        layer, w, h = size(piece)
        return (layer != "CO" or w != h) and counts[layer, w, h] == 1

    # Adding polygons can join bands but cannot split them. A group with a
    # unique polygon has to stay, along with everything that joins it.
    fixed = 0
    rows, tops = [], []
    for row in _mos_bands(pieces, 2, gap):
        left, right = [], []
        for group in _mos_bands(row, 0, gap):
            if any(map(unique, group)):
                fixed += sum(p[4] != "CO" for p in group)
                left.append(group[0][0] - gap)
                right.append(max(p[1] for p in group) + gap)
        if right:
            rows.append((row[0][2] - gap, left, right))
            tops.append(max(p[3] for p in row) + gap)

    # If few sampled polygons are fixed, group all masks without a separate pass over CO.
    if 2 * fixed <= len(pieces):
        return False
    # Use all five masks, including the omitted active areas and square cuts.
    # Exactly half can still meet the threshold for representative checks.
    half = sum(map(len, masks.values())) // 2
    if fixed > half:
        return True
    if fixed + len(masks["CO"]) <= half:
        return False
    if len(rows) == 1 and len(rows[0][1]) == 1:
        bottom, left, right = rows[0]
        b = contacts.bbox()
        if left[0] <= b.left and b.right <= right[0] and bottom <= b.bottom and b.top <= tops[0]:
            return True

    # Count each whole cut at most once, including the non-square ones.
    # Its left and bottom bounds suffice to prove membership in both bands.
    for cut in masks["CO"]:
        b = cut.bbox()
        i = bisect_left(tops, b.bottom)
        if i == len(rows):
            continue
        bottom, left, right = rows[i]
        j = bisect_left(right, b.left)
        if bottom <= b.bottom and j < len(left) and left[j] <= b.left:
            fixed += 1
            if fixed > half:
                return True
    return False


def _mos_groups(masks, gap):
    """Split whole polygons by bounds. Keep candidates that could halve the polygon count."""
    pieces = _mos_pieces(masks)
    # Size and sums of relative coordinates can rule out a match cheaply.
    # Only exact polygon equality in _repeated_masks can establish one.
    sizes = {}
    for row in _mos_bands(pieces, 2, gap):
        for group in _mos_bands(row, 0, gap):
            x, y = group[0][0], min(piece[2] for piece in group)
            total = sum(p[0] + p[1] + p[2] + p[3] for p in group) - 2 * len(group) * (x + y)
            size = len(group), max(p[1] for p in group) - x, max(p[3] for p in group) - y, total
            sizes.setdefault(size, []).append((x, y, group))
    return sizes.values() if 2 * sum(size[0] for size in sizes) <= len(pieces) else ()


def _spacing_poly(r):
    """Keep the edges of an already merged gate for GA.AN and GA.AP."""
    gc, gr = r["GC"], r["GR"]
    if (gr.is_empty() and gc.merged_semantics and gc.is_merged()
            and all(r[k].non_rectilinear().is_empty() for k in ("GC", "AN", "AP"))
            and not any(p.holes() or p.prop_id for p in gc.each())):
        # Otherwise the separation check re-merges the primary polygons in
        # every search window. Only change a private copy. Keep the original
        # local clipping and rounding for diagonal edges.
        gate = gc.dup()
        gate.merged_semantics = False
        return gate
    return gc + gr


def _standard_cuts(cuts, size):
    # A square CO can be clipped by active. Check the actual intersection.
    # Different properties can keep touching cuts apart on merge.
    return (cuts.merged_semantics and cuts.is_merged() and cuts.non_squares().is_empty()
            and cuts.with_bbox_width(size, True).is_empty()
            and not any(p.prop_id for p in cuts.each()))


class _Diffusions:
    """One classification of the active polygons for a single pass of the MOS rules."""

    def __init__(self, regions):
        self.regions, self.parts, self.active = regions, {}, None

    def split(self, layer):
        # Read the layers even on a hit. Each rule records its own dependencies in Reads.
        region, gate = self.regions[layer], self.regions["GC"]
        if layer not in self.parts:
            self.parts[layer] = region.split_interacting(gate)
        return self.parts[layer]

    def ordinary(self):
        pm, nm = self.split("AP")[0], self.split("AN")[0]
        well, esd = self.regions["WN"], self.regions["ESD"]
        if self.active is None:
            self.active = ((pm & well) + (nm - well)) - esd
        return self.active


class DeviceRules(ProcessRules):
    """Device dimensions, resistors, capacitors and the TapeOut policy.

    Each expression follows the deck's own derived layers, so that a boundary
    is decided by the same KLayout operation. Lengths are in µm.
    """
    def _channel_sizes(self, active, channel, code, layer, width, length, gate):
        for suffix, other, (low, high), name in ((".WM", active - gate, width, "channel width W"),
                                                 (".LM", gate - active, length, "channel length L")):
            yield from self._extent(code + suffix, layer, channel, other, low, high, name)

    def _extent(self, code, layer, first, second, low, high, name):
        """run.drc's sep(..., projecting < low) and projecting > high."""
        check = pya.Region.separation_check
        step = self._u(0.1)
        for limit, lo, hi, side in ((low, 0, self._u(low), "min"), (high, self._u(high) + 1, None, "max")):
            args = (False, pya.Region.Projection, None, lo, hi)
            for pair in check(first, second, step, *args).each():
                size = pair.first.to_dtype(self.dbu).length()
                sign, action = ("<", "Increase") if side == "min" else (">", "Reduce")
                msg = f"{code} {name} {size:.10g} {sign} {limit:g} µm. {action} it to {limit:g} µm"
                yield Violation(code, msg, layer, pair.bbox(), edges=(pair.first.dup(),), kind=side,
                                limit=("≥" if side == "min" else "≤", limit, size))

    @rule_part
    def _device_sizes(self, r):
        gc = r["GC"]
        if not gc.is_empty():
            ordinary = gc - r["ESD"]
            for layer in ("AP", "AN"):
                channel = r[layer] & ordinary
                if not channel.is_empty():
                    yield from self._channel_sizes(r[layer], channel, layer, layer, (3.4, 60), (1, 30), gc)
        yield from self._resistor(r, "AR")
        yield from self._resistor(r, "GR")
        if not r["AR"].is_empty():
            yield from self._resistor_guard(r)

    def _resistor(self, r, layer):
        """RR on AR and RS on GR. Both are extracted from their contacts."""
        body, co = r[layer], r["CO"]
        if body.is_empty():
            return
        rr = layer == "AR"
        code, name = ("RR", "diffusion resistor") if rr else ("RS", "poly resistor")
        cuts = (co & body).merged()
        wide = (body - cuts.sized(self._u(2))).sized(self._u(2))
        raw = wide & body
        ends = body - raw
        if rr:
            groups, counted = cuts, co
        else:
            # Contacts at the 1 µm minimum space count as one long contact.
            groups = counted = cuts.sized(self._u(.5)).sized(-self._u(.5))
        crowded = ends.interacting(counted, 2)
        for poly in ((co if rr else groups) & crowded).each_merged():
            yield self._polygon_fault("EXT.CO" if rr else "EXT.CRS", f"More than one contact group on one end of "
                                      f"the {name}. Keep one per end" + ("" if rr else ", 1 µm between its cuts"),
                                      "CO", poly)
        for poly in raw.non_rectangles().each():
            yield self._polygon_fault("EXT." + code, f"The {name} body is not a rectangle, so its value cannot be "
                                      "read. Check the contact position and enclosure", layer, poly)
        valid = raw.rectangles().not_interacting(crowded)
        if valid.is_empty():
            return
        for poly in valid.space_check(self._u(_RESISTOR_SPACE)).each() if not rr else ():
            yield self._gauge("GR.S1", layer, "space", poly, _RESISTOR_SPACE)
        low, high = (13, 100) if rr else (20, 100)
        yield from self._extent(layer + ".W1", layer, valid, body - valid, 2.8 if rr else 4, 20, "resistor width")
        yield from self._extent(layer + ".L1", layer, valid, wide - valid, low, high, "resistor length")

        def sized(widths):
            sides = valid.edges().inside_part(body)
            result = pya.Region()
            for um in widths:
                result += valid.interacting(sides.with_length(self._u(um), False), 2)
            return result

        widths = _RR_WIDTHS if rr else _RS_WIDTHS
        narrow = sized(widths[:1])
        known = narrow + sized(widths[1:])
        for poly in (valid.outside(known) if rr else valid - known).each_merged():
            choices = ", ".join(f"{w:g}" for w in widths)
            yield self._polygon_fault(code + ".SZ", f"{code}.SZ no model for this {name} width. "
                                      f"Use {choices} µm", layer, poly)
        yield from self._loose_ends(layer, name, groups if rr else groups - crowded,
                                    body.interacting(valid))
        if not rr:
            sides = body.edges().interacting(valid.edges())
            yield from self._fixed_sides("CO.GS", groups, sides, 1.5)
            for poly in groups.non_rectangles().each():
                yield self._polygon_fault("CO.RT", "Arrange the resistor contacts as one rectangle", "CO", poly)
            return
        tips = body.edges().not_interacting(raw.edges()).with_angle(pya.Edges.OrthoEdges, False)
        for pair in cuts.edges().enclosed_check(tips, self._u(1.5), False, pya.Edges.Projection).each():
            yield self._gauge("CR.AT", "CO", "enclosure", pair, 1.5)
        for kinds, side_code, margin in ((narrow, "CR.ASN", .9), (sized(widths[1:]), "CR.ASW", 1.2)):
            inner = co & body.covering(kinds)
            if inner.is_empty():
                continue
            yield from self._fixed_sides(side_code, inner, body.edges().interacting(kinds.edges()), margin)
            if side_code == "CR.ASN":
                yield from self._fixed_cuts("CR.W3", inner, 1)
                continue
            for poly in inner.each_merged():
                length = max(poly.bbox().width(), poly.bbox().height())
                if not self._u(1.6) <= length <= self._u(17.6):
                    yield self._polygon_fault("CR.W2", f"CR.W2 contact length {length*self.dbu:g} µm. "
                                              "Use 1.6 to 17.6 µm", "CO", poly)

    def _fixed_sides(self, code, cuts, sides, um):
        """Two sides of each cut must be exactly this far inside the device edge."""
        rows = sides.extended_in(self._u(um)).edges()
        for edge in cuts.edges().not_interacting(rows).each():
            msg = f"{code} contact is not exactly {um:g} µm from the resistor side. Center or resize it"
            yield Violation(code, msg, "CO", edge.bbox(), edges=(edge.dup(),))

    def _loose_ends(self, layer, name, cuts, body):
        # 02_Device.drc: 2.0 < enclosed < 13.0. The first edges closer than
        # 13 µm, less every edge within 2 µm.
        if cuts.is_empty() or body.is_empty():
            return
        op = pya.CompoundRegionOperationNode
        other = op.new_secondary(body)
        near = op.new_edge_pair_to_first_edges(op.new_enclosed_check(other, self._u(13)))
        close = op.new_edges(op.new_enclosed_check(other, self._u(2) + 1))
        node = op.new_geometrical_boolean(op.GeometricalOp.Not, near, close)
        for edge in cuts.complex_op(node).each():
            yield Violation("EXT." + layer, f"Contact is more than 2 µm from the edge of the {name}, so the device "
                            "cannot be recognized. Move or enlarge it", "CO", edge.bbox(), edges=(edge.dup(),))

    def _resistor_guard(self, r):
        body, gc = r["AR"], r["GC"]
        well = r["WN"].covering(body)
        ring = gc & well
        holes = ring.holes()
        for poly in (body - holes).each_merged():
            yield self._polygon_fault("GC.R1", "Surround the resistor with a closed GC ring inside its well",
                                      "AR", poly)
        op = pya.CompoundRegionOperationNode
        other, limit = op.new_secondary(gc), self._u(1)
        projection = (False, pya.Region.Projection)
        node = op.new_join([
            op.new_edge_pair_to_first_edges(op.new_separation_check(other, limit, *projection)),
            op.new_edge_pair_to_first_edges(op.new_separation_check(other, limit + 1, *projection, negative=True))])
        for edge in body.extents().complex_op(node).each():
            yield Violation("AR.GC", "AR.GC keep the GC ring exactly 1 µm from the resistor", "AR",
                            edge.bbox(), edges=(edge.dup(),))
        for poly in (body & gc).each():
            yield self._overlap("AR.GC", "AR", poly, "Keep the GC ring exactly 1 µm away")
        for poly in (gc & holes.sized(self._u(2)) & r["CO"]).each_merged():
            yield self._polygon_fault("GC.R3", "Move the contact away from the GC ring's inner 2 µm", "CO", poly)

    def _floating_guards(self, r):
        """GC.R2: the ring around a resistor needs a wire to its own well."""
        if r["AR"].is_empty():
            return
        wn = r["WN"]
        well = wn.covering(r["AR"])
        ring = r["GC"] & well
        if ring.is_empty():
            return
        # 03_Electrical.drc connects short resistors and splits diffusion at
        # gates and at the ESD mask. Different types touch without contact.
        graph = {k: r[k].dup() for k in ("GC", "CO", "M1", "V1", "M2", "AR", "GR", "WN")}
        graph["WR"] = well
        graph["GP"], graph["GN"] = r["AN"] & wn, r["AP"] - wn
        for key, active in (("P", r["AP"] & wn), ("N", r["AN"] - wn)):
            graph["SD" + key] = active - r["GC"] - r["ESD"]
            graph["SE" + key] = (active - r["GC"]) & r["ESD"]
        graph["pad"] = (r["M2"] & r["PO"]).sized(self._u(_PAD_EXPANSION))
        ext = pya.LayoutToNetlist("guards", self.dbu)
        for name, region in graph.items():
            ext.register(region, name)
            ext.connect(region)
        for a, b in (("GC", "CO"), ("CO", "M1"), ("M1", "V1"), ("V1", "M2"), ("M2", "pad"),
                     ("WN", "GP"), ("WR", "GP"), *((k, "CO") for k in graph if k not in (
                         "GC", "CO", "M1", "V1", "M2", "WN", "WR", "pad"))):
            ext.connect(graph[a], graph[b])
        ext.connect_global(graph["GN"], "VSS")
        ext.extract_netlist()
        for poly in (ring - ext.antenna_check(graph["WR"], graph["GC"], 0.0)).each_merged():
            yield self._polygon_fault("GC.R2", "Connect the GC ring to its own N-well through a contact and M1",
                                      "GC", poly)

    def _esd_sizes(self, r, pm, nm):
        co, gc = r["CO"], r["GC"]
        active = pm + nm
        for code, layer, region in (("APE", "AP", pm), ("ANE", "AN", nm)):
            if region.is_empty():
                continue
            yield from self._channel_sizes(region, region & gc, code, layer, (11, 60), (2, 30), gc)
            sides = region.edges().not_interacting(gc).with_angle(pya.Edges.OrthoEdges, False)
            for pair in (co & active).edges().enclosed_check(sides, self._u(4), False, pya.Edges.Projection).each():
                yield self._gauge("COE." + layer + "T", "CO", "enclosure", pair, 4)
        cuts = co & active
        if cuts.is_empty():
            return
        for pair in cuts.isolated_check(self._u(1.6)).each():
            yield self._gauge("COE.SE", "CO", "space", pair, 1.6, exact=True)
        sides = active.edges().interacting(gc)
        supports = (cuts.edges().enclosed_check(sides, self._u(5.1) + 1, False, pya.Edges.Projection).polygons()
                    + cuts.space_check(self._u(1.6) + 1, False, pya.Region.Projection).polygons())
        supports.merged_semantics = False
        for cut in cuts.not_interacting(supports, 2).each():
            yield Violation("COE.SE", "COE.SE ESD contact row is incomplete. Space 3 µm cuts by exactly 1.6 µm "
                            "from end to end", "CO", cut.bbox())

    @rule_part
    def _mos_tapeout(self, r, diff):
        """ERMP08/11 and ERMN09/12 of 04_TapeOut.drc on one MOS polarity each."""
        poly, co = r["GC"] + r["GR"], r["CO"]
        if co.is_empty() or r["GC"].is_empty():
            return
        outside = co.outside(poly)
        for layer, active, space_code, gate_code in (
                ("AP", diff.split("AP")[0] & (r["WN"] - r["ESD"]), "ERMP08", "ERMP11"),
                ("AN", diff.split("AN")[0] - r["WN"] - r["ESD"], "ERMN09", "ERMN12")):
            cuts = outside.inside(active)
            if cuts.is_empty():
                continue
            gate, half = poly & active, self._u(.5)
            islands = active - gate
            rows = cuts.sized(half).sized(-half)
            for corners, limit in ((4, 8), (6, 10)):
                sides = pya.Region([p for p in islands.each_merged() if p.num_points() == corners])
                gaps = pya.Region([p for p in (sides - rows).each_merged() if p.num_points() > limit])
                for part in (islands.overlapping(gaps) - gaps).each_merged():
                    yield self._polygon_fault(space_code, f"{space_code} contacts on one {layer} source or drain are "
                                              "split into groups. Space them by exactly 1 µm", "CO", part)
            for pair in cuts.space_check(self._u(1)).each():
                yield self._gauge(space_code, "CO", "space", pair, 1, exact=True)
            projection = (False, pya.Region.Projection)
            exact = (cuts.separation_check(gate, self._u(1.01), *projection).polygons()
                     - cuts.separation_check(gate, self._u(.99), *projection).polygons())
            for cut in cuts.not_interacting(exact).each():
                yield self._polygon_fault(gate_code, f"{gate_code} contact is not 1 µm from the gate. "
                                          "Move it to exactly 1 µm", "CO", cut)

    @rule_part
    def _cap_tapeout(self, r):
        """ERCSIO13/16. Inside the well the deck's nsd is exactly its cl layer."""
        if r["AC"].is_empty():
            return
        zone = r["WN"].covering(r["AC"]).sized(self._u(1.5))
        poly = (r["GC"] + r["GR"]) & zone
        diff = r["AN"] + r["AP"] + r["AC"] + r["AR"]
        close = poly.enclosed_check(diff, self._u(1.4)).polygons()
        half = self._u(.7)
        for part in (close + (poly - diff).sized(-half).sized(half)).each_merged():
            yield self._polygon_fault("ERCSIO13", "ERCSIO13 keep GC exactly 1.4 µm around the capacitor", "GC", part)
        plate = r["AC"].sized(self._u(1.4)).merged()
        plate.snap(self.grid, self.grid)
        for part in (poly ^ (plate & zone)).each_merged():
            yield self._polygon_fault("ERCSIO16", "ERCSIO16 GC does not match the capacitor outline. "
                                      "Extend it exactly 1.4 µm on every side", "GC", part)

    def _cap_ring(self, r):
        """ERCSIO06: the opening of the M1 ring on the capacitor's AN ring."""
        if r["AC"].is_empty() or r["M1"].is_empty():
            return
        zone = r["WN"].covering(r["AC"]).sized(self._u(1.5))
        diff = r["AN"] + r["AP"] + r["AC"] + r["AR"]
        poly = (r["GC"] + r["GR"]) & zone
        metal = r["M1"] & zone
        ring = metal.not_overlapping(poly) & (diff.inside(zone) - poly)
        for gap in (diff.interacting(zone).interacting(ring) - ring).each_merged():
            size = max(gap.bbox().width(), gap.bbox().height())
            if abs(size - self._u(10)) > 1:
                yield self._polygon_fault("ERCSIO06", f"ERCSIO06 capacitor ring opening {size*self.dbu:g} µm. "
                                          "Leave exactly 10 µm without M1", "M1", gap)

    def _metal_tapeout(self, r, changed):
        """ER1402 and ER1903/1904, measured on the drawn metal."""
        if "M1" in changed:
            metal = r["M1"]
            wide = self.wide_region("M1", metal)
            if not wide.is_empty():
                for pair in metal.separation_check(
                        wide, self._u(2), shielded=False,
                        zero_distance_mode=pya.Region.IncludeZeroDistanceWhenOverlapping).each():
                    yield self._gauge("ER1402", "M1", "space", pair, 2, spacing=True)
        half = self._u(_MAX_METAL_WIDTH / 2)
        for layer, code in (("M1", "ER1903"), ("M2", "ER1904")):
            if layer not in changed or eroded(r[layer], half).is_empty():
                continue
            frame = r["PO"].holes() - (r["AN"] + r["AP"] + r["AC"] + r["AR"]).holes()
            metal = r[layer].not_overlapping(frame) - r["PO"]
            if layer == "M1":
                metal -= r["WN"].covering(r["AC"]).sized(self._u(1.5))
            for core in eroded(metal, half).each_merged():
                yield self._polygon_fault(code, f"{code} {layer} is wider than 45 µm. Split it or add a slot",
                                          layer, core)

    @rule_part
    def _pad_tapeout(self, r, changed):
        """ER1811/1812. Ordinary vias next to an opening count as pad vias."""
        pads = r["PO"].overlapping(r["V1"])
        if pads.is_empty() or not any(k in changed for k in ("M1", "V1", "M2")):
            return
        both = r["M1"] & r["M2"]
        body = pads & both
        # The deck picks one margin for the whole layout.
        margin = 10 if (pads.sized(self._u(10)) - both.overlapping(body)).is_empty() and self._roomy_pads else 5
        zone = body.sized(self._u(margin))
        cuts = r["V1"] & zone
        for layer, code in (("M1", "ER1811"), ("M2", "ER1812")):
            if layer not in changed and "V1" not in changed:
                continue
            for pair in r[layer].overlapping(zone).enclosing_check(cuts, self._u(15)).each():
                yield self._gauge(code, layer, "enclosure", pair, 15)

    @cached_property
    def _roomy_pads(self):
        r = self.layers
        pads = r["PO"].overlapping(r["V1"])
        both = r["M1"] & r["M2"]
        return (pads.sized(self._u(10)) - both.overlapping(pads & both)).is_empty()


class _Reads:
    """The layers of a layout, noting which of them a check has looked at."""

    def __init__(self, layers):
        self.layers, self.used = layers, set()

    def __getitem__(self, layer):
        self.used.add(layer)
        return self.layers[layer]


class Rules(DeviceRules):
    _mos_result = None
    _preview_mos = None
    _gate_result = None
    _gate_sites = {}
    _afloat = None  # GC without a discharge path, see _joined_gates().

    completion_rules = frozenset(("GA.CO", "GC.ANT"))
    body_layers = {"PTAP": "P+ tap", "WN": "N well"}
    remote_rules = completion_rules | {"GC.R2"}  # Follow wires through the whole layout.
    role_contacts = ("CO",)  # Also decide a role, see active_roles.
    role_cuts = frozenset(("GC", "WN"))  # Split diffusion, see active_roles.
    scope_masks = frozenset(("SCRB", "PO"))
    keepout_layers = "M1", "M2", "GC"  # See path_keepout.
    grid_rule = "ERR01"
    terminal_masks = {**dict.fromkeys(("M1", "V1", "M2"), ("PO",)),
                      **dict.fromkeys(("CO", "GC"), ("AN", "AP", "AR", "AC", "GR"))}
    local_layers = frozenset(("M1", "V1", "M2", "CO"))
    role_masks = {"NTAP": "AN", "PTAP": "AP"}
    split_masks = {"AN": ("GC", "WN"), "AP": ("GC", "WN", "CO")}
    code_layers = {"GA": ("GC",), "DN": ("AN",), "DP": ("AP",), "AA": ("AN", "AP"), "CX": ("AC", "WN"),
                   "M1P": ("M1", "PO"), "M2P": ("M2", "PO")}
    antenna_bridges = (("AR", "CO"), ("GR", "CO"))
    whole_masks = ("V1", "CO", "AR", "GR", "AC")
    shape_layers = ("AC", *_AC_EDGES)

    _click_layers = frozenset(("M1", "V1", "M2", "CO", "GC", "AN", "AP", "WN", "AR", "AC", "GR", "ESD"))

    def click_context(self, layer, region, context, find):
        if self.tech is not TR1UM or layer not in self._click_layers or self._die is not None:
            return None
        near = dict(context({layer: region}))
        # Diffusion belongs to a net only between its gates, and a well has the
        # rules of the resistor or capacitor inside it. Both can be far away.
        # A drawing that turns a well into another kind brings new rules to all of
        # it, and to everything within the largest spacing of a well.
        turns = layer in ("WN", "AR", "AC")
        inside, reach = (tuple(near), self._u(14)) if turns else (("AR", "AC"), 0)
        for owners, needed in ((("AN", "AP"), ("GC", "WN", "ESD")), (("WN",), inside)):
            margin = reach if owners == ("WN",) else 0
            boxes = [p.bbox().enlarged(margin) for k in owners for p in near[k].each()]
            if boxes:
                for k in needed:
                    near[k] = (near[k] + find(k, boxes)).merged()
        if layer in self.role_cuts and not (near["AN"] + near["AP"]).interacting(region).is_empty():
            # Each piece of the cut diffusion keeps the net of its own contacts,
            # which can be far away. This can also change a device of the schematic.
            return None
        if layer not in ("M1", "V1", "M2"):
            # One valid resistor activates the contact rules on all others.
            for k in ("AR", "GR"):
                if (layer == k or not near[k].is_empty()) and near[k].count() != self.layers[k].count():
                    return None
        if not near["PO"].is_empty():
            return None
        return near

    def isolated_metal(self, layer, window, index):
        # A closed SCRB ring adds a cross-boundary spacing check.
        if self.tech is not TR1UM or layer not in ("M1", "M2") or self._die is not None:
            return False
        # Neither metal has a global connection. Only V1 and CO connect
        # layers. Even a distant pad opening or pad cut can constrain metal.
        for name in ("V1", "CO", "AC", "PTECT", "PO"):
            search = self.pad_window(window) if name in ("PO", "V1") else window
            if next(index[name].each_touching(search), None) is not None:
                return False
        return True

    def guard_masks(self):
        r = self.layers
        if r["AR"].is_empty():
            return {}
        well = r["WN"].covering(r["AR"])
        return {"AR": r["AR"], "WN": well, "GC": r["GC"].interacting(well)}

    def wired_device_drc(self):
        return self._floating_guards(self.layers)

    def decided_near(self, areas, connected):
        # Contacts are what makes a resistor valid, and one valid resistor
        # activates the contact rules on all others. GA.CO joins GC and GR.
        return "CO" not in areas or connected["GR"].is_empty() and connected["AR"].is_empty()

    def beyond(self, bounds):
        if self.layers["PO"].is_empty():
            return {}
        # One margin for all pads, and frames that exempt the metal inside.
        if (next(self._pad_sites.each_touching(bounds.enlarged(self._u(_PAD_SPACE))), None) is not None
                or not self._openings.is_empty()):
            return None
        return {"_roomy_pads": self._roomy_pads}

    @cached_property
    def _openings(self):
        return self.layers["PO"].holes()

    @staticmethod
    def lvs_boundaries(layout, cells):
        """Whole-layout extents with the temporary layers of 02_Device.drc."""
        def region(cell, name):
            index = layout.find_layer(*LAYERS[name])
            return pya.Region() if index is None else pya.Region(cell.begin_shapes_rec(index))

        def enlarged(cell, name, distance):
            index = layout.find_layer(*LAYERS[name])
            box = pya.Box() if index is None else cell.bbox_per_layer(index)
            return box if box.empty() else box.enlarged(distance)

        # RSW and ARW survive extraction. CO.sized(5.2) (ESD) and the
        # later V1.sized(2.2-1.dbu) (guard ring) can be collected before
        # KLayout snapshots the internal cell boxes. Only allow observed
        # lifetimes, consistently across all circuits in the same run.
        base, vias, contacts = {}, {}, {}
        margin = round(2.0 / layout.dbu)
        for cell in cells:
            box = cell.bbox()
            for name in ("GR", "AR"):
                active = region(cell, name)
                if not active.is_empty():
                    cuts = (region(cell, "CO") & active).sized(margin)
                    box = box + (active - cuts).sized(margin).bbox()
            base[cell.name] = box
            vias[cell.name] = box + enlarged(cell, "V1", round(2.2 / layout.dbu) - 1)
            contacts[cell.name] = vias[cell.name] + enlarged(cell, "CO", round(5.2 / layout.dbu))
        return base, vias, contacts

    @cached_property
    def _die(self):
        # Use the complete recursive mask, never a cursor window.
        return self._die_inside(self.layers["SCRB"])

    @staticmethod
    def _die_inside(mask):
        # 00_Layers.drc: with no closed ring the deck clips nothing.
        if mask.is_empty():
            return None
        mask = mask.dup().remove_properties().merged()
        holes = mask.holes()
        return None if holes.is_empty() else holes - mask

    @cached_property
    def _wells(self):
        # 02_Device.drc selects complete merged wells covering whole active
        # polygons. A partial intersection or a nearby device is insufficient.
        return self._well_roles(self.layers)

    @staticmethod
    def _well_roles(r):
        wn = r["WN"]
        wr = wn.covering(r["AR"])
        wc = wn.covering(r["AC"])
        return {"WN": wn, "WR": wr, "WC": wc, "M": wn - wc - wr}

    def needs_snap_replay(self, layer, bounds):
        # The shrink/expand test can depend on a full lead width beyond
        # the 14 µm band, even when the proposed edge is outside the band.
        return (layer in ("M1", "M2") and not self.layers["PO"].is_empty()
                and next(self._pad_sites.each_touching(bounds.enlarged(self._u(40))), None) is not None)

    def correction_minimum(self, fault):
        layer = fault.layer
        if layer not in ("M1", "M2"):
            return None
        if fault.rule == layer + ".PO":
            return self._u(_PAD_EXPANSION)
        if fault.rule == layer + ".V1P":
            return self._u(_PAD_CUT_ENCLOSURE)
        if fault.rule == layer + "P." + layer:
            return self._u(_PAD_CLEARANCE)
        if fault.rule == layer + "P.PE" and len(fault.residual) == 4:
            # Only propose a width for a rectangular residual. The deck's
            # constrained growth, not a bounding box, decides acceptance.
            if all(x == u or y == v for x, y, u, v in fault.residual):
                return self._u(40)
        return None

    def width_code(self, layer):
        return layer + ".W1"

    @staticmethod
    def _diode(layer, active, gate, well):
        ungated = active.not_interacting(gate)
        return ungated - well if layer == "AN" else ungated & well

    def snap_layers(self, layer):
        names = super().snap_layers(layer) | {other for _, _, _, other in _SNAP_LIMITS.get(layer, ())}
        if layer == "WN":
            names.update(("AP", "AN", "AR", "AC"))
        elif layer in ("AP", "AN"):
            names.add("WN")
        return names

    def snap_limits(self, layer, bounds):
        for rule, relation, um, other in _SNAP_LIMITS.get(layer, ()):
            yield rule, relation, self._u(um), other
        if layer == "WN":
            # The resistor or capacitor inside a well selects its rules.
            role = next((well for well, k in (("WR", "AR"), ("WC", "AC"))
                         if any(p.bbox().inside(bounds) for p in self.layers[k].each())), "M")
            for rule, a, b, um in _WELL_PAIRS:
                if role in (a, b):
                    yield rule, "space", self._u(um), b if role == a else a
            for rule, inner, outer, um in _WELL_ENCLOSURES:
                # An AR or AC that is still outside will select the role.
                if outer in (role, "WN") or inner in ("AR", "AC"):
                    yield rule, "cover", self._u(um), inner
            for inner, um in _WELL_EXTERNAL:
                yield "WN." + inner, "space", self._u(um), inner
        elif layer in ("AP", "AN"):
            for rule, inner, outer, um in _WELL_ENCLOSURES:
                if inner == layer:
                    yield rule, "inside", self._u(um), outer
            yield "WN." + layer, "space", self._u(dict(_WELL_EXTERNAL)[layer]), "WN"
            if self._new_diode(layer, bounds):
                yield "DP.AP" if layer == "AP" else "DN.AN", "space", self._u(_DIODE_ACTIVE_SPACE), "M" + layer[1]
        elif layer == "PO" and not 0 < max(bounds.width(), bounds.height()) < self._u(70):
            # The first corner of a box can still become a bonding pad.
            yield "PP.S1", "space", self._u(_PAD_SPACE), "PP"

    def _new_diode(self, layer, bounds):
        """Whether an active area drawn here is a diode for the rules: it has no gate yet, and it is no tap."""
        well = any(p.bbox().touches(bounds) for p in self.layers["WN"].each())
        return well == (layer == "AP") and self.layers["GC"].interacting(pya.Region(bounds)).is_empty()

    def move_spacings(self):
        """Yield (rule, moved layer, other layer, distance) that a moved device keeps, for snapping only."""
        layers = "M1", "M2", "GC", "GR", "AN", "AP", "AR", "AC"
        for layer in layers:
            for rule, relation, um, other in _SNAP_LIMITS[layer]:
                if relation == "space" and other in layers:
                    yield rule, layer, other, self._u(um)
        for poly in ("GC", "GR"):
            for active in ("AN", "AP"):
                yield "GA." + active, poly, active, self._u(_GATE_ACTIVE_SPACE)
                yield "GA." + active, active, poly, self._u(_GATE_ACTIVE_SPACE)
        for rule, diode, gated in (("DN.AN", "DN", "MN"), ("DP.AP", "DP", "MP")):
            yield rule, diode, gated, self._u(_DIODE_ACTIVE_SPACE)
            yield rule, gated, diode, self._u(_DIODE_ACTIVE_SPACE)
        yield "GR.S1", "RS", "RS", self._u(_RESISTOR_SPACE)
        yield "PO.S1", "PO", "PO", self._u(_OPENING_SPACE)
        yield "PP.S1", "PP", "PP", self._u(_PAD_SPACE)

    shared_layers = "AN", "AP"  # Active areas that two devices can have in common.
    move_masks = {"DN": "AN", "MN": "AN", "DP": "AP", "MP": "AP", "RS": "GR", "PP": "PO"}

    def move_mask(self, name, region, find, still=False):
        """The same roles as in 02_Device.drc."""
        if name == "PP":
            return self._bonding(region)
        if name == "RS":
            return self._resistor_bodies(region, find("CO"))
        if name.endswith("N"):
            region = region.outside(find("WN"))
        elif still:
            region = region.interacting(find("WN"))  # A device moves within the well, not into it.
        gate = find("GC")
        return region.interacting(gate) if name.startswith("M") else region.not_interacting(gate)

    def _bonding(self, openings):
        return openings.with_bbox_max(self._u(70), None, False)

    def _resistor_bodies(self, poly, contacts):
        long = (poly - (contacts & poly).sized(self._u(2))).sized(self._u(2))
        return (long & poly).merged().rectangles()

    well_layers = "AN", "AP", "AR", "AC"

    def well_areas(self, find):
        """Yield (layer, area, whether it can be in a well, whether it can be outside) of what is in no well of its own."""
        wells, waiting = find("WN"), _waiting(find)
        for layer in self.well_layers:
            areas = find(layer).not_interacting(wells)
            # An NMOS is never in a well, and a PMOS, a resistor and a capacitor always.
            fixed = areas.interacting(find("GC") if layer == "AN" else waiting if layer == "AP" else areas)
            for poly in fixed.each():
                yield layer, poly, layer != "AN", layer == "AN"
            for poly in areas.not_interacting(fixed).each():
                yield layer, poly, True, True

    def well_enclosure(self, layer, role):
        """The (rule, distance) by which a well of this role reaches beyond an area, or None if it cannot hold it."""
        if layer in ("AR", "AC") and role == "M":
            role = {"AR": "WR", "AC": "WC"}[layer]  # It gives a well without a transistor its role.
        return next(((rule, self._u(um)) for rule, inner, outer, um in _WELL_ENCLOSURES
                     if inner == layer and (outer == role or outer == "WN" and role == "M")), None)

    def well_clearance(self, layer):
        """The spacing (rule, distance) between a well and an area outside."""
        return "WN." + layer, self._u(dict(_WELL_EXTERNAL)[layer])

    def well_role(self, well, find):
        well = pya.Region(well)
        return next((role for role, layer in (("WR", "AR"), ("WC", "AC")) if not well.covering(find(layer)).is_empty()), "M")

    def well_space(self, a, b):
        """The spacing (rule, distance) between two wells."""
        return next((rule, self._u(um)) for rule, x, y, um in _WELL_PAIRS if {x, y} == {a, b})

    def snap_mask(self, name):
        if name in self.move_masks:
            if name not in self._role_masks:
                self._role_masks[name] = self.move_mask(
                    name, self.layers[self.move_masks[name]], self.layers.__getitem__, True)
            return self._role_masks[name]
        return self._wells[name] if name in self._wells else super().snap_mask(name)

    def snap_holds(self, layer, other, polygon):
        # An NMOS is never in a well. An active area without a gate can be its tap.
        return (layer, other) != ("WN", "AN") or all(p != polygon for p in self.snap_mask("MN").each_merged())

    def drawn_layer(self, mask):
        return "WN" if mask in self._wells else super().drawn_layer(mask)

    @cached_property
    def _role_masks(self):
        return {}

    def snap_width(self, layer, bounds):
        if layer in ("AP", "AN") and self._new_diode(layer, bounds):
            return self._u(_DIODE_WIDTH)
        width = 10 if layer == "PO" else _DEVICE_LIMITS.get(layer, (0,))[0]
        return self._u(width) if width else super().snap_width(layer, bounds)

    # Rows line up on their rails, wells and active areas.
    instance_layers = ("M1", "M2", "GC", "WN", "AN", "AP")
    contact_masks = ("WN", "AN", "AP", "AR", "AC", "GC", "GR")

    def wire_exclusions(self):
        # Poly over diffusion and contacts on diffusion belong to a hand-drawn device.
        active = self.layers["AN"] + self.layers["AP"]
        return {"GC": active, "CO": active}

    def partial_spacing(self, layer):
        if layer == "WN":
            rule, _, _, um = _ORDINARY_WELLS
            return rule, self._u(um)
        if layer in self.tech.routing:
            return layer + ".S1", self.rules[layer].space

    def partial_limits(self, layer, source, faults=()):
        if layer != "WN":
            yield from super().partial_limits(layer, source)
            if layer in ("M1", "M2") and not self.layers["PO"].is_empty():
                opening = self.layers["PO"]
                selected = pya.Region(source)
                metal = self.layers[layer].interacting(selected)
                yield layer + ".PO", -self._u(_PAD_EXPANSION), opening.interacting(metal)
                cuts = self.layers["V1"].interacting(opening).interacting(metal)
                yield layer + ".V1P", -self._u(_PAD_CUT_ENCLOSURE), cuts
                pads = (self.layers[layer] & opening).sized(self._u(_PAD_EXPANSION))
                yield layer + "P." + layer, self._u(_PAD_CLEARANCE), pads
            for code, _, inner, outer, um in _VIA_ENCLOSURES:
                if layer == outer and any(f.rule == code for f in faults):
                    yield code, -self._u(um), self.layers[inner].inside(pya.Region(source))
            if layer == "GC" and not self._wells["WC"].is_empty():
                if not self._non_cap_poly(self.layers).overlapping(pya.Region(source)).is_empty():
                    yield "GA.CX", self._u(_GATE_CAP_SPACE), self._wells["WC"]
            return
        # The guard rejects any edit changing the active membership. Use
        # the same complete well classes for both snap and full extraction.
        selected = pya.Region(source)
        roles = {key for key, mask in self._wells.items() if not mask.overlapping(selected).is_empty()}
        for rule, a, b, um in _WELL_PAIRS:
            if a in roles or b in roles:
                yield rule, self._u(um), self._wells[b if a in roles else a]
        for rule, inner, outer, um in _WELL_ENCLOSURES:
            if outer in roles:
                yield rule, -self._u(um), self.layers[inner].inside(selected)
        for inner, um in _WELL_EXTERNAL:
            yield "WN." + inner, self._u(um), self.layers[inner].outside(self.layers["WN"])
        if "WC" in roles:
            yield "GA.CX", self._u(_GATE_CAP_SPACE), self._non_cap_poly(self.layers)

    @staticmethod
    def _non_cap_poly(r):
        # The exemption applies to a whole merged GA polygon covering AC.
        return (r["GC"] + r["GR"]).not_covering(r["AC"])

    @cached_property
    def _plates(self):
        return (self.layers["GC"] + self.layers["GR"]).covering(self.layers["AC"])

    @cached_property
    def _uncovered_ac(self):
        # Only GC counts for AC.GC. An AC already covered by GC cannot
        # acquire unmatched edges from a distant bend on a separate island.
        sites = pya.Shapes()
        sites.insert(self.layers["AC"].not_inside(self.layers["GC"]))
        return sites

    def mask_change(self, layer, previous, delta):
        # Device layers follow the rules. Only a changed die interior would
        # silently select other rules for the whole layout.
        return self.scope_fault(layer, self.layers[layer], previous) if layer == "SCRB" else None

    def scope_fault(self, layer, mask, previous=None):
        if layer != "SCRB":
            return None
        before, after = (previous or self)._die, self._die_inside(mask)
        if before is None and after is None:
            return None
        if before is not None and after is not None and (before ^ after).is_empty():
            return None
        msg = "SCRB changes verification area or chip mode. Keep the same die interior"
        return Violation("UNSUPPORTED", msg, layer, mask.bbox())

    device_masks = ("AN", "AP", "AR", "AC", "GR", "GC", "WN")
    device_layers = device_masks + ("CO", "ESD")

    def changes_device(self, layer, delta, body):
        def meets(*layers, touching=False):
            return any(k in body and not (delta.interacting(body[k]) if touching else
                                          delta.overlapping(body[k])).is_empty() for k in layers)
        if layer in ("AN", "AP", "AR", "AC", "GR"):
            return meets(layer, touching=True)
        if layer == "GC":
            return meets("AN", "AP")
        if layer == "CO":
            return meets("AR", "AC", "GR")
        if layer == "WN" and "WN" not in body and "GC" in body and "AN" not in body and meets("AP"):
            return False  # The well of a bare PMOS is drawn by hand, before or after it.
        return layer in ("WN", "ESD") and meets("AN", "AP", "AR", "AC")

    def drawn_devices(self, r):
        gc, wn = r["GC"], r["WN"]
        yield "NMOS", "AN", (r["AN"] & gc) - wn
        yield "PMOS", "AP", r["AP"] & gc & wn
        yield "Diode", "AN", self._diode("AN", r["AN"], gc, wn)
        yield "Diode", "AP", self._diode("AP", r["AP"], gc, wn)
        yield "Diffusion resistor", "AR", r["AR"]
        yield "Poly resistor", "GR", r["GR"]
        yield "Capacitor", "AC", r["AC"]

    def _has_contact(self, fault):
        """A new MOS brings the cuts of its source and drain. Only one on this poly makes it complete."""
        if not fault.residual:
            return True
        x, y, *_ = fault.residual[0]
        poly = (self.layers["GC"] + self.layers["GR"]).merged().interacting(pya.Region(pya.Box(x, y, x, y).enlarged(1)))
        return not poly.interacting(self.layers["CO"]).is_empty()

    def awaits(self, fault, added, removed):
        if fault.rule in self.completion_rules:
            # New poly before its contact and wire. A cut wire is a mistake.
            return (bool(added & {"GC", "GR"}) and not removed
                    and ("CO" not in added or not self._has_contact(fault)))
        # A row of contacts or a ring is complete only with its last shape.
        if not removed and fault.rule in _PARTS and not fault.kind:
            return True
        layers = _LATER.get(fault.rule)
        return layers is not None and layers.isdisjoint(added | removed)

    def stays_apart(self, fault, layer):
        # A well can still grow around diffusion beside it.
        return fault.rule in _APART and not (layer == "WN" and fault.rule in ("WN.AP", "WN.AN"))

    def roles(self, r):
        return {**active_roles(r.__getitem__), "WN": r["WN"]}

    def device_context(self, find, additions):
        """Whole devices around the drawing, for every rule that reaches it."""
        found = {}

        def collect(boxes, layers):
            for k in layers:
                region = find(k, boxes)
                found[k] = (found[k] + region).merged() if k in found else region

        boxes = [p.bbox().enlarged(self._u(_PAD_SPACE if k == "PO" else _PAD_CLEARANCE))
                 for k, region in additions.items() for p in region.each_merged()]
        collect(boxes, self.layers)
        # A gate, contact row or guard ring belongs to its whole device.
        halo = self._u(self.tech.halo_um)
        boxes = [p.bbox().enlarged(halo) for k in ("AN", "AP", "AR", "AC", "GR") for p in found[k].each()]
        if boxes:
            collect(boxes, self.layers)
        # AR or AC anywhere in a well selects the rules of the whole well.
        wells = [p.bbox() for p in found["WN"].each()]
        if wells:
            collect(wells, ("AR", "AC"))
        return found

    def _straddles_die(self, box):
        bounds = pya.Region(box)
        return not (bounds & self._die).is_empty() and not (bounds - self._die).is_empty()

    def mask_keepouts(self, layer, window, margin, shapes):
        if layer not in ("M1", "M2") or self._die is None:
            return
        space = self._u(_SCRIBE_SPACE)
        # Include obstacles exactly at a snap window's outer limit.
        search = window.enlarged(space + margin + 1)
        if not self._straddles_die(search):
            return
        metal = pya.Region()
        for shape in shapes.each_touching(search):
            metal.insert(shape.polygon)
        if metal.is_empty():
            return
        metal &= pya.Region(search)
        # Only metal on the opposite side imposes SCR clearance, even on
        # the same net. Offset the forbidden area for centerlines last.
        # Square corners here are conservative. Final DRC uses Euclidean sep.
        outside = metal - self._die
        inside = metal & self._die
        yield (outside.sized(space) & self._die).sized(margin)
        yield (inside.sized(space) - self._die).sized(margin)

    def wide_clearances(self, layer, window):
        if layer not in ("M1", "M2") or self.layers["PO"].is_empty():
            return
        # The deck measures from the opening plus its enclosure, not from the drawn metal.
        search = window.enlarged(self._u(_PAD_EXPANSION + _PAD_CLEARANCE))
        opening = pya.Region([p for p in self.layers["PO"].each_merged() if p.bbox().touches(search)])
        for poly in (self.layers[layer] & opening).each_merged():
            yield poly, self._u(_PAD_EXPANSION), self._u(_PAD_CLEARANCE)

    def text_inputs(self, top):
        # Only texts in the actual root cell count. Child labels, schematic
        # anchors and the editable wire's owner properties are not pad texts.
        labels = []
        for layer, spec in self.tech.labels.items():
            li = top.layout().find_layer(*spec)
            if li is not None:
                for shape in top.shapes(li).each(pya.Shapes.STexts):
                    pos = shape.text.trans.disp
                    labels.append((layer, pos.x, pos.y, shape.text_string))
        return tuple(sorted(labels))

    def _floating(self, r, chip):
        """03_Electrical.drc: short resistors for this check only.

        Use a separate extraction so neither these shorts nor text-box and
        pad extensions alter the routing netlist or authorize a connection.
        """
        if r["CO"].is_empty() or r["GC"].is_empty():
            return r["GC"]
        graph = {k: r[k].dup() for k in ("GC", "CO", "M1", "V1", "M2", "AR", "GR")}
        # All diffusion terminals are sinks: S/D (including ESD) or diode,
        # with taps not split by the gate. Only CO connects them to routing.
        graph["active"] = ((r["AN"] + r["AP"]) - r["GC"]) + (r["AN"] & r["WN"]) + (r["AP"] - r["WN"])
        graph["pad"] = (r["M2"] & r["PO"]).sized(self._u(5))
        roots = {"active": "CO", "pad": "M2"}
        if not chip:
            for layer in self.tech.labels:
                texts = pya.Texts()
                for role, x, y, name in self.texts:
                    if role == layer:
                        texts.insert(pya.Text(name, x, y))
                if not texts.is_empty():
                    roots[layer + "_text"] = layer
                    graph[layer + "_text"] = texts.polygons()
        ext = pya.LayoutToNetlist("antenna", self.dbu)
        for name, region in graph.items():
            ext.register(region, name)
            ext.connect(region)
        for a, b in (("GC", "CO"), ("CO", "M1"), ("M1", "V1"), ("V1", "M2"),
                     ("AR", "CO"), ("GR", "CO"), *roots.items()):
            ext.connect(graph[a], graph[b])
        ext.extract_netlist()
        floating = r["GC"]
        for name in roots:
            if not graph[name].is_empty():
                floating = floating - ext.antenna_check(graph[name], graph["GC"], 0.0)
        return floating

    @staticmethod
    def _marker_box(poly):
        # A non-convex polygon's bbox can cover unrelated terminal islands.
        if poly.is_box():
            return poly.bbox()
        parts = pya.Region(poly).decompose_trapezoids_to_region()
        # A thin slanted sliver has no trapezoid on the grid.
        return max(parts.each(), key=lambda p: p.area(), default=poly).bbox()

    def _polygon_fault(self, code, message, layer, poly):
        # The visible trapezoid can stay fixed even as another lobe moves.
        # Include holes and ignore the traversal order of contours.
        edges = tuple(sorted((e.x1, e.y1, e.x2, e.y2) for e in poly.each_edge()))
        return Violation(code, message, layer, self._marker_box(poly), residual=edges)

    @staticmethod
    def _gate_terminals(physical):
        # Only a complete schematic MOS or CSIO family can be awaiting its
        # other terminal. Imported labels may contain dots or slashes.
        names = {a.label for a in physical.anchors if _names_terminal(a.label)}
        for net, groups in physical._groups.items():
            targets = {key for key, group in groups.items() if any(_names_terminal(a.label) for a in group)}
            for cluster, group in groups.items():
                for a in group:
                    stem, _, pin = a.label.rpartition(".")
                    pin = pin.partition("[")[0]  # Each finger of a bare PCell has its own gate.
                    if a.layer not in ("M1", "GC") or a.label not in names or pin not in ("G", "1"):
                        continue
                    family = ("D", "S", "BG") if pin == "G" else ("2", "3")
                    # A GC pin is grouped by its GC cluster already. An M1
                    # pin still needs a matching gate on that same cluster.
                    if (not any(seg.startswith("port.") for seg in stem.split("/"))
                            and all(stem + "." + suffix in names for suffix in family)
                            and (a.layer == "GC" or physical._cluster("GC", a.point) == cluster)):
                        yield a, bool(targets - {cluster})

    def _gate_markers(self, r):
        # SCRB is the scribe ring and its exterior. Chip-level text is never
        # a discharge path. Keep waiver markers out of interactive routing.
        chip = self._die is not None
        if chip:
            r = {k: reg & self._die for k, reg in r.items()}
        for poly in (r["GC"] + r["GR"]).outside(r["CO"]).each_merged():
            layer = "GC" if not r["GC"].interacting(pya.Region(poly)).is_empty() else "GR"
            yield self._detached(poly, layer), poly.dup()
        floating = self._floating(r, chip)
        for pg in floating.each_merged():
            yield self._ungrounded(pg, chip), pg.dup()

    def _detached(self, poly, layer):
        msg = f"GA.CO {layer} detached from CO ({poly.area()*self.dbu**2:g} µm²). Connect to an M1 landing"
        return self._polygon_fault("GA.CO", msg, layer, poly)

    def _ungrounded(self, poly, chip, detached=None):
        target = "diffusion or pad" if chip else "diffusion, pad or top metal pin"
        msg = f"GC.ANT Floating GC ({poly.area()*self.dbu**2:g} µm²). Route via CO to {target}"
        if detached is not None:
            return detached._replace(rule="GC.ANT", message=msg)
        return self._polygon_fault("GC.ANT", msg, "GC", poly)

    def _geometry(self, layers):
        for k in layers:
            if k not in self._copies:
                self._copies[k] = tuple(poly.dup() for poly in self.layers[k].each())
        return tuple(self._copies[k] for k in layers)

    @cached_property
    def _mos_inputs(self):
        return self.dbu, self._geometry(_MOS_INPUTS)

    def _checked_gates(self, physical):
        # An ordinary placement can have no way out of GC except through CO.
        # Test the whole layout, even point contacts far from the moving device.
        # If none touch, GA.CO and GC.ANT see the exact same islands. Keep this
        # shortcut out of the full check and its cache.
        r = self.layers
        if (self._preview_mos is not None and self._die is None and "GC" not in self.tech.labels
                and r["GR"].is_empty() and r["GC"].interacting(r["CO"]).is_empty()):
            detached = tuple((self._detached(p, "GC"), p.dup()) for p in r["GC"].each_merged())
            return detached + tuple((self._ungrounded(p, False, issue), p) for issue, p in detached)

        # Only CO and V1 connect M1 to the rest of the antenna graph.
        # Compare whole, merged islands from BOTH layouts. Even a distant
        # edit to a connected wire changes one of these complete polygons.
        inputs = self._mos_inputs, self.texts, self._geometry(("V1", "M2", "AR", "PO", "SCRB"))
        metal = frozenset(p.dup() for p in self.layers["M1"].each())
        if self._gate_result is not None and inputs == self._gate_result[0]:
            _, prior, findings = self._gate_result
            if not any(next(physical._raw[k].each_touching(p.bbox()), None) is not None
                       for p in metal ^ prior for k in ("CO", "V1")):
                return findings
        findings = tuple(self._gate_markers(self.layers))
        self._gate_result = inputs, metal, findings
        return findings

    def _joined_gates(self, physical, additions):
        """The _gate_markers() that new GC brings, or None if that takes the whole antenna graph.

        New GC can only add discharge paths, except where it takes the diffusion from a contact. So what
        it joins is grounded if any part of it is, and floats if no part is and no further contact is met.
        """
        if additions.keys() != {"GC"} or self._die is not None:
            return None
        r, new = self.layers, additions["GC"].dup().remove_properties().merged()
        contact = not r["CO"].interacting(new).is_empty()
        if contact and not all(r[k].interacting(new).is_empty() for k in ("AN", "AP")):
            return None
        if self._afloat is None:
            # GA.CO also carries an outline, which can include detached GR.
            self._afloat = pya.Region([p for v, p in self._checked_gates(physical) if v.rule == "GC.ANT"])
        found = []
        poly = r["GC"] if r["GR"].is_empty() else (r["GC"] + r["GR"]).merged()
        for p in (poly.interacting(new) + new).merged().interacting(new).outside(r["CO"]).each_merged():
            found.append((self._detached(p, "GC"), None))
        touched = r["GC"].interacting(new)
        for p in (touched + new).merged().interacting(new).each_merged():
            if not (touched.interacting(pya.Region(p)) - self._afloat).is_empty():
                continue
            if contact:
                return None
            found.append((self._ungrounded(p, False), p.dup()))
        return found

    def _gate_issues(self, physical, r, preview, markers=None):
        if markers is None:
            markers = self._gate_markers(r) if preview else self._checked_gates(physical)
        elif not markers:
            return
        # Re-evaluate terminal identity and opens even on a geometry cache hit.
        terminals = dict(self._gate_terminals(physical))
        inside = _points_in(list(terminals))
        pending = {}
        ungrounded = set()
        sites, detached = {}, {}
        for issue, poly in markers:
            issue = issue._replace(box=issue.box.dup())
            if issue.rule == "GA.CO":
                # A bare gate is still listed until wired. Identify its complete
                # island in device coordinates only for comparing two full reports.
                if not preview and issue.layer == "GC" and physical.bodies:
                    gates = detached[poly] = inside(poly)
                    site = physical.bodies.at_terminals(gates, poly) if gates else None
                    if site:
                        sites[issue] = site, gates, poly
                yield issue
                continue
            gates = detached[poly] if poly in detached else inside(poly)
            ungrounded.update(a.label for a in gates)
            if gates and all(terminals[a] for a in gates):
                for a in gates:
                    pending[a.label] = issue
                    if not preview:
                        self.pending[a.net] = "GC.ANT pending. Complete the gate connection"
            else:
                yield issue
        if not preview:
            self._gate_sites = sites
            self._pending = pending
            self._grounded = {a.label for a in terminals} - ungrounded

    def completion_identity(self, fault):
        site = self._gate_sites.get(fault)
        return site[0] if site else None

    def extended_completion(self, fault, current, previous):
        if fault.layer != "GC" or self._die is not None:
            return None
        # Only GC was removed. Follow the whole island in both directions.
        # A split, even at a kissing corner, cannot identify the same wire.
        small = self.layers["GC"].interacting(pya.Region(fault.box))
        if small.count() != 1:
            return None
        large = previous.layers["GC"].interacting(small)
        if large.count() != 1 or self.layers["GC"].interacting(large).count() != 1:
            return None
        if any(r.merged(True, 1).count() != 1 for r in (small, large)):
            return None
        if not large.interacting(self.layers["CO"] + self.layers["GR"]).is_empty():
            return None
        short, = small.each()
        extended, = large.each()
        if short.holes() or extended.holes() or short.area2() >= extended.area2():
            return None
        point = short.point_hull(0)
        owners = current.probe("GC", point)
        if len(owners) != 1 or owners != previous.probe("GC", point):
            return None
        # Only wire tags. A device pin needs its own identity, even on the same net.
        net, = owners
        for state in (current, previous):
            if any(a.label != "wire" for a in state._groups[net][state._cluster("GC", point)]):
                return None

        def marker(poly):
            return self._detached(poly, "GC") if fault.rule == "GA.CO" else self._ungrounded(poly, False)

        return marker(extended) if marker(short) == fault else None

    def completion_step(self, fault, previous, *, undo):
        # The same pins must still be on this gate. A new polygon on
        # another gate cannot explain why this one is unfinished.
        site, gates, poly = self._gate_sites[fault]
        if not previous.bodies or not all(a in previous.given for a in gates):
            return False
        if previous.bodies.at_terminals(gates, poly) != site:
            return False
        old, new = (self.layers, previous.layers) if undo else (previous.layers, self.layers)
        return any(not (new[k] - old[k]).interacting(pya.Region(poly)).is_empty() for k in ("GC", "CO"))

    @in_place_order
    def completion(self, physical, additions=None):
        r = self.layers
        if additions is None:
            yield from self._gate_issues(physical, r, False)
        elif "GC" in additions:
            # Other routing additions can only add discharge paths. A new
            # poly can be grounded through a contact far beyond the cursor.
            markers, trial = self._joined_gates(physical, additions), None
            if markers is None:
                trial = {**r, **{k: (r[k] + v).remove_properties().merged() for k, v in additions.items()}}
            old = set(physical.report(True)) if markers != [] else ()
            for issue in self._gate_issues(physical, trial, True, markers):
                if issue not in old:
                    yield issue

    def lost_connections(self, previous):
        for key in sorted(self._pending.keys() & previous._grounded):
            yield self._pending[key]._replace(message=f"GC.ANT {key} lost its discharge path. Restore the connection")

    def reuse_checks(self, previous):
        # Carry detached values, never the previous extraction or layout.
        self._gate_result = previous._gate_result
        self._mos_result = previous._mos_result
        if previous is self or self.dbu != previous.dbu or self.tech is not previous.tech:
            return
        same = {k for k, region in self.layers.items() if same_polygons(region, previous.layers[k])}
        for k in same & previous._copies.keys():
            self._copies.setdefault(k, previous._copies[k])
        for name, (used, issues) in previous._parts.items():
            if used <= same:
                self._parts.setdefault(name, (used, issues))

    def preview_move(self, previous):
        """Recheck whole groups of ordinary transistors around a placement.

        Start with *both* versions of every changed polygon, even when an
        island has split or merged. Follow whole polygons until a clear band
        separates the group from everything else. Beyond it the exact same
        masks have already passed these rules. Connectivity, antenna checks
        and the other parts of the deck still see the entire layout.
        """
        self._preview_mos = None
        if (self.layers["GC"].count() < 16  # Small cells are cheap to check whole.
                or self.tech is not previous.tech or not previous._mos_result
                or self.dbu != previous.dbu or self.grid != previous.grid):
            return
        checked, gaps, contacts = previous._mos_result
        if gaps or contacts or checked != (previous._mos_inputs, previous.grid, previous._geometry(("AR", "AC"))):
            return
        if any(not state.layers[k].is_empty() for state in (self, previous) for k in _SPECIAL_MASKS):
            return
        box = pya.Box()
        for k in _MOS_MASKS:
            old, new = previous.layers[k], self.layers[k]
            box += old.not_members_of(new).bbox() + new.not_members_of(old).bbox()
        if box.empty():
            return  # _checked_mos can use the previous result unmodified.

        # Keep long gates and wells whole. Give up on a chain that keeps growing.
        reach = self._mos_reach()
        for _ in range(4):
            window = pya.Region(box.enlarged(reach))
            near = {k: self.layers[k].interacting(window) for k in _MOS_MASKS}
            larger = sum((r.bbox() for r in near.values()), box)
            if larger == box:
                self._preview_mos = {**self.layers, **near}
                break
            box = larger

    @cached_property
    def _copies(self):
        """The polygons of a layer as detached values."""
        return {}

    @cached_property
    def _parts(self):
        """What each part of the full check has found, with the layers that it has read."""
        return {}

    def _part(self, name, r, check):
        """Run one part of the full check, or repeat its findings for exactly the same masks.

        A check that reads the same polygons again reads no other layer. What
        it takes from self has to depend on the layers that it reads from r.
        """
        if name not in self._parts:
            reads = _Reads(r)
            found = detached(check(reads))
            self._parts[name] = frozenset(reads.used), found
        return detached(self._parts[name][1])

    def _mos_reach(self):
        # Without the special masks the largest spacing is 2.8 µm. Diode
        # width is 3.6 µm and gate endcaps can reach 2.4 + 1.2 µm + one DBU.
        return max(self._u(_DIODE_WIDTH), self._u(2.4) + self._u(1.2)) + 1

    def _routing_addition(self):
        """A cost estimate only. A failed rule has to run again on the whole layout."""
        if not self._mos_result:
            return False
        ((dbu, previous), grid, special), gaps, contacts = self._mos_result
        if dbu != self.dbu or grid != self.grid or any(special):
            return False
        if len({v.rule for issues in (gaps, contacts) for v in issues}) > 1:
            return False
        # Even one new gate across active can break every group of rules.
        # Try only one extra routing polygon, leaving all others unchanged.
        changes = [(k, a, b) for k, a, b in zip(_MOS_INPUTS, previous, self._mos_inputs[1]) if a != b]
        if len(changes) != 1:
            return False
        layer, old, new = changes[0]
        if layer not in ("GC", "CO") or len(new) != len(old) + 1:
            return False
        added = set(new).difference(old)
        if len(added) != 1:
            return False
        wire = pya.Region(added.pop())
        return all(wire.interacting(self.layers[k]).is_empty() for k in ("AN", "AP"))

    def _repeated_masks(self):
        """One copy of each isolated group in *this* extraction, at its original position.

        Only the ordinary gate and contact rules are local to these five masks.
        Leave the full reach on BOTH sides of a split. A single long gate or
        well spanning the gap keeps the groups together. Compare all polygons
        by value after a grid translation, including the layer of each one.
        """
        r = self.layers
        if (r["CO"].count() < _MOS_GROUP_THRESHOLD or any(not r[k].is_empty() for k in _SPECIAL_MASKS)
                or not self._routing_addition()):
            # Small cells are cheap to check whole. Special devices need other rules.
            return
        masks = dict(zip(_MOS_MASKS, self._geometry(_MOS_MASKS)))
        # Subtracting any two coordinates must still fit a signed DBU.
        bounds = pya.Box(-(1 << 30), -(1 << 30), (1 << 30) - 1, (1 << 30) - 1)
        for k, polygons in masks.items():
            region = r[k]
            if not polygons:
                continue
            if not region.merged_semantics or not region.is_merged() or not region.bbox().inside(bounds):
                return
        gap = 2 * self._mos_reach()
        if len(masks["GC"]) >= _MOS_GROUP_THRESHOLD and _mostly_unique(masks, r["CO"], gap):
            return
        candidates = _mos_groups(masks, gap)
        if not candidates:
            return
        if any(not r[k].non_rectilinear().is_empty() or not r[k].grid_check(self.grid, self.grid).is_empty()
               for k in _MOS_MASKS):
            return
        if any(p.holes() or p.prop_id for polygons in masks.values() for p in polygons):
            return
        keep = {k: [] for k in _MOS_MASKS}
        for groups in candidates:
            seen = set()
            for x, y, group in groups:
                if len(groups) > 1:
                    # One sorted tuple per layer in the same order for every group.
                    local = {k: [] for k in _MOS_MASKS}
                    for _, _, _, _, k, p in group:
                        local[k].append(p.moved(-x, -y))
                    key = tuple(tuple(sorted(ps)) for ps in local.values())
                    if key in seen:
                        continue
                    seen.add(key)
                for _, _, _, _, k, p in group:
                    keep[k].append(p)
        # Rebuilding regions pays off only if enough work disappears.
        if 2 * sum(map(len, keep.values())) <= sum(map(len, masks.values())):
            return {**r, **{k: pya.Region(ps).merged() for k, ps in keep.items()}}

    def _mos_findings(self, r):
        diff = _Diffusions(r)
        return tuple(self._gate_clearance(r, diff)), tuple(self._contact_rules(r, diff))

    def _full_mos(self):
        r = self.layers
        groups = self._repeated_masks()
        if groups is not None:
            # Reads records each @rule_part separately. Only these local rules
            # can pass by translation. A rule that finds even one fault runs
            # on the original masks for the exact marker order and multiplicity.
            local = {"_gate_clearance", "_special_contacts", "_mos_contacts",
                     "_device_sizes", "_poly_rules", "_mos_tapeout"}
            parts = {}
            outside = r.keys() - (_MOS_MASKS + _SPECIAL_MASKS)
            self._mos_findings(Reads(groups, parts, outside))
            # Reads uses None for any part which read an outside layer.
            passed = {name: part for name, part in parts.items() if name in local and part[1] == ()}
            r = Reads(r, passed, ())
        return self._mos_findings(r)

    def _checked_mos(self, r):
        # Local previews and full checks use the same rules. Only the latter
        # can reuse results from the exact same input polygons.
        if r is self.layers and self._preview_mos is not None:
            r = self._preview_mos
        if r is not self.layers:
            diff = _Diffusions(r)
            return self._gate_clearance(r, diff), self._contact_rules(r, diff)
        key = self._mos_inputs, self.grid, self._geometry(("AR", "AC"))
        if self._mos_result is None or key != self._mos_result[0]:
            self._mos_result = key, *self._full_mos()
        _, clearance, contacts = self._mos_result

        def markers(issues):
            return (v._replace(box=v.box.dup()) for v in issues)

        # Keep the original order, with via and metal enclosure in between.
        return markers(clearance), markers(contacts)

    def shape_inputs(self, top):
        if self.layers["AC"].is_empty():
            return None
        # AC is the merged primary of both checks. KLayout looks up the
        # other polygons by their individual bounds before merging nearby
        # hits. Keep detached values in top coordinates, including repeats.
        shapes = {}
        for k in _AC_EDGES:
            index = top.layout().find_layer(*self.tech.layers[k])
            region = pya.Region(top.begin_shapes_rec(index)) if index is not None else pya.Region()
            shapes[k] = Counter(p.dup() for p in region.each())
        return shapes

    @cached_property
    def _drawn(self):
        return {k: pya.Region(list(parts.elements())) for k, parts in self.shapes.items()}

    @in_place_order
    def shape_drc(self, additions=None):
        if not self.shapes:
            return
        ac = self.layers["AC"]
        if additions and "AC" in additions:
            ac = (ac + additions["AC"]).merged()
        for layer, distance in _AC_EDGES.items():
            if additions and layer not in additions and "AC" not in additions:
                continue
            other = self._drawn[layer]
            if additions and layer in additions:
                other = other + additions[layer]
            yield from self._cap_edges({"AC": ac, layer: other}, layer, distance)

    def repartitioned_drc(self, previous):
        if not previous.shapes:
            return
        ac = self.layers["AC"].members_of(previous.layers["AC"])
        for layer, distance in _AC_EDGES.items():
            if self.shapes[layer] == previous.shapes[layer]:
                continue
            # Keep the current individual shapes covered by the old mask.
            # Put back any original shape still needed to cover the rest.
            # This changes neither the old area nor the bounds of any record.
            current, old = self._drawn[layer].dup(), previous._drawn[layer].dup()
            current.merged_semantics = old.merged_semantics = False
            parts = current.inside(previous.layers[layer])
            parts += old.not_inside(parts.merged())
            parts.merged_semantics = True
            yield from self._cap_edges({"AC": ac, layer: parts}, layer, distance)

    def _cap_edges(self, r, layer, um):
        # run.drc's != joins first edges below the limit to unmatched
        # first edges above it. Keep KLayout's per-primary search scope,
        # including its treatment of an absent secondary polygon.
        op = pya.CompoundRegionOperationNode
        check = op.new_enclosed_check if layer == "GC" else op.new_separation_check
        other = op.new_secondary(r[layer])
        limit = self._u(um)
        edges = op.new_join([op.new_edge_pair_to_first_edges(check(other, limit)),
                             op.new_edge_pair_to_first_edges(check(other, limit + 1, negative=True))])
        code = "AC." + layer
        kind = "enclosure" if layer == "GC" else "spacing"
        for edge in r["AC"].complex_op(edges).each():
            msg = f"{code} set {layer} {kind} to exactly {um:g} µm along this edge"
            yield Violation(code, msg, "AC", edge.bbox(), edges=(edge,))

    def _endcaps(self, r, diff):
        gc = r["GC"]
        if gc.is_empty() or (r["AP"].is_empty() and r["AN"].is_empty()):
            return
        active = diff.ordinary()
        if active.is_empty():
            return
        ends = (active & gc).enclosed_check(gc, self._u(2.4), False, pya.Region.Projection).polygons()
        if ends.is_empty():
            return
        sides = ends.separation_check(active - gc, self._u(1.2) + 1, False, pya.Region.Projection,
                                      opposite_filter=pya.Region.OnlyOpposite)
        for poly in ends.interacting(ends.edges() & sides.edges(), 2).each():
            yield self._polygon_fault("GC.E2", "Extend concave gate endcap to ≥ 2.4 µm", "GC", poly)

    @rule_part
    def _gate_clearance(self, r, diff):
        yield from self._endcaps(r, diff)
        if not r["ESD"].is_empty():
            # Edge contact alone can activate the octagon/trim rules. Use
            # the complete active and mask from extra_drc_windows.
            pm = diff.split("AP")[0] & r["WN"] & r["ESD"]
            nm = (diff.split("AN")[0] - r["WN"]) & r["ESD"]
            yield from self._trim("AP", "APE.XY", pm, 0.98)
            yield from self._trim("AN", "ANE.XY", nm, 0.98)

        for layer, code in (("AP", "GC.EP"), ("AN", "GC.EN")):
            for pair in r[layer].enclosed_check(r["GC"], self._u(1.2)).each():
                yield self._gauge(code, "GC", "enclosure", pair, 1.2)
        if not r["AR"].is_empty():
            for pair in (r["GC"] & r["WN"].covering(r["AR"])).width_check(self._u(2)).each():
                yield self._gauge("AR.PW", "GC", "width", pair, 2)
        gate = _spacing_poly(r)
        for layer in ("AN", "AP"):
            for pair in gate.separation_check(r[layer], self._u(_GATE_ACTIVE_SPACE)).each():
                yield self._gauge("GA." + layer, layer, "space", pair, _GATE_ACTIVE_SPACE)

        if not r["AC"].is_empty():
            yield from self._cap_edges(r, "GC", _AC_EDGES["GC"])
            well = self._wells["WC"] if r is self.layers else r["WN"].covering(r["AC"])
            other = self._non_cap_poly(r)
            for pair in other.separation_check(well, self._u(_GATE_CAP_SPACE)).each():
                yield self._gauge("GA.CX", "WN", "space", pair, _GATE_CAP_SPACE)
            for poly in (other & well).each():
                yield self._overlap("GA.CX", "WN", poly, f"Separate GA from WC by ≥ {_GATE_CAP_SPACE:g} µm")

    def _overlap(self, code, layer, poly, action):
        area = poly.area2() * self.dbu**2 / 2
        return self._polygon_fault(code, f"{code} overlap {area:.10g} µm², require 0. {action}",
                                   layer, poly)

    def _uncovered(self, code, inner, outer, poly, action):
        area = poly.area2() * self.dbu**2 / 2
        return self._polygon_fault(code, f"{inner} outside {outer}: {area:.10g} µm², require 0. {action}",
                                   inner, poly)

    def _fixed_cuts(self, code, cuts, um):
        size = self._u(um)
        for pair in cuts.width_check(size).each():
            yield self._gauge(code, "CO", "cut width", pair, um, exact=True)
        for poly in cuts.each_merged():
            b = poly.bbox()
            if b.width() != size or b.height() != size:
                msg = (f"{code} cut {b.width()*self.dbu:g} × {b.height()*self.dbu:g} µm. "
                       f"Set both sides to {um:g} µm")
                yield self._polygon_fault(code, msg, "CO", poly)._replace(limit=("=", um, None))

    def _esd_rows(self, r, pm, nm):
        # 02_Device and 03_Electrical: classify whole S/D islands before
        # intersecting with CO. Even a missing drain row leaves gate edges.
        gc, co = r["GC"], r["CO"]
        reach = co.sized(self._u(5.2))
        p, n = pm - gc, nm - gc
        sp, sn = p.inside(reach), n.inside(reach)
        active = pm + nm
        sides = active.edges().interacting(gc)
        gate = (gc + r["GR"]).edges().inside_part(active)
        for code, islands, um in (("CSE.GC", sp + sn, 3), ("CDE.GC", (p - sp) + (n - sn), 7)):
            if islands.is_empty():
                continue
            cuts = co & islands
            distance = self._u(um)
            for pair in cuts.separation_check(gc, distance).each():
                yield self._gauge(code, "CO", "space", pair, um, exact=True)
            ends = cuts.edges().enclosed_check(sides, self._u(5.1) + 1, False, pya.Edges.Projection).polygons()
            gaps = cuts.space_check(self._u(1.6) + 1, False, pya.Region.Projection).polygons()
            expected = gate.extended_out(distance).edges().inside_part(islands)
            for edge in (expected - (ends + gaps + cuts).edges()).each():
                msg = f"{code} missing or off-center ESD row. Align cuts exactly {um} µm from gate"
                yield Violation(code, msg, "CO", edge.bbox(), edges=(edge,))

    @rule_part
    def _special_contacts(self, r, diff):
        # 02_Device classifies intersections, not entire cuts touching a mask.
        co, gc, wn = r["CO"], r["GC"], r["WN"]
        ap, an = r["AP"], r["AN"]
        if ap.is_empty() and an.is_empty() and all(r[k].is_empty() for k in ("AC", "AR", "GR")):
            return
        wc = wn.covering(r["AC"])
        bg = (an & wn) + (ap - wn)
        for poly in ((gc + r["GR"]) & bg).each():
            bare = not (pya.Region(poly) & ap).is_empty()
            yield self._overlap("GA.BG", "GC", poly, "Draw the N well (WN) around this PMOS" if bare
                                else "Move poly off the body contact")
        gated_p, ungated_p = diff.split("AP")
        gated_n, ungated_n = diff.split("AN")
        dp, dn = ungated_p & wn, ungated_n - wn
        for layer, other, code in (("AP", "AN", "DP"), ("AN", "AP", "DN")):
            diode = dp if layer == "AP" else dn
            for pair in diode.width_check(self._u(_DIODE_WIDTH)).each():
                yield self._gauge(code + ".W1", layer, "width", pair, _DIODE_WIDTH)
            for pair in diode.space_check(self._u(1.4)).each():
                yield self._gauge(code + ".S1", layer, "space", pair, 1.4)
            yield from self._separate(code + "." + other, diode, other, r[other], 2.8)
            for pair in diode.separation_check(r[layer] - diode, self._u(_DIODE_ACTIVE_SPACE)).each():
                yield self._gauge(code + "." + layer, layer, "space", pair, _DIODE_ACTIVE_SPACE)
        pm = gated_p & wn & r["ESD"]
        nm = (gated_n - wn) & r["ESD"]
        if not pm.is_empty() or not nm.is_empty():
            yield from self._esd_rows(r, pm, nm)
            yield from self._esd_sizes(r, pm, nm)
        for code, layer, region in (("APE", "AN", pm), ("ANE", "AP", nm)):
            if region.is_empty():
                continue
            yield from self._separate(code + "." + layer, region, layer, r[layer], 10)
            for pair in region.separation_check(co, self._u(2)).each():
                yield self._gauge(code + ".CO", "CO", "space", pair, 2)
            for poly in co.overlapping(region).not_inside(region).each():
                yield self._polygon_fault(code + ".CO", "Keep CO inside ESD active or ≥ 2 µm away", "CO", poly)
        if co.is_empty():
            return
        for pair in (co & r["AR"]).width_check(self._u(1)).each():
            yield self._gauge("CR.W1", "CO", "cut width", pair, 1)
        cap, diode, esd = co & wc, co & (dp + dn), co & (pm + nm)
        yield from self._fixed_cuts("CO.WB", co & (bg - wc), 1)
        for code, cuts, size, spacing, gap in (("CC.W1", cap, 1.2, "CO.SC", 1.2),
                                              ("CO.WD", diode, 1.2, "CO.SD", 1.2),
                                              ("COE.W1", esd, 3, "COE.S1", 1.6)):
            if cuts.is_empty():
                continue
            yield from self._fixed_cuts(code, cuts, size)
            for pair in cuts.separation_check(co, self._u(gap), shielded=False).each():
                yield self._gauge(spacing, "CO", "space", pair, gap)
        for code, cuts, outer, um in (("CC.AC", cap, r["AC"], 2.9), ("CC.AN", cap, an, 1.2),
                                      ("CO.AD", diode, ap + an, 1.2), ("COE.AP", esd, ap, 2.5),
                                      ("COE.AN", esd, an, 2.5), ("CO.GR", co, r["GR"], 0.8),
                                      ("CR.AR", co & r["AR"], r["AR"], 0.8)):
            for pair in cuts.enclosed_check(outer, self._u(um)).each():
                yield self._gauge(code, "CO", "enclosure", pair, um)

    def _separate(self, code, first, layer, second, um):
        # The region iterator can return simultaneous violations in a
        # different order after a fresh extraction of the same geometry.
        for pair in sorted(first.separation_check(second, self._u(um)).each()):
            yield self._gauge(code, layer, "space", pair, um)
        for poly in (first & second).each():
            yield self._overlap(code, layer, poly, f"Separate by ≥ {um:g} µm")

    @rule_part
    def _poly_rules(self, r):
        poly = r["GC"] + r["GR"]
        for pair in r["GC"].separation_check(r["GR"], self._u(1.2)).each():
            yield self._gauge("GC.GR", "GC", "space", pair, 1.2)
        for p in (r["GC"] & r["GR"]).each():
            yield self._overlap("GC.GR", "GC", p, "Separate GC and GR by ≥ 1.2 µm")
        for p in (r["CO"] - (poly + r["AN"] + r["AP"] + r["AC"] + r["AR"])).each():
            yield self._uncovered("CO.Z1", "CO", "AA/GA", p, "Move contact fully onto bottom conductor")
        for pair in r["CO"].interacting(poly).enclosed_check(poly, self._u(0.8)).each():
            yield self._gauge("CO.GC", "CO", "enclosure", pair, 0.8)

    def _contact_rules(self, r, diff):
        yield from self._special_contacts(r, diff)
        yield from self._mos_contacts(r, diff)
        yield from self._device_sizes(r)
        yield from self._poly_rules(r)
        yield from self._mos_tapeout(r, diff)
        yield from self._cap_tapeout(r)

    def conductors(self):
        r = self.layers
        result = {k: r[k] for k in ("M1", "V1", "M2", "CO", "GC", "WN")}
        result.update(active_roles(r.__getitem__))
        return result

    def forbidden(self, layer):
        r = self.layers
        return (r["AP"] + r["AN"]) - r["GC"] if layer == "GC" else pya.Region()

    def max_width(self, layer):
        return self._u(_MAX_METAL_WIDTH) if layer in ("M1", "M2") else None

    def routing_errors(self, layer, added, original):
        r = self.layers
        if layer == "GC" and not ((added - original) & (r["AP"] + r["AN"])).is_empty():
            yield Violation("UNSUPPORTED", "Gate would change active geometry", layer, added.bbox())
        if layer == "CO":
            for k in ("AR", "AC", "GR"):
                if not added.interacting(r[k]).is_empty():
                    yield Violation("UNSUPPORTED", f"Cannot bind a contact on {k}", layer, added.bbox())

    def extra_obstacles(self, layer, window, half):
        if layer != "GC":
            return pya.Region()
        r = self.layers
        # Leave existing transistor gates available to their own net.
        # Only newly added GC needs clearance from the active boundary.
        active = (r["AN"] + r["AP"]) & pya.Region(window)
        avoid = (active.sized(self._u(_GATE_ACTIVE_SPACE)) - r["GC"]).sized(half)
        for other, space in self.keepouts(layer):
            avoid += (r[other] & pya.Region(window)).sized(half + space)
        return avoid

    def keepouts(self, layer):
        """Without the active areas: a user who draws GC across one wants a gate."""
        return [(other, self._u(um)) for other, um in (("GR", 1.2), ("V1", 1.2))] if layer == "GC" else ()

    def crossings(self, layer):
        return [(active, self._u(_GATE_ACTIVE_SPACE)) for active in ("AN", "AP")] if layer == "GC" else ()

    def covers(self, layer):
        if layer == "GC":
            return (Cover("AR", self._u(1), None, True, ()), Cover("AC", self._u(1.4), self._u(1.4), True, ("GC",)),
                    Cover("CO", 0, self._u(.8), True, ("GC", "GR", "AN", "AP", "AR", "AC")),
                    # GA.CX exempts the plate, but AC.GC wants it just as large as it is. So no wire can join it either.
                    *([] if self.layers["AC"].is_empty() else [Cover("WC", self._u(_GATE_CAP_SPACE), None, False, ())]))
        cuts = {"M1": (("CO", .8), ("V1", 1), ("PO", 5)), "M2": (("V1", 1), ("PO", 5))}
        # Metal that touches an opening is part of the pad.
        return [Cover(mask, 0, self._u(um), mask == "PO", (layer,)) for mask, um in cuts.get(layer, ())]

    def spacings(self, layer):
        return *super().spacings(layer), *self.keepouts(layer), *self.crossings(layer)

    def extra_drc_windows(self, local, additions, index):
        if self._die is not None:
            # The scribe-side metal may lie beyond the normal routing halo.
            for layer in ("M1", "M2"):
                if layer in additions:
                    window = additions[layer].bbox().enlarged(self._u(_SCRIBE_SPACE))
                    if self._straddles_die(window):
                        yield window
        if not self.layers["PO"].is_empty():
            for layer in ("M1", "M2", "GC", "V1"):
                if layer not in additions:
                    continue
                added = additions[layer]
                # A new bridge can reclassify both ends of the merged cut.
                # Include the far opening, both landings and nearby cuts.
                touched = local[layer].interacting(added)
                for poly in (touched + added).each_merged():
                    bounds = poly.bbox()
                    for site in self._pad_sites.each_touching(bounds):
                        yield site.box
                    if layer == "V1":
                        # Even an ordinary cut can join an opening now.
                        yield bounds.enlarged(self._u(_PAD_CUT_ENCLOSURE))
        if "GC" in additions and not self.layers["AR"].is_empty():
            for well in self._wells["WR"].interacting(additions["GC"]).each_merged():
                yield well.bbox()
        guard_layers = additions.keys() & {"M1", "CO"}
        if guard_layers and not self.layers["AC"].is_empty():
            # WC and the complete guard ring may extend far beyond a cut.
            for well in self._wells["WC"].each_merged():
                if any(well.bbox().touches(additions[k].bbox()) for k in guard_layers):
                    yield well.bbox().enlarged(self._u(self.tech.halo_um))
        if "GC" not in additions and "CO" not in additions:
            return
        # The first cut can activate a gate-edge check along the entire
        # diffusion, well outside the clearance halo of the new contact.
        halo = self._u(self.tech.halo_um)
        devices = {p.bbox() for layer in ("AN", "AP") for p in local[layer].each_merged()}
        if "GC" in additions and not self.layers["AC"].is_empty():
            # AC.GC checks unmatched edges against the bounds of a whole
            # merged GC polygon. Even a distant bend can bring an AC into
            # scope. Fetch the plate sites, not everything inside the bend.
            if not self._uncovered_ac.is_empty():
                added = additions["GC"]
                joined = local["GC"].interacting(added)
                for poly in (joined + added).each_merged():
                    search = poly.bbox().enlarged(halo)
                    devices.update(s.bbox() for s in self._uncovered_ac.each_touching(search))
            # The well and the poly being extended can each cover a
            # different AC far beyond the cursor halo.
            for well in local["WN"].covering(self.layers["AC"]).each_merged():
                yield well.bbox().enlarged(halo)
            for plate in self._plates.interacting(additions["GC"]).each_merged():
                yield plate.bbox().enlarged(halo)
        if "CO" in additions:
            # Joining a cut can exceed the CL area threshold and change
            # clearances at the far end, even on a pre-existing thin cut.
            for cut in local["CO"].interacting(additions["CO"]).each_merged():
                yield cut.bbox().enlarged(halo)
        # The value of a resistor depends on both ends and on its guard ring.
        for layer in ("AR", "GR"):
            boxes = [p.bbox() for k in additions.keys() & {"GC", "CO"} for p in additions[k].each_merged()]
            for _ in range(2):
                # The second pass adds neighbours, which must stay apart.
                found = {p.bbox() for box in boxes for p in index[layer].each_touching(box.enlarged(halo))}
                devices.update(found)
                boxes = found
        if not self.layers["ESD"].is_empty():
            # Drain spacing and source classification extend past the
            # route halo. Query the immutable layout index, never all ESD.
            halo = max(halo, self._u(10))
            for layer, distance in (("GC", 7), ("CO", 5.2)):
                if layer in additions:
                    for poly in additions[layer].each_merged():
                        search = poly.bbox().enlarged(self._u(distance))
                        for active in ("AN", "AP"):
                            for site in index[active].each_touching(search):
                                if any(index["ESD"].each_touching(site.bbox())):
                                    devices.add(site.bbox())
        for box in devices:
            yield box.enlarged(halo)

    def classification_windows(self, local, additions):
        if "GC" not in additions and "CO" not in additions:
            return {}
        # An active within DP.AP/DN.AN spacing may have its only gate
        # at the far end. Classify it from the complete gate and well
        # intersections, even if the first search only touched one edge.
        boxes = [p.bbox() for layer in ("AP", "AN") for p in local[layer].each_merged()]
        if not boxes:
            return {}
        context = {"GC": boxes, "WN": boxes}
        if not self.layers["ESD"].is_empty():
            context["ESD"] = boxes
        return context

    @rule_part
    def _mos_contacts(self, r, diff):
        """Normal MOS S/D rows, following 02_Device.drc and run.drc."""
        gc, co = r["GC"], r["CO"]
        if gc.is_empty() or co.is_empty():
            return
        active = diff.ordinary()
        cuts = co & active
        if cuts.is_empty():
            return
        size = self._u(1)
        for pair in cuts.width_check(size).each():
            yield self._gauge("CO.WM", "CO", "cut width", pair, 1, exact=True)
        standard = _standard_cuts(cuts, size)
        if not standard:
            for poly in cuts.each_merged():
                b = poly.bbox()
                for dimension, wrong in (("short", min(b.width(), b.height()) < size),
                                         ("long", max(b.width(), b.height()) > size)):
                    if wrong:
                        msg = (f"CO.WM MOS cut {b.width()*self.dbu:g} × {b.height()*self.dbu:g} µm. "
                               f"Set the {dimension} side to 1 µm")
                        yield Violation("CO.WM", msg, "CO", b, limit=("=", 1, None))
        for pair in cuts.isolated_check(size).each():
            yield self._gauge("CO.SM", "CO", "space", pair, 1, exact=True)

        # Each cut needs two raw supports: another cut at exactly 1 µm
        # or the end of the active row within 1.8 µm. The deck counts
        # projected gaps up to and including the limit (integer DBU).
        sides = active.edges().interacting(gc)
        ends = cuts.edges().enclosed_check(sides, self._u(1.8) + 1, False, pya.Edges.Projection).polygons()
        # A square cannot have an internal gap. Check every pair of
        # distinct cuts without merging each neighbourhood again.
        spacing = cuts.isolated_check if standard else cuts.space_check
        gaps = spacing(size + 1, False, pya.Region.Projection).polygons()
        supports = ends + gaps
        supports.merged_semantics = False
        for cut in cuts.not_interacting(supports, 2).each():
            # This marker identifies the same deficient cut whether it
            # currently has zero or one support. Keep its identity stable.
            msg = "CO.SM MOS cut has < 2 row supports. Space cuts by 1 µm, center ends within 1.8 µm"
            yield Violation("CO.SM", msg, "CO", cut.bbox())
        for pair in cuts.separation_check(gc, size).each():
            yield self._gauge("CO.GG", "CO", "space", pair, 1)
        # A contactless island has no CO.GG marker in the official deck.
        # Required terminal connectivity is checked separately by device_guard.
        source_drain = (active - gc).interacting(co)
        gate = (gc + r["GR"]).edges().inside_part(active)
        expected = gate.extended_out(size).edges().inside_part(source_drain)
        covered = (ends + gaps + cuts).edges()
        for edge in (expected - covered).each():
            span = edge.to_dtype(self.dbu).length()
            msg = f"CO.GG uncovered row {span:.10g} µm, require 0. Align cuts 1 µm from gate"
            yield Violation("CO.GG", msg, "CO", edge.bbox())

    def _edges(self, layer, region, prohibited):
        if not prohibited.is_empty():
            for poly in (region & prohibited).each():
                yield self._overlap("ERR00", layer, poly, f"Move {layer} outside PTECT")
        for item in region.grid_check(self.grid, self.grid).each():
            pt = item.bbox().center()
            x, y = (round(n / self.grid) * self.grid * self.dbu for n in (pt.x, pt.y))
            msg = (f"{layer} ({pt.x*self.dbu:.12g}, {pt.y*self.dbu:.12g}) off {self.tech.grid_um:g} µm grid. "
                   f"Snap to ({x:.12g}, {y:.12g}) µm")
            yield Violation("ERR01", msg, layer, item.bbox())
        for poly in region.each_merged():
            if not poly.is_halfmanhattan():
                for edge in poly.each_edge():
                    if edge.dx() and edge.dy() and abs(edge.dx()) != abs(edge.dy()):
                        angle = math.degrees(math.atan2(abs(edge.dy()), abs(edge.dx())))
                        degrees = f"{angle:.3f}"
                        if degrees in ("0.000", "45.000", "90.000"):
                            degrees = f"{angle:.10f}".rstrip("0")
                        msg = f"{layer} edge {degrees}°. Align to 0°, 45° or 90°"
                        yield Violation("ERR03", msg, layer, edge.bbox())

    def _well_drc(self, r, wells):
        # Report the class-specific repair before the weaker universal S1.
        for rule, a, b, um in _WELL_PAIRS:
            first, second = wells[a], wells[b]
            pairs = (first.space_check(self._u(um)) if a == b else
                     first.separation_check(second, self._u(um)))
            for pair in pairs.each():
                yield self._gauge(rule, "WN", "space", pair, um)
        for inner, um in _WELL_EXTERNAL:
            for pair in r["WN"].separation_check(r[inner], self._u(um)).each():
                yield self._gauge("WN." + inner, "WN", "space", pair, um)
            for poly in r[inner].overlapping(r["WN"]).not_inside(r["WN"]).each():
                yield Violation("WN." + inner, f"WN crosses {inner}. Keep the active entirely inside or outside",
                                "WN", poly.bbox())
        for rule, inner, outer, um in _WELL_ENCLOSURES:
            for pair in r[inner].enclosed_check(wells[outer], self._u(um)).each():
                yield self._gauge(rule, inner, "enclosure", pair, um)

    @in_place_order
    def device_drc(self, r=None):
        """Rules of the device layers. A drawing passes its surroundings.

        GC.R2 follows wires through the whole layout. Only the full report has it.
        """
        if r is None:
            yield from self._part("devices", self.layers, lambda r: self._device_deck(r, self._wells))
            yield from self._floating_guards(self.layers)
        else:
            yield from self._device_deck(r, self._well_roles(r))

    def _device_deck(self, r, wells):
        for layer in ("WN", "AN", "AP", "AR", "AC", "GR", "PO"):
            yield from self._edges(layer, r[layer], r["PTECT"])
        if not r["WN"].is_empty():
            yield from self._well_drc(r, wells)
        for code, well, layer in (("WN.Z1", "WR", "AP"), ("WN.Z2", "WC", "AP"), ("WN.Z3", "WC", "AR")):
            for poly in (wells[well] & r[layer]).each():
                yield self._overlap(code, layer, poly, f"Move {layer} outside {well}")
        if not r["AC"].is_empty():
            yield from self._cap_edges(r, "AN", _AC_EDGES["AN"])
            for poly in (r["AC"] - (r["AN"] & wells["WC"]).holes()).each():
                yield self._polygon_fault("AC.R1", "Surround AC with a closed AN ring inside WC", "AC", poly)
        yield from self._separate("AR.AN", r["AR"], "AN", r["AN"], 4)
        for layer in ("AP", "AN"):
            yield from self._separate("GR." + layer, r["GR"], layer, r[layer], 2.8)
        for layer in ("PO", "AC"):
            for poly in r[layer].non_rectangles().each():
                yield self._polygon_fault(layer + ".W1", f"Use a rectangular {layer}", layer, poly)
        for poly in r["AC"].rectangles().with_bbox_min(self._u(120) + 1, None, False).each():
            b = poly.bbox()
            yield Violation("AC.W1", f"AC width {min(b.width(), b.height())*self.dbu:g} > 120 µm", "AC", b,
                            limit=("≤", 120, None))
        pads = self._bonding(r["PO"])
        for pair in pads.width_check(self._u(70)).each():
            yield self._gauge("PP.W1", "PO", "width", pair, 70)
        for pair in pads.space_check(self._u(_PAD_SPACE)).each():
            yield self._gauge("PP.S1", "PO", "space", pair, _PAD_SPACE)
        for layer, (width, space) in {"PO": (10, _OPENING_SPACE), **_DEVICE_LIMITS}.items():
            if width:
                for pair in r[layer].width_check(self._u(width)).each():
                    yield self._gauge(layer + ".W1", layer, "width", pair, width)
            for pair in r[layer].space_check(self._u(space)).each():
                yield self._gauge(layer + ".S1", layer, "space", pair, space)
        for pair in r["WN"].notch_check(self._u(7)).each():
            yield self._gauge("WN.N1", "WN", "notch", pair, 7)
        for pair in r["AP"].separation_check(r["AN"], self._u(2.8)).each():
            yield self._gauge("AP.AN", "AP", "space", pair, 2.8)
        for p in (r["AP"] & r["AN"]).each():
            yield self._overlap("AP.AN", "AP", p, "Separate AP and AN by ≥ 2.8 µm")

        # TR-1um has minimum trimmed-corner *area*, not a minimum area
        # rule on ordinary routing metal. These thresholds are in µm².
        yield from self._trim("AR", "AR.XY", r["AR"], 0.50)

    def _trim(self, layer, code, parts, minimum):
        for poly in parts.each_merged():
            if poly.num_points() != 8:
                msg = f"{layer} has {poly.num_points()} edges, require 8. Trim to an octagon"
                yield Violation(code, msg, layer, poly.bbox())
        cuts = parts.extents() - parts
        for cut in cuts.with_area(0, round(minimum/self.dbu**2), False).each():
            area = cut.area2() * self.dbu**2 / 2
            msg = f"{layer} corner {area:.12g} < {minimum:g} µm². Increase corner trim"
            yield Violation(code, msg, layer, cut.bbox())

    def _cut_shapes(self, region):
        irregular = region.non_rectangles()
        for poly in irregular.each():
            msg = (f"CO.W1 edges {poly.num_points()}, holes {poly.holes()}. "
                   "Replace with a solid rectangle (4 edges)")
            yield self._polygon_fault("CO.W1", msg, "CO", poly)
        # run.drc width > 97 translates to the negative width test at
        # 97 µm + 1 DBU. A long, narrow cut is not a maximum-width fault.
        limit = self._u(97)
        for poly in region.rectangles().with_bbox_min(limit + 1, None, False).each():
            b = poly.bbox()
            width = min(b.width(), b.height()) * self.dbu
            yield Violation("CO.W1", f"CO.W1 width {width:.10g} > 97 µm. Split or narrow cut", "CO", b,
                            limit=("≤", 97, None))
        for pair in irregular.width_check(limit + 1, negative=True).each():
            # Negative checks return one edge twice, not a width measurement.
            span = pair.first.to_dtype(self.dbu).length()
            msg = f"CO.W1 {span:.10g} µm of edge has no width pair ≤ 97 µm. Split into rectangles"
            yield Violation("CO.W1", msg, "CO", pair.bbox())

    @staticmethod
    def _rectangle_width(poly):
        # Includes rotated rectangular paths. Do not infer normal width
        # from the bbox or from a run of near-right angles.
        if poly.num_points() != 4:
            return None
        edges = list(poly.each_edge())
        if any(a.dx()*b.dx() + a.dy()*b.dy() for a, b in zip(edges, edges[1:])):
            return None
        return min(math.hypot(e.dx(), e.dy()) for e in edges[:2])

    def route_vias(self, layer, width):
        choices = super().route_vias(layer, width)
        if not choices or width <= self.rules[layer].width:
            return choices
        single, = choices
        # Keep the next wire on grid even during entry of an invalid width.
        limit = min(width, self._u(_MAX_METAL_WIDTH))
        step = math.lcm(self.grid, 2)
        inherit = max(single.width, limit // step * step)
        cut = self.rules["V1"]
        # Even arrays need half a pitch on each side of the cursor.
        unit = 2 * self.grid
        pitch = -(-(cut.width + cut.space) // unit) * unit
        extra = max(0, (min(inherit, width) - 2 * max(single.pads.values())) // pitch)
        if inherit == single.width:
            return choices
        return [single._replace(width=inherit, side=n + 1, pitch=pitch,
                                pads={k: r + n * pitch // 2 for k, r in single.pads.items()})
                for n in range(extra, -1, -1)] + choices

    def _wide_metal(self, layer, ordinary):
        # W3 is an erosion test. A bend or a hole can defeat a ruler
        # measurement across the bounding box, so report the surviving area.
        for core in eroded(ordinary, self._u(_MAX_METAL_WIDTH / 2)).each_merged():
            source = ordinary.interacting(pya.Region(core))
            width = self._rectangle_width(next(source.each_merged()))
            measured = f"{width * self.dbu:.10g}" if width is not None else None
            if measured is not None and float(measured) > 45:
                reading = f"width {measured} > 45 µm"
            else:
                area = core.area2() * self.dbu**2 / 2
                reading = f"width limit 45 µm, residual area {area:.10g} µm² (require 0)"
            fault = self._polygon_fault(layer + ".W3", f"{layer} {reading}. Split wide metal", layer, core)
            known = measured is not None and core.is_box()
            yield fault._replace(limit=("≤", 45, float(measured) if known else None))

    @cached_property
    def _pad_sites(self):
        # Index complete openings and existing pad cuts, including cuts
        # extending outside PO. Keep unrelated long wires out of the trial.
        sites = pya.Shapes()
        opening = self.layers["PO"]
        for poly in opening.each_merged():
            sites.insert(self.pad_window(poly.bbox()))
        for cut in self.layers["V1"].interacting(opening).each_merged():
            sites.insert(cut.bbox().enlarged(self._u(_PAD_CUT_ENCLOSURE)))
        return sites

    def pad_window(self, window):
        # A detached single-metal trial cannot reconstruct pad interactions.
        return window.enlarged(self._u(_PAD_EXPANSION + _PAD_CLEARANCE))

    def _pad_drc(self, r, changed):
        opening = r["PO"]
        if opening.is_empty() or not any(k in changed for k in ("M1", "M2", "V1", "GC")):
            return
        cuts = r["V1"].interacting(opening)
        if "V1" in changed:
            for poly in opening.outside(cuts).each_merged():
                yield self._polygon_fault("PO.Z3", "PO without pad via. Restore the pad cut", "PO", poly)
        for layer, outside in (("M1", "PO.Z1"), ("M2", "PO.Z2")):
            metal = r[layer]
            if layer in changed or "V1" in changed:
                for pair in cuts.enclosed_check(metal, self._u(_PAD_CUT_ENCLOSURE)).each():
                    yield self._gauge(layer + ".V1P", layer, "enclosure", pair, _PAD_CUT_ENCLOSURE)
            if layer not in changed and "GC" not in changed:
                continue
            pad = (metal & opening).sized(self._u(_PAD_EXPANSION))
            if layer in changed:
                for poly in (opening - metal).each_merged():
                    yield self._uncovered(outside, "PO", layer, poly, f"Extend {layer} around PO")
                for pair in opening.enclosed_check(metal, self._u(_PAD_EXPANSION)).each():
                    yield self._gauge(layer + ".PO", layer, "enclosure", pair, _PAD_EXPANSION)
            if pad.is_empty():
                continue
            prefix = layer + "P."
            gap = self._u(_PAD_CLEARANCE)
            for other in ("GA", "AA"):
                if other == "AA" and layer not in changed:
                    continue
                mask = (r["GC"] + r["GR"] if other == "GA" else
                        r["AN"] + r["AP"] + r["AC"] + r["AR"])
                for pair in pad.separation_check(mask, gap).each():
                    yield self._gauge(prefix + other, layer, "space", pair, _PAD_CLEARANCE)
                for poly in (pad & mask).each_merged():
                    yield self._overlap(prefix + other, layer, poly, f"Keep {other} ≥ {_PAD_CLEARANCE} µm from pad")
            if layer not in changed:
                continue
            for pair in pad.separation_check(metal, gap, shielded=False).each():
                yield self._gauge(prefix + layer, layer, "space", pair, _PAD_CLEARANCE, spacing=True)
            # Cat-8 PE grows inside the metal in 14 steps, then removes
            # regions surviving the deck's 20 µm minus one DBU opening.
            lead = pad.sized_inside(metal, gap, 14)
            radius = self._u(20) - 1
            for poly in (lead - metal.sized(-radius).sized(radius)).each_merged():
                area = poly.area2() * self.dbu**2 / 2
                msg = f"{prefix}PE residual {area:.10g} µm² (require 0). Widen lead to 40 µm for 14 µm"
                yield self._polygon_fault(prefix + "PE", msg, layer, poly)

    @in_place_order
    def drc(self, r, changed):
        found, repeats = {code: pya.Region() for codes in _REPEATS.values() for code in codes}, []
        for fault in self._deck(r, changed):
            if fault.rule in _REPEATS:
                repeats.append(fault)
                continue
            if fault.rule in found:
                found[fault.rule].insert(fault.box.enlarged(1))
            yield fault
        for fault in repeats:
            site = pya.Region(fault.box.enlarged(1))
            if all(found[code].interacting(site).is_empty() for code in _REPEATS[fault.rule]):
                yield fault

    def _deck(self, r, changed):
        """PDK rule identifiers from TR-1um/tech/drc/run.drc."""
        if any(layer not in self.rules for layer in changed):
            # A well or ESD marker alone can change which cuts are MOS cuts.
            changed = self.rules
        # The layout as a whole is checked again after each edit, which mostly changes one layer.
        whole = r is self.layers and changed is self.rules

        def part(name, check):
            if whole:
                return self._part(name, r, check)
            return r.part(name, check) if isinstance(r, Reads) else check(r)

        for layer in changed:
            yield from part(layer, lambda r: self._layer_deck(r, layer))
        if "M1" in changed or "CO" in changed:
            yield from part("guard ring", self._guard_ring)
        yield from part("pads", lambda r: self._pad_drc(r, changed))
        contacts = ()
        if "GC" in changed or "CO" in changed:
            clearance, contacts = self._checked_mos(r)
            if "GC" in changed:
                yield from clearance
        if "CO" in changed:
            yield from part("landings", self._landings)
        if "V1" in changed:
            yield from part("via size", self._via_size)
        enclosures = _VIA_ENCLOSURES + (("M1.CO", "CO.Z3", "CO", "M1", 0.8),)
        for rule in enclosures:
            if rule[2] in changed or rule[3] in changed:
                yield from part(rule[0], lambda r: self._enclosure(r, *rule))
        yield from contacts
        if "V1" in changed or "CO" in changed or "GC" in changed or "M1" in changed:
            if "CO" in changed:
                yield from part("large contacts", self._large_contacts)
            yield from part("contacts on poly", self._contacts_on_poly)
            yield from part("contact metal", self._contact_metal)
            yield from part("via contacts", self._via_contacts)
        if "M1" in changed or "CO" in changed or "GC" in changed:
            yield from part("capacitor ring", self._cap_ring)
        yield from part("metal", lambda r: self._metal_tapeout(r, changed))
        yield from self._pad_tapeout(r, changed)

    def _layer_deck(self, r, layer):
        """The rules of one routing layer and its cuts."""
        region, rule = r[layer], self.rules[layer]
        yield from self._edges(layer, region, r["PTECT"])
        if layer == "CO":
            yield from self._cut_shapes(region)
        # 02_Device.drc selects whole merged cuts, including edge contact.
        ordinary = region
        if layer == "V1":
            pads = region.interacting(r["PO"])
            ordinary = region - pads
            for pair in pads.width_check(self._u(60)).each():
                yield self._gauge("V1.WP", layer, "width", pair, 60)
        for pair in ordinary.width_check(rule.width).each():
            kind = "cut width" if layer == "V1" else "width"
            yield self._gauge(self.width_code(layer), layer, kind, pair, rule.width*self.dbu, exact=layer == "V1")
        # run.drc applies S1 to both inter-polygon spacing and notches.
        for pair in region.isolated_check(rule.space).each():
            yield self._gauge(layer + ".S1", layer, "space", pair, rule.space*self.dbu, spacing=True)
        for pair in region.notch_check(rule.space).each():
            yield self._gauge(layer + ".S1", layer, "notch", pair, rule.space*self.dbu)
        if layer == "M1":
            wide = self.wide_region(layer, region)
            if not wide.is_empty():
                for pair in region.space_check(self._u(2)).each():
                    if not wide.interacting(pya.Region(pair.polygon(0))).is_empty():
                        yield self._gauge("M1.SW", layer, "space", pair, 2, spacing=True)
        if layer in ("M1", "M2"):
            r["SCRB"]  # The source of _die.
            if self._die is not None:
                scribe = region - self._die
                inside = region & self._die
                pairs = scribe.separation_check(inside, self._u(_SCRIBE_SPACE), shielded=False)
                for pair in pairs.each():
                    yield self._gauge(layer + ".SCR", layer, "space", pair, _SCRIBE_SPACE)
            ordinary = region - (region & r["PO"]).sized(self._u(_PAD_EXPANSION))
            if layer == "M1":
                ordinary -= r["AC"]
            yield from self._wide_metal(layer, ordinary)

    def _guard_ring(self, r):
        if r["AC"].is_empty():
            return
        wc = r["WN"].covering(r["AC"])
        metal = (r["M1"] & wc & r["AN"]).interacting(r["CO"])
        shrink = self._u(1.8) - 1
        gaps = (r["AN"].interacting(metal) - metal).sized(-shrink).sized(shrink)
        for poly in gaps.each_merged():
            b = poly.bbox()
            span = max(b.width(), b.height())
            if span != self._u(10):
                msg = f"Guard ring gap {span*self.dbu:g} µm. Set to 10 µm"
                yield self._polygon_fault("M1.SC", msg, "M1", poly)

    def _landings(self, r):
        # Only facing enclosure edges participate. CO on poly or another
        # active type does not require a separate AP or AN landing.
        for active in ("AP", "AN"):
            for pair in r["CO"].enclosed_check(r[active], self._u(0.8)).each():
                yield self._gauge("CO." + active, "CO", "enclosure", pair, 0.8)

    def _via_size(self, r):
        for p in r["V1"].not_interacting(r["PO"]).each_merged():
            b = p.bbox()
            if b.width() != self._u(1.4) or b.height() != self._u(1.4):
                reading = f"bbox {b.width()*self.dbu:.10g} × {b.height()*self.dbu:.10g} µm"
            elif not p.is_box():
                reading = f"area {p.area2()*self.dbu**2/2:.12g} < 1.96 µm²"
            else:
                continue
            msg = f"V1.W1 {reading}. Use a 1.4 × 1.4 µm square"
            yield Violation("V1.W1", msg, "V1", b, limit=("=", 1.4, None))

    def _enclosure(self, r, code, outside, inner, outer, um):
        for p in (r[inner] - r[outer]).each():
            yield self._uncovered(outside, inner, outer, p, f"Extend {outer} to enclose by ≥ {um:g} µm")
        for pair in r[inner].enclosed_check(r[outer], self._u(um)).each():
            yield self._gauge(code, inner, "enclosure", pair, um)

    def _large(self, r):
        return r["CO"].with_area(round(1.5 / self.dbu**2), None, False)

    def _large_contacts(self, r):
        large = self._large(r)
        if large.is_empty():
            return
        # Two large contacts occur in both inputs. Keep one marker
        # per unordered edge pair, even if both directions fail.
        seen = set()
        for pair in large.separation_check(r["CO"], self._u(1.6), shielded=False).each():
            key = frozenset((pair.first, pair.second))
            if key not in seen:
                seen.add(key)
                yield self._gauge("CO.CL", "CO", "space", pair, 1.6)

    def _contacts_on_poly(self, r):
        for p in (self._large(r) & (r["GC"] + r["GR"])).each():
            yield self._overlap("CL.GC", "CO", p, "Move ≥ 1.5 µm² contact off poly")

    def _contact_metal(self, r):
        for pair in self._large(r).enclosed_check(r["M1"], self._u(1.2)).each():
            yield self._gauge("M1.CL", "M1", "enclosure", pair, 1.2)
        for pair in (r["CO"] & r["AC"]).enclosed_check(r["M1"], self._u(1.3)).each():
            yield self._gauge("M1.CC", "M1", "enclosure", pair, 1.3)

    def _via_contacts(self, r):
        via = r["V1"]
        for code, other, um in (("V1.GA", r["GC"] + r["GR"], 1.2),
                                ("V1.CO", r["CO"], 1), ("V1.CL", self._large(r), 1.4)):
            for pair in via.separation_check(other, self._u(um)).each():
                yield self._gauge(code, "V1", "space", pair, um)
            for p in (via & other).each():
                yield self._overlap(code, "V1", p, f"Separate by ≥ {um:g} µm")


def compare_lvs(lines):
    # A mismatch also returns exit code zero. Missing or contradictory records
    # are a failed verification, never evidence that a circuit matches.
    ok = "INFO : Congratulations! Netlists match." in lines
    mismatch = "ERROR : Netlists don't match" in lines
    required = ("Starting TR-1um LVS Comparison in strict port mode",
                "Unset equivalent_pins for STDCELL (strict_stdcel_pins=true)",
                "flag_missing_ports enabled: missing/mislabeled top-level ports are treated as errors")
    if ok == mismatch or any(lines.count(line) != 1 for line in required):
        raise RuntimeError("No unambiguous strict TR-1um LVS result")
    return ok


TR1UM = Technology(
    name="TR-1um", grid_um=0.05, layers=LAYERS, widths_spaces=_RULES,
    labels={"M1": (48, 0), "M2": (49, 0)}, routing=("M1", "M2", "GC"),
    connections=_STACK, globals={"PTAP": "SUB"}, rules_type=Rules,
    landings={"Via": (("M1", 1.7), ("V1", 0.7), ("M2", 1.7)),
              "Contact": (("M1", 1.3), ("CO", 0.5), ("GC", 1.3))},
    wide={"M1": (10, 2)}, halo_um=3, channel_gap_um=16.0,
    movable=frozenset(("AP", "AN", "WN", "AR", "AC", "GR")),
    internal=frozenset(("CO", "GC")),
    devices_module=".schematic_tr1um",
    demo_schematic="libs.tech/xschem/TR-1um_5_stdcell/INV_X1.sch",
    drc_deck="libs.tech/klayout/tech/drc/run.drc",
    lvs_options=(("strict_stdcel_pins", "true"),), compare_lvs=compare_lvs,
    lvs_deck="libs.tech/klayout/tech/lvs/run.lvs",
    # scripts/pre_check.py and pdk/profiles/tr1um.yaml of OpenSUSI/TR-1um_MPW_template_2027 (b5a006b).
    submission=Submission(
        "libs.tech/klayout/tech/drc/run_mdp.drc", "libs.tech/klayout/tech/drc/run_IP62.drc",
        dbu=.001, die=2500, frames=("OSS_FRAME", "OSS_FRAME_GIO", "OSS_FRAME_TEG"),
        prefix="tr_1um_", forbidden="FILL1",
        lvs_options=(("spice_format", "lvs"),),
        models=("NMOS", "PMOS", "NMOSE", "DN", "DP", "F_RS", "F_RR", "F_CSIO")),
)
