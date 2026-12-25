# SPDX-License-Identifier: GPL-3.0-or-later
"""Plain names for TR-1um layers, terminals and official DRC categories."""
import re

from .tech import pya
from .wording import say

_LAYERS = {
    "M1": ("1層目の金属 (M1)", "first metal (M1)"),
    "M2": ("2層目の金属 (M2)", "second metal (M2)"),
    "V1": ("M1とM2をつなぐビア (V1)", "via between M1 and M2 (V1)"),
    "CO": ("コンタクト (CO)", "contact (CO)"),
    "GC": ("ポリシリコン (GC)", "polysilicon (GC)"),
    "GA": ("トランジスタのゲート (GC)", "transistor gate (GC)"),
    "GR": ("抵抗のポリシリコン (GR)", "resistor polysilicon (GR)"),
    "AN": ("N+ 拡散 (AN)", "N+ diffusion (AN)"),
    "AP": ("P+ 拡散 (AP)", "P+ diffusion (AP)"),
    "DN": ("N+ ダイオードの拡散 (AN)", "N+ diode diffusion (AN)"),
    "DP": ("P+ ダイオードの拡散 (AP)", "P+ diode diffusion (AP)"),
    "AR": ("抵抗の拡散 (AR)", "resistor diffusion (AR)"),
    "AC": ("容量の拡散 (AC)", "capacitor diffusion (AC)"),
    "WN": ("N ウェル (WN)", "N-well (WN)"),
    "NW": ("N ウェル (WN)", "N-well (WN)"),
    "NTAP": ("N ウェルへの接続 (AN)", "N-well tie (AN)"),
    "PTAP": ("基板への接続 (AP)", "substrate tie (AP)"),
    "PO": ("パッドの開口 (PO)", "pad opening (PO)"),
    "AA": ("拡散 (AN や AP)", "diffusion (AN or AP)"),
}
# Categories with a restriction in brackets, e.g. CO(D), keep it visible.
_ZONES = {"WN(R)": ("抵抗用の N ウェル", "resistor N-well"),
          "WN(C)": ("容量用の N ウェル", "capacitor N-well"),
          "WN(M)": ("PMOS 用の N ウェル", "PMOS N-well"),
          "M1(S)": ("チップの外周の M1", "M1 at the die edge"),
          "M2(S)": ("チップの外周の M2", "M2 at the die edge"),
          "M1(W)": ("幅 10 µm を超える M1", "M1 wider than 10 µm")}

_PINS = {"D": ("ドレイン", "drain"), "S": ("ソース", "source"), "G": ("ゲート", "gate"),
         "BG": ("基板端子", "body"), "PLUS": ("＋側", "plus"), "MINUS": ("−側", "minus"),
         "SUB": ("基板端子", "body")}
_MODELS = {"NMOS": ("NMOS トランジスタ", "NMOS transistor"),
           "PMOS": ("PMOS トランジスタ", "PMOS transistor"),
           "DN": ("N+ ダイオード", "N+ diode"), "DP": ("P+ ダイオード", "P+ diode"),
           "F_RS": ("ポリ抵抗", "poly resistor"), "F_RR": ("拡散抵抗", "diffused resistor"),
           "F_CSIO": ("MOS 容量", "MOS capacitor")}


def layer(name):
    if name in _ZONES:
        return say(*_ZONES[name])
    if "+" in name:
        return say("か", " or ").join(layer(part) for part in name.split("+"))
    base = re.sub(r"\(.*", "", name)
    if base not in _LAYERS:
        return name
    text = say(*_LAYERS[base])
    # CO(D) is a contact with its own rule. Keep the official qualifier.
    return text if base == name else f"{text.rpartition(' (')[0]} [{name}]"


def pin(name):
    base, _, index = name.partition("[")
    if base not in _PINS:
        return name
    return f"{say(*_PINS[base])} ({name})"


def model(name):
    return say(*_MODELS[name]) if name in _MODELS else name


def sites(device):
    """Where the deck finds this device: channel boxes around the origin, µm."""
    w, l = device["w"], device["l"]
    if device["model"] not in ("NMOS", "PMOS"):
        half = min(w, l) / 2
        return [(-half, -half, half, half)]
    nf = device.get("nf", 1)
    width = round(w / nf, 1)
    centers = [(i - (nf - 1) / 2) * (l + 3) for i in range(nf)]
    return [(x - l / 2, -width / 2, x + l / 2, width / 2) for x in centers]


def channels(layers):
    """Every place that extracts as a transistor. 02_Device.drc: MN & GC and MP & GC."""
    gate, well = layers["GC"], layers["WN"]
    return {"NMOS": (gate & layers["AN"]) - well - layers["ESD"],
            "PMOS": (gate & layers["AP"] & well) - layers["ESD"]}


def unrecognized(kind, box, layers):
    """(reason, repair or "") when nothing in this box extracts as the transistor."""
    place, active = pya.Region(box), "AN" if kind == "NMOS" else "AP"
    for name in ("GC", active):
        if (place & layers[name]).is_empty():
            return say(f"ここには {layer(name)} がありません。", f"There is no {layer(name)} here."), ""
    return misplaced(kind, box, layers) or (
        say("素子を作る層の形が崩れています。", "The layers that form the device are damaged."), "")


def misplaced(kind, box, layers):
    """(reason, repair) when another layer changes a transistor, or only a part of it."""
    place = pya.Region(box)
    if not (place & layers["ESD"]).is_empty():
        return (say("ESD の層が重なっているので、別の種類の素子になっています。",
                    "The ESD layer covers it, which makes it a different kind of device."),
                say("ESD の層を、この素子から離してください。", "Move the ESD layer away from this device."))
    if kind == "NMOS" and not (place & layers["WN"]).is_empty():
        return (say("N ウェル (WN) が重なっています。NMOS は N ウェルの外に置きます。",
                    "An N-well (WN) covers it. NMOS transistors belong outside of N-wells."),
                say("N ウェルか素子を動かして、離してください。", "Move the N-well or the device away from the other."))
    if kind == "PMOS" and not (place - layers["WN"]).is_empty():
        return (say("N ウェル (WN) に囲まれていません。PMOS は N ウェルの中に置きます。",
                    "The N-well (WN) does not enclose it. PMOS transistors belong inside one."),
                say("N ウェルで、この素子の全体を囲んでください。", "Enclose the whole device in an N-well."))
    return None


def tolerance(kind, name):
    """Relative deviation that 03_Extract.lvs accepts."""
    if kind in ("NMOS", "PMOS"):
        return .01 if name == "W" else 0
    return 0 if kind in ("DN", "DP") else .01


_FORMS = {"NMOS": ("ポリシリコン (GC) が拡散 (AN や AP) を横切る場所", "polysilicon (GC) crosses diffusion (AN or AP)"),
          "DN": ("N+ 拡散 (AN) だけを N ウェルの外に描いた場所", "N+ diffusion (AN) lies alone outside of an N-well"),
          "DP": ("P+ 拡散 (AP) だけを N ウェルの中に描いた場所", "P+ diffusion (AP) lies alone inside an N-well"),
          "F_RS": ("抵抗のポリシリコン (GR) にコンタクトを置いた場所", "resistor polysilicon (GR) has contacts"),
          "F_RR": ("抵抗の拡散 (AR) にコンタクトを置いた場所", "resistor diffusion (AR) has contacts"),
          "F_CSIO": ("ポリシリコン (GC) が容量の拡散 (AC) に重なる場所", "polysilicon (GC) covers capacitor diffusion (AC)")}
_FORMS["PMOS"] = _FORMS["NMOS"]
_DRAWN = {"NMOS": ("AN", "GC"), "PMOS": ("AP", "GC"), "DN": ("AN",), "DP": ("AP",),
          "F_RS": ("GR",), "F_RR": ("AR",), "F_CSIO": ("AC", "GC")}


def device_advice(kind):
    """How to get rid of a device that nobody wanted."""
    if kind not in _FORMS:
        return say("この素子を作っている図形を消してください。", "Delete the shapes that form this device.")
    name, place = model(kind), say(*_FORMS[kind])
    return say(f"{name}は、{place}にできます。ここの図形を動かすか消してください。",
               f"A device of type {name} appears where {place}. Move or delete the shapes here.")


def drawn(kind):
    """The layers whose shapes form this device, the one with its size first."""
    return _DRAWN.get(kind, ())


def size_advice(kind):
    names = say(" や ", " or ").join(layer(name) for name in _DRAWN.get(kind, ())) or kind
    return say(f"素子の中や上に、{names} を描き足していないか確かめてください。", f"Check for {names} drawn over the device.")


def substrate(devices):
    """(explanation, repair) when two nets meet in the P substrate."""
    text = say("P 基板を通してつながっています。基板への接続 (P+) は、チップ全体で 1 つの配線になります。",
               "They meet through the P substrate. All P+ substrate ties form a single net.")
    if devices:
        return text, say(f"{devices} の基板端子につながっている配線を外すか、GND などの基板の電位に直してください。",
                         f"Take the wire off the body terminal of {devices}, or connect it to the substrate net.")
    return text, say("赤い P+ の基板への接続を消すか、つなぐ配線を GND などの基板の電位に直してください。",
                     "Delete the P+ tie marked in red, or connect it to the substrate net, usually ground.")


_CODES = {
    "GA.CO": (("ゲートに配線がつながっていない", "A gate has no contact"),
              ("このゲートのポリシリコン (GC) に、コンタクトが 1 つもありません。",
               "The polysilicon (GC) of this gate has no contact."),
              ("コンタクトを置いて M1 とつないでください。使わない GC なら消してください。",
               "Add a contact to M1, or delete the polysilicon if it is not needed.")),
    "GC.ANT": (("ゲートがどの素子にもつながっていない", "A gate is not connected to any device"),
               ("ゲートにたまる電荷の逃げ道がありません。製造中にゲートの膜が壊れるおそれがあります。",
                "Charge on this gate has nowhere to go. The gate oxide can be damaged in fabrication."),
               ("このゲートの配線を、つなぐ相手のトランジスタのドレインやソースまで引いてください。"
                "回路の外から来る信号なら、ピンの名前が付いているか確かめてください。",
                "Finish the wire from this gate to the drain or source that drives it. "
                "For an external signal, check that the wire carries its port label.")),
    "ERR01": (("格子からずれている", "Off the grid"),
              ("図形の角が 0.05 µm の格子に乗っていません。",
               "A corner of this shape is not on the 0.05 µm grid."),
              ("図形を選んで、角を 0.05 µm の格子に合わせてください。",
               "Move the corners onto the 0.05 µm grid.")),
    "ERR02": (("図形がねじれている", "The outline crosses itself"),
              ("輪郭が自分自身と交差しています。", "This outline crosses itself."),
              ("この図形を消して、描き直してください。", "Delete this shape and draw it again.")),
    "ERR03": (("斜めの角度が使えない", "This angle is not allowed"),
              ("辺は縦・横・45 度だけが使えます。", "Edges must be horizontal, vertical or at 45°."),
              ("この辺を縦・横・45 度に直してください。",
               "Make this edge horizontal, vertical or 45°.")),
    "ERR00": (("図形を置けない範囲に入っている", "Inside a prohibited area"),
              ("保護された範囲 (PTECT) に図形があります。", "This shape lies in a protected area (PTECT)."),
              ("図形を範囲の外へ動かしてください。", "Move the shape out of this area.")),
    "M1.SC": (("容量を囲む M1 の切れ目が 10 µm ではない", "The M1 gap around a capacitor is not 10 µm"),
              ("容量 (CSIO) を囲む N+ 拡散 (AN) の上で、M1 が途切れる長さは 10 µm ちょうどに決められています。",
               "Where M1 is interrupted on the N+ ring (AN) around a capacitor (CSIO), the gap must be exactly 10 µm."),
              ("M1 の切れ目を 10 µm にしてください。", "Make the gap in M1 exactly 10 µm.")),
    "RS.SZ": (("ポリシリコンの抵抗 (GR) の幅が、使える値ではない", "This width is not allowed for a poly resistor (GR)"),
              ("幅は 4、6、12、20 µm のどれかでなければなりません。", "The width must be 4, 6, 12 or 20 µm."),
              ("抵抗の幅を、使える値に直してください。", "Change the resistor to one of these widths.")),
    "RR.SZ": (("拡散の抵抗 (AR) の幅が、使える値ではない", "This width is not allowed for a diffused resistor (AR)"),
              ("幅は 2.8、4、6、12、20 µm のどれかでなければなりません。", "The width must be 2.8, 4, 6, 12 or 20 µm."),
              ("抵抗の幅を、使える値に直してください。", "Change the resistor to one of these widths.")),
}
# overlapping(X).not_inside(X): fully inside and fully outside are both fine.
STRADDLE = frozenset(("WN.AP", "WN.AN", "APE.CO", "ANE.CO"))
# These limit the length of a shared edge. The two marked edges are always
# close together, so their distance is not the width or length in question.
PROJECTED = frozenset(("AP.WM", "AP.LM", "AN.WM", "AN.LM", "AR.W1", "AR.L1", "GR.W1", "GR.L1",
                       "APE.WM", "APE.LM", "ANE.WM", "ANE.LM"))
# One floating gate net is reported once for each of its polysilicon shapes.
WHOLE_NET = frozenset(("GC.ANT",))
_OLD = ((re.compile(r"(M[12]) SP ER ([\d.]+)$"), "{} Smin < {}"),
        (re.compile(r"(M[12]) MAXWIDTH ([\d.]+)$"), "{} Wmax > {}"))
_LIMIT = re.compile(r"(?P<first>[A-Z0-9]+(?:\([A-Z0-9]+\))?)(?:-(?P<second>[A-Z0-9+]+(?:\([A-Z0-9]+\))?))?\s+"
                    r"(?P<kind>[WSNEFL])(?P<bound>min|max|fix)\s*(?P<sign><=|>=|<|>|!=)\s*(?P<value>[\d.]+)")
_PAIR = re.compile(r"(?P<first>\S+)\s+(?P<how>over|overlap|outside)\s+(?P<second>\S+)")


def drc(code, text):
    """(title, explanation, repair, minimum in µm to compare with the marked distance or None)."""
    if code in _CODES:
        title, body, repair = _CODES[code]
        named = re.match(r"\s*([A-Z0-9]+)\b", text)
        prefix = layer(named[1]) + " · " if code.startswith("ERR") and named else ""
        return prefix + say(*title), say(*body), say(*repair), None
    plain = text
    for pattern, form in _OLD:
        match = pattern.match(text)
        plain = form.format(*match.groups()) if match else plain
    match = _LIMIT.match(plain)
    if match:
        title, body, repair, limit = _limit(match)
        if "off-center/missing" in text:
            name = layer(match["first"])
            title += say("、または位置や数が合わない", ", or it is off-center or missing")
            body += say(f"{name}が中央からずれているか、足りないときにも、この違反になります。",
                        f" The same violation appears when a {name} is off-center or missing.")
            repair += say("端から端まで、決まった間隔で並べてください。", " Place them at the fixed pitch along the whole edge.")
        return title, body, repair, None if code in PROJECTED else limit
    match = _PAIR.match(text)
    if not match:
        return (text or code, say("公式 DRC の規則に合っていません。", "This violates an official DRC rule."),
                say("赤い印の場所を確かめてください。", "Check the place marked in red."), None)
    a, b = layer(match["first"]), layer(match["second"])
    if code in STRADDLE:
        return (say(f"{b} が {a} の境界をまたいでいる", f"{b} crosses the edge of {a}"),
                say(f"{b} は、全体が {a} の中にあるか、全体が外にある必要があります。",
                    f"{b} must lie completely inside or completely outside of {a}."),
                say(f"{b} を動かすか {a} の大きさを変えて、境界にかからないようにしてください。",
                    f"Move {b} or resize {a} so that the edge does not cross it."), None)
    if match["how"] == "outside":
        return (say(f"{a} が {b} からはみ出している", f"{a} is not covered by {b}"),
                say(f"{a} は、全体が {b} と重なっている必要があります。", f"{b} must cover all of {a}."),
                say(f"{b} を広げるか、{a} を中へ動かしてください。", f"Extend {b} or move {a} inside it."), None)
    return (say(f"{a} と {b} が重なっている", f"{a} overlaps {b}"),
            say("この 2 つは重ねられません。", "These two layers must not overlap."),
            say("どちらかを動かして離してください。", "Move one of them away."), None)


def _limit(match):
    a, b = layer(match["first"]), match["second"] and layer(match["second"])
    kind, bound, value = match["kind"], match["bound"], float(match["value"])
    size = f"{value:g} µm"
    if bound == "fix":
        what = {"W": ("幅", "width"), "S": ("間隔", "spacing")}.get(kind, ("余裕", "margin"))
        if b and a != b:
            pair = say(f"{a} と {b} ", f"{a} to {b}")
        else:
            pair = say(f"{a} どうし", f"{a} to {a}") if b else f"{a} "
        return (say(f"{pair}の{what[0]}が決まった値と違う", f"{pair}: the {what[1]} is not the required value"),
                say(f"{what[0]}は {size} ちょうどに決められています。", f"The {what[1]} must be exactly {size}."),
                say(f"{what[0]}を {size} にしてください。", f"Set the {what[1]} to {size}."), None)
    if kind in "WL":
        ja, en = ("幅", "width") if kind == "W" else ("長さ", "length")
        if bound == "min":
            return (say(f"{a} の{ja}が足りない", f"{a} is too " + ("narrow" if kind == "W" else "short")),
                    say(f"{ja}は {size} 以上必要です。", f"The {en} must be at least {size}."),
                    say(f"{ja}を {size} 以上に広げてください。", f"Widen it to at least {size}."
                        if kind == "W" else f"Lengthen it to at least {size}."), value)
        return (say(f"{a} の{ja}が大きすぎる", f"{a} is too " + ("wide" if kind == "W" else "long")),
                say(f"{ja}は {size} 以下でなければなりません。", f"The {en} must not exceed {size}."),
                say(f"{ja}を {size} 以下にしてください。", f"Reduce it to {size} or less."), None)
    if kind == "N":
        return (say(f"{a} のくぼみが狭すぎる", f"A notch in {a} is too narrow"),
                say(f"同じ図形の中のすき間も {size} 以上必要です。", f"A gap within one shape must be at least {size}."),
                say(f"くぼみを埋めるか、{size} 以上に広げてください。", f"Fill the notch or open it to {size}."), value)
    if kind == "S":
        pair = say(f"{a} と {b} ", f"{a} and {b}") if b else say(f"{a} どうし", f"Two {a} shapes")
        return (say(f"{pair}が近すぎる", f"{pair} are too close"),
                say(f"間を {size} 以上あける必要があります。", f"They must be at least {size} apart."),
                say(f"どちらかを動かして、{size} 以上離してください。", f"Move one until they are {size} apart."), value)
    # Emin reads inner-outer, Fmin reads outer-inner in the official names.
    inner, outer = (a, b) if kind == "E" else (b, a)
    if outer is None or inner is None:
        inner = outer = a
    return (say(f"{outer} が {inner} のまわりに足りない", f"{outer} does not extend far enough around {inner}"),
            say(f"{inner} の外側に、{outer} が {size} 以上必要です。",
                f"{outer} must extend at least {size} beyond {inner}."),
            say(f"{outer} を広げるか、{inner} を内側へ動かしてください。",
                f"Extend {outer} or move {inner} inward."), value)


_SHORT = {"GA.CO": ("コンタクトのないゲート", "gate without contact"), "GC.ANT": ("浮遊ゲート", "floating gate"),
          "ERR01": ("格子ずれ", "off grid"), "ERR02": ("ねじれた図形", "crossed outline"),
          "ERR03": ("使えない角度", "angle"), "ERR00": ("置けない範囲", "prohibited area")}
# These name their fixed sizes only in the drawing manual.
_CHOICES = {"M1.SC": (("M1 切れ目", "M1 gap"), "10"), "RS.SZ": (("GR 幅", "GR width"), "4, 6, 12, 20"),
            "RR.SZ": (("AR 幅", "AR width"), "2.8, 4, 6, 12, 20")}
_KINDS = {"W": ("幅", "width", "width"), "L": ("長さ", "length", "width"), "S": ("間隔", "clearance", "space"),
          "N": ("切り欠き", "notch", "space"), "E": ("包囲", "enclosure", "enclosure"),
          "F": ("包囲", "enclosure", "enclosure")}


def brief(code, text):
    """(name, limit) of a rule. The name starts with its kind and never holds a value.

    limit is (sign, value, kind, comparison of the deck). The comparison is empty
    where the marked edges do not show the length in question.
    """
    if code in _SHORT:
        named = re.match(r"\s*([A-Z0-9]+)\b", text)
        where = named[1] if code.startswith("ERR") and named else code[:2]
        return f"{say(*_SHORT[code])} ({where})", ()
    if code in _CHOICES:
        name, values = _CHOICES[code]
        return say(*name) + say(f" (指定 {values})", f" (required {values})"), ()
    for pattern, form in _OLD:
        match = pattern.match(text)
        text = form.format(*match.groups()) if match else text
    match = _LIMIT.match(text)
    if match:
        a, b, kind = match["first"], match["second"] or match["first"], match["kind"]
        ja, en, shape = _KINDS[kind]
        if kind in "EF":
            inner, outer = (a, b) if kind == "E" else (b, a)
            name = say(f"{inner} の {outer} {ja}", f"{outer} {en} of {inner}")
        else:
            name = f"{a} {say(ja, en)}" if a == b else say(f"{a} と {b} の{ja}", f"{a} to {b} {en}")
        return name, ({"min": "≥", "max": "≤", "fix": "="}[match["bound"]], float(match["value"]), shape,
                      "" if code in PROJECTED else match["sign"])
    match = _PAIR.match(text)
    if not match:
        return text or code, ()
    a, b = match["first"], match["second"]
    if code in STRADDLE:
        return say(f"境界またぎ ({b}, {a})", f"crossed edge ({b}, {a})"), ()
    if match["how"] == "outside":
        return say(f"はみ出し ({a}, {b})", f"not covered ({a}, {b})"), ()
    return say(f"重なり ({a}, {b})", f"overlap ({a}, {b})"), ()
