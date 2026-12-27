# SPDX-License-Identifier: GPL-3.0-or-later
"""Turn an official verification result into problems a beginner can fix.

The verdict always comes from the official decks. This module only reads the
same layout and schematic to say where and why they differ. When it cannot,
it says so and leaves the official result as the answer.
"""
from collections import defaultdict

from .explain_devices import Devices
from .explain_layout import (BLUE, GOLD, RED, SIDES, Check, Mark, Problem, fault_problem, target_name,  # noqa: F401
                             words)
from .explain_nets import Nets
from .tech import pya
from .wording import say

_ORDER = ("missing", "stale", "port", "terminal", "short", "miswired", "open", "label", "broken", "extra", "size")


def _merged(problems):
    """Report one mistake in a shared block once, with every use of it."""
    result = []
    for problem in problems:
        if problem.scopes:
            same = next((k for k, other in enumerate(result)
                         if other.key == problem.key and not set(other.scopes) & set(problem.scopes)), None)
            if same is not None:
                result[same] = result[same]._replace(scopes=result[same].scopes + problem.scopes)
                continue
        result.append(problem)
    for problem in result:
        count = len(problem.scopes)
        if count > 1:
            text = say(f"同じ間違いが {count} か所にあります。共通のブロックの中なので、1 度直せば全部直ります。",
                       f"The same mistake appears in {count} places. "
                       "It is inside a shared block, so one repair fixes all.")
            problem = problem._replace(body=(*problem.body, text))
        elif count:
            text = say(f"この間違いは、ブロック {problem.scopes[0]} の中にあります。",
                       f"This mistake is inside block {problem.scopes[0]}.")
            problem = problem._replace(body=(*problem.body, text))
        yield problem


def connections(top, project, database=None, occurrences=None):
    """All differences found between a layout and its schematic."""
    check = Check(top, project)
    terminals = check.terminals
    devices = Devices(check, database, occurrences)
    # A device of another size is measured like one that was drawn over.
    listed = {f.key for f in terminals.faults}
    faults = terminals.faults + [f for f in terminals.recounted.values() if f.key not in listed]
    found = [fault_problem(f, terminals.resized.get(f.label)) for f in faults
             if not (f.kind == "stale" and f.label in terminals.resized and f.label in devices.faults)]
    if check.terminals.anchors:
        # A whole device of another size can still be shorted by a wire.
        found.extend(Nets(check, devices.faults.keys() - terminals.resized.keys()).problems())
    wired = not any(p.kind in ("missing", "stale", "terminal", "short", "miswired", "open") for p in found)
    found.extend(devices.problems(wired))
    found = list(_merged(found))
    found.sort(key=lambda p: _ORDER.index(p.kind))
    return found, check.terminals.reason


def unknown(reason, official):
    body = [say("レイアウトは回路図と一致していませんが、原因を特定できませんでした。",
                "The layout does not match the schematic, but the cause could not be identified.")]
    if reason:
        body.append(reason)
    if official:
        body.append(say("公式の結果: ", "Official result: ") + official)
    return Problem("unknown", say("回路図と一致しない(原因は特定できていない)", "Mismatch with an unidentified cause"),
                   tuple(body), say("「公式の結果」を開いて、対応が取れなかった配線と素子を確かめてください。",
                                    "Open the official result and check the unmatched nets and devices."),
                   brief=say("原因不明", "cause unknown"))


def unexplained_rules(count):
    return Problem("rule", say("設計規則の違反がある(説明を作れなかった)",
                               "Design rule violations that could not be explained"),
                   (say(f"公式 DRC は {count} か所の違反を見つけています。", f"The official DRC found {count} violations."),),
                   say("「公式の結果」を開いて、違反の場所を確かめてください。", "Open the official result to find the places."),
                   brief=say(f"原因不明 (DRC {count} 件)", f"cause unknown (DRC {count})"))


def rules(findings, wording=None, brief=None):
    """One problem per design rule, however many markers it has."""
    groups = defaultdict(list)
    for f in findings:
        groups[f.code, f.text].append(f)
    names = words()
    same = {}
    for (code, text), places in groups.items():
        describe = wording or names and names.drc
        title, body, repair, limit = describe(code, text) if describe else (text or code, "", "", None)
        if names and code in names.WHOLE_NET:
            places = _by_net(places)
        if title not in same:
            same[title] = code, text, body, repair, limit, places
            continue
        # The official deck checks some limits twice under different names.
        _combine(same[title][-1], places)
    for title, (code, text, body, repair, limit, places) in same.items():
        short = brief or names and names.brief
        name, limits = short(code, text) if short else (code, ())
        yield Problem("rule", title, tuple(filter(None, (body,))), repair, places[0].box,
                      net=places[0].net, places=tuple(places), key=("rule", code, text, limit),
                      brief=name, limit=limits)


def _combine(known, places):
    """Match another rule to the first row at the same place, in report order."""
    before, changed = pya.Shapes(), pya.Shapes()

    def index(boxes, row):
        boxes.insert(known[row].box.enlarged(1), pya.Layout.properties_id({1: row}))

    for row in range(len(known)):
        index(before, row)
    for place in places:
        # A marker away from every earlier rule starts its own row. Near
        # one, consider also the rows added or resized by this rule so far.
        hits = [] if place.box.empty() else [s.property(1) for s in before.each_touching(place.box)]
        if hits:
            hits.extend(s.property(1) for s in changed.each_touching(place.box))
        twin = min((i for i in hits if _same_place(known[i].box, place.box)), default=None)
        if twin is None:
            known.append(place)
            index(changed, len(known) - 1)
            continue
        # Only one of the two may carry the measured distance.
        shown, other = known[twin], place
        if shown.measure is None:
            shown, other = other, shown
        known[twin] = shown._replace(items=shown.items | other.items,
                                     also=(*shown.also, other._replace(also=()), *other.also))
        if shown is place and shown.box != other.box:
            index(changed, twin)


def _same_place(a, b):
    """Two markers of one gap can differ in length. Neighbors that only touch are two places."""
    return a.inside(b.enlarged(1)) or b.inside(a.enlarged(1))


def actual(problem, spot):
    """The measured size in µm as text, or None where the report does not tell it."""
    if not problem.limit or getattr(spot, "measure", None) is None:
        return None
    _, value, _, wrong = problem.limit
    now = f"{spot.measure:.3f}".rstrip("0").rstrip(".")
    # A distance that contradicts the violation measures something else.
    broken = {"<": float(now) < value, "<=": float(now) <= value, ">": float(now) > value,
              ">=": float(now) >= value, "!=": float(now) != value}
    return now if broken.get(wrong) else None


def row(problem):
    """One line of the list, as KiCad words it: the kind, then what is required and what is there."""
    text = problem.brief or problem.title
    if not problem.limit:
        return text
    sign, value, *_ = problem.limit
    now = actual(problem, problem.places[0] if problem.places else None)
    word = say(*{"≥": ("最小", "min"), "≤": ("最大", "max"), "=": ("指定", "required")}[sign])
    return f"{text} ({word} {value:g}" + (say(f"、実際 {now}", f"; actual {now}") if now else "") + ")"


def group(problem):
    """Rows of one kind stand together and fold together."""
    return row(problem).partition(" (")[0]


def target(problem):
    """The devices, terminals and pins that a difference from the schematic is about."""
    return (problem.target or problem.terminal and target_name(problem.terminal) or problem.instance
            or problem.net and say(f"ネット {problem.net}", f"net {problem.net}"))


def split(problem):
    """One row for each place. Nothing is summed up behind a count."""
    if problem.kind == "rule" and problem.places:
        return [problem._replace(places=(p,), box=p.box, net=p.net) for p in problem.places]
    if problem.links:
        return [problem._replace(links=((edge, i, j),), box=edge.bbox(),
                                 target=" / ".join(problem.pieces[k][2] for k in (i, j)))
                for edge, i, j in problem.links]
    return [problem]


def linked(problem):
    """The marks of one missing connection. The rest of the net stays bright without a frame.

    Only the selected row needs them. A net of many pieces has as many rows.
    """
    edge, first, second = problem.links[0]
    marks, names = [], []
    for i, (name, shapes, _) in enumerate(problem.pieces):
        color = {first: SIDES[0], second: SIDES[1]}.get(i, 0)
        marks.extend(Mark(color, shape) for shape in shapes)
        if color:
            names.append((color, name))
    return problem._replace(marks=(*marks, Mark(RED, edge)), names=tuple(names))


def _by_net(places):
    """A rule about a whole net marks each of its shapes. Keep one place per net."""
    found = {}
    for place in places:
        key = place.net or len(found)
        if key in found:
            first = found[key]
            place = first._replace(box=first.box + place.box, markers=(*first.markers, *place.markers),
                                   items=first.items | place.items)
        found[key] = place
    return list(found.values())
