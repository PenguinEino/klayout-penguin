# SPDX-License-Identifier: GPL-3.0-or-later
"""Compare what the metal connects with what the schematic connects."""
from collections import defaultdict

from . import air_lines, schematic, trace
from .explain_layout import (GOLD, RED, SIDES, Mark, Problem, enclosing, layer_name, listing, scope_of,
                             short_terminal, target_name, terminal_name, undo, words)
from .tech import pya
from .wording import say


def _polygons(state, cluster):
    """All routing metal of one extracted piece."""
    found = state._circuit.net_by_cluster_id(cluster)
    return {layer: state._ext.shapes_of_net(found, state._conductors[layer], True).merged()
            for layer in state.tech.routing}


def _area_marks(color, regions, limit=2000):
    shapes = [p for region in regions for p in region.each()]
    if len(shapes) > limit:
        shapes = [region.bbox() for region in regions if not region.is_empty()]
    return tuple(Mark(color, s, 2, True) for s in shapes)


def _bounds(marks):
    box = pya.Box()
    for mark in marks:
        box += mark.shape if isinstance(mark.shape, pya.Box) else mark.shape.bbox()
    return box


def _party(label):
    return terminal_name(label) if label.rpartition("/")[2].startswith("port.") else label


class Nets:
    def __init__(self, check, damaged=()):
        self.check, self.top, self.terminals = check, check.top, check.terminals
        self.state, self.damaged = check.state, damaged
        self._shapes = None

    def problems(self):
        state = self.state
        home = {}
        for net, groups in state._groups.items():
            def weight(cluster):
                pins = groups[cluster]
                return (any(a.label.startswith("port.") for a in pins), len(pins),
                        state._owners[cluster] == {net})
            home[net] = max(groups, key=weight)
        wrong = defaultdict(list)  # net -> clusters it should not touch
        for cluster, owners in state._owners.items():
            if len(owners) < 2:
                continue
            residents = sorted(n for n in owners if home[n] == cluster)
            guests = sorted(owners - set(residents))
            if not residents:
                residents, guests = sorted(owners), []
            for net in guests:
                wrong[net].append(cluster)
                yield self._miswired(net, residents, cluster)
            if len(residents) > 1 and (problem := self._short(residents, cluster)):
                yield problem
        for net, groups in state._groups.items():
            islands = [c for c in groups if c not in wrong[net]]
            if len(islands) > 1:
                yield self._open(net, sorted(islands, key=lambda c: c != home[net]))
        for a in state._missing:
            yield self._missing(a)
        yield from self._labels()

    def _missing(self, a):
        name = terminal_name(a.label)
        box = pya.Box(a.point, a.point).enlarged(20 * self.state.grid)
        scope, use = scope_of([a.label]), {}
        if scope:
            block = self.check.block(scope)
            rest = a.label[len(scope) + 1:]
            if any(m.label == rest for m in block.state._missing):
                use = dict(key=("terminal", block.top.name, rest), scopes=(scope,))
        return Problem("terminal", say(f"{name} の金属が消えている", f"The metal of {name} is missing"),
                       (say(f"ここには {a.net} につながる金属があるはずですが、何もありません。",
                            f"Metal of net {a.net} should be here, but there is none."),),
                       undo(), box, (Mark(RED, box, 3),), net=a.net, terminal=a.label,
                       brief=say("金属のないピン" if "port." in a.label else "金属のない端子", "terminal without metal")
                       + f" ({short_terminal(a.label)})", **use)

    def _labels(self):
        """A second name on a wire changes what the verifier calls it."""
        layout, state = self.top.layout(), self.state
        known = {n.casefold(): n for n in schematic.nets(self.terminals.project)}  # The deck ignores the case.
        texts = []
        for layer, spec in state.tech.labels.items():
            number = layout.find_layer(*spec)
            if number is None:
                continue
            for shape in self.top.shapes(number).each():
                if shape.is_text():
                    point = shape.text.trans.disp.to_p()
                    texts.append((bool(schematic.instance_name(shape)), shape.text_string, point,
                                  state._cluster(layer, point)))
        spelled = {}  # (cluster, net) -> its name as written on the wire. The label of a port comes first.
        for port, name, _, cluster in sorted(texts, key=lambda t: not t[0]):
            spelled.setdefault((cluster, known.get(name.casefold())), name)
        for port, name, point, cluster in texts:
            net = known.get(name.casefold())
            owners = state._owners.get(cluster, set())
            own = spelled[cluster, net]
            if port or cluster is None or (name == own if net in owners else not (owners or net)):
                continue
            box = pya.Box(point, point).enlarged(10 * state.grid)
            if net in owners:
                title = say(f"{net} の配線に、「{own}」と「{name}」の 2 つの書き方がある",
                            f"The {net} wire carries both “{own}” and “{name}”")
                body = say(f"大文字と小文字だけが違う名前でも、1 本の配線に両方が載っていると、"
                           f"検証ツールは {net} を見つけられません。",
                           f"The names differ only in case, but with both on one wire "
                           f"the verifier cannot find {net}.")
                repair = say(f"「{name}」の文字を消すか、「{own}」に書き換えてください。",
                             f"Delete the text “{name}”, or change it to “{own}”.")
            elif owners:
                mine = listing(sorted(owners))
                title = say(f"{mine} の配線に「{name}」という別の名前が付いている",
                            f"The {mine} wire also carries the name “{name}”")
                body = say(f"この金属は、回路図では {mine} です。別の名前の文字が載っていると、"
                           f"検証ツールは {mine} を見つけられません。",
                           f"This metal is {mine} in the schematic. With a second name on it, "
                           f"the verifier cannot find {mine}.")
                repair = say(f"「{name}」の文字を消してください。", f"Delete the text “{name}”.")
                if net:
                    repair = say(f"「{name}」の文字を消すか、{net} の配線の上へ動かしてください。",
                                 f"Delete the text “{name}”, or move it onto the {net} wire.")
            else:
                title = say(f"「{name}」の文字が、{name} とつながっていない金属に載っている",
                            f"The name “{name}” is on metal that is not connected to {name}")
                body = say(f"{name} という名前の配線が 2 つあることになります。",
                           f"The verifier sees two separate wires named {name}.")
                repair = say(f"この金属を {name} につなぐか、文字を消してください。",
                             f"Connect this metal to {name}, or delete the text.")
            area = _polygons(state, cluster)
            yield Problem("label", title, (body,), repair, box,
                          (*_area_marks(GOLD, area.values()), Mark(RED, box, 3)),
                          ((GOLD, say("この文字が載っている金属", "metal under the text")),
                           (RED, say("余分な文字", "extra text"))),
                          brief=say(f"余分な名前 ({name})", f"extra name ({name})"),
                          target=listing(say(f"ネット {n}", f"net {n}") for n in sorted(owners)))

    # Where different nets meet

    def _cause(self, nets, cluster):
        if self._shapes is None:
            self._shapes = trace.Shapes(self.top, self.state, self.terminals)
        try:
            return self._shapes.cause({n: [(a.layer, a.point) for a in self.state._groups[n][cluster]]
                                       for n in nets})
        except ValueError:
            return None  # Too large. The nets are still shown.

    def _contact(self, nets, cluster):
        """Marks, view, explanation, repair and use of a block for the places where nets meet."""
        cause = self._cause(nets, cluster)
        if cause is None:
            marks = _area_marks(RED, _polygons(self.state, cluster).values())
            return dict(box=_bounds(marks), marks=marks, names=((RED, " × ".join(nets)),),
                        legend=((RED, say("つながっている金属", "joined metal")),)), \
                [say("つながっている場所を 1 つに絞れませんでした。赤い金属をたどって確かめてください。",
                     "The exact contact could not be isolated. Follow the metal marked in red.")], \
                say("赤い金属をたどり、別の配線どうしが触れている場所を離してください。",
                    "Follow the red metal and separate the wires where they touch."), None
        marks, legend, box, sides = [], [], pya.Box(), {}
        for color, net in zip(SIDES, nets):
            regions = defaultdict(pya.Region)
            for node in cause.sides[net]:
                if node.layer in self.state.tech.routing:
                    regions[node.layer].insert(node.polygon)
            sides[net] = {layer: region.merged() for layer, region in regions.items()}
            marks.extend(_area_marks(color, sides[net].values()))
            legend.append((color, say(f"{net} の配線", f"{net} wiring")))
        places = defaultdict(list)
        for contact in cause.contacts:
            for node in contact.nodes:
                marks.append(Mark(RED, node.polygon, 4))
                box += node.polygon.bbox()
            # Two devices often touch on several layers. Moving one repairs all of them.
            places[tuple(sorted(contact.parties)) or contact].append(contact)
        texts, repairs = zip(*map(self._describe, places.values()))
        legend.append((RED, say("触れている場所", "where they touch")))
        return dict(box=box, marks=tuple(marks), legend=tuple(legend), names=tuple(zip(SIDES, nets))), list(texts), \
            " ".join(dict.fromkeys(repairs)), cause

    @staticmethod
    def _describe(contacts):
        contact, nodes = contacts[0], [n for c in contacts for n in c.nodes]
        joined = say(" と ", " and ").join(contact.nets)
        layers = listing(layer_name(n.layer) for n in nodes)
        if contact.substrate and words():
            return words().substrate(listing(_party(n.owner) for n in nodes if n.owner))
        if len(contact.parties) == 2:
            a, b = map(_party, sorted(contact.parties))
            return (say(f"{a} と {b} が触れています。触れている層は、{layers} です。",
                        f"{a} and {b} touch on these layers: {layers}."),
                    say(f"{a} か {b} を動かして、離してください。", f"Move {a} or {b} away from the other."))
        if contact.parties:
            device = _party(contact.parties[0])
            return (say(f"{device} の中の {layers} を通してつながっています。",
                        f"They are joined through the {layers} inside {device}."),
                    say(f"{device} の形が崩れています。", f"The shape of {device} is damaged. ") + undo())
        count = len(nodes)
        text = say(f"赤い枠の {layers} の図形{'' if count == 1 else f' {count} 個'}が、{joined} に触れています。",
                   f"The {layers} {'shape' if count == 1 else f'shapes ({count})'} outlined in red "
                   f"{'touches' if count == 1 else 'touch'} {joined}.")
        if contact.needed:
            own = listing(contact.needed)
            other = listing(n for n in contact.nets if n not in contact.needed)
            return text, say(
                f"赤い図形は {own} の配線にも使われているので、消さないでください。"
                + (f"{other} から離れるように、動かすか形を変えてください。" if other else "触れている部分だけを離してください。"),
                f"The red shape also belongs to the wiring of {own}, so do not delete it. "
                + (f"Move or reshape it away from {other}." if other else "Separate only the part that touches."))
        if contact.unsure:
            own = listing(contact.unsure)
            return text, say(f"赤い図形が {own} に必要な配線なら、消さずに、動かすか形を変えて離してください。"
                             "必要でなければ消してください。",
                             f"If {own} needs the red shape, keep it and move or reshape it away. "
                             "Otherwise delete it.")
        return text, say("赤い図形を消すか、短くして、どちらか一方から離してください。",
                         "Delete the red shape, or shorten it so that it touches only one of them.")

    def _use(self, cause, nets, labels=()):
        """Which uses of one block contain this short, and its identity there."""
        if cause is None:
            return {}
        found = defaultdict(set)
        for contact in cause.contacts:
            drawn = [n for n in contact.nodes if not n.derived]
            scope = scope_of([f"{n.scope}/x" if n.scope else "x" for n in drawn])
            if not drawn or not scope:
                return {}
            prefix = scope + "/"
            found[scope].add(tuple(sorted((n.owner.removeprefix(prefix), n.scope[len(prefix):], n.source)
                                          for n in drawn)))
        cells = {self.terminals.scopes[scope].cell.name for scope in found}
        if len(cells) > 1 or len(set(map(frozenset, found.values()))) > 1:
            return {}
        for scope in found:
            names = self.terminals.scopes[scope].names
            alone = self.check.block(scope).state._owners.values()
            joined = [{names[n] for n in owners} & set(nets) for owners in alone]
            if not any(len(own) > 1 for own in joined):
                return {}
        rest = ()
        if labels:
            scope, = found if len(found) == 1 else ("",)
            if not scope or any(not label.startswith(scope + "/") for label in labels):
                return {}
            rest = tuple(sorted(label[len(scope) + 1:] for label in labels))
        return dict(key=("short", cells.pop(), rest, frozenset(next(iter(found.values())))), scopes=tuple(found))

    def _short(self, nets, cluster):
        shown, texts, repair, cause = self._contact(nets, cluster)
        if cause and all(len(c.parties) == 1 and c.parties[0] in self.damaged for c in cause.contacts):
            return None  # The broken device is a problem of its own, and it causes this one.
        joined = say(" と ", " and ").join(nets) if len(nets) < 4 else listing(nets)
        pins = [f"{n}: " + listing(terminal_name(a.label) for a in self.state._groups[n][cluster]) for n in nets]
        texts[0] = say("回路図では別々の配線ですが、レイアウトでは 1 つになっています。",
                       "The schematic keeps these nets apart, but the layout joins them. ") + texts[0]
        target = " / ".join(listing((target_name(a.label) for a in self.state._groups[n][cluster]), 3) for n in nets)
        return Problem("short", target=target, title=say(f"{joined} がつながってしまっている(短絡)", f"{joined} are shorted together"),
                       body=(*texts, *pins), repair=repair, brief=say("短絡", "short") + f" ({', '.join(nets)})",
                       **shown, **self._use(cause, nets))

    def _miswired(self, net, residents, cluster):
        """Terminals of one net that landed on the wiring of another."""
        pins = self.state._groups[net][cluster]
        shown, texts, _, cause = self._contact([net, *residents], cluster)
        names = listing(terminal_name(a.label) for a in pins)
        other = listing(residents)
        for a in pins:
            shown["box"] += a.point
        texts[0] = say(f"回路図では {net} につなぐ場所です。", f"The schematic connects it to {net}. ") + texts[0]
        return Problem("miswired", say(f"{names} が、{net} ではなく {other} につながっている",
                                       f"{names} is wired to {other} instead of {net}"), tuple(texts),
                       say(f"{other} の配線をここから離して、{net} につなぎ直してください。",
                           f"Take the {other} wire away from here and connect it to {net}."),
                       target=listing((target_name(a.label) for a in pins), 3),
                       net=net, terminal=pins[0].label if len(pins) == 1 else "",
                       brief=say(f"{listing((target_name(a.label) for a in pins), 2)} の接続先 (回路図 {net}、実際 {other})",
                                 f"net of {listing((target_name(a.label) for a in pins), 2)} "
                                 f"(schematic {net}; actual {other})"),
                       **shown, **self._use(cause, [net, *residents], [a.label for a in pins]))

    # Missing connections

    def _open(self, net, islands):
        state = self.state
        groups = [state._groups[net][c] for c in islands]
        areas = [_polygons(state, c) for c in islands]
        marks, legend, body = [], [], []
        loose = [len(g) == 1 for g in groups]
        few = len(groups) <= len(SIDES)
        for i, (group, area) in enumerate(zip(groups, areas)):
            marks.extend(_area_marks(SIDES[i % len(SIDES)], area.values()))
            names = listing(terminal_name(a.label) for a in group)
            if few:
                legend.append((SIDES[i], names))
            if i < 8:
                body.append(say(f"かたまり {i + 1}: {names}", f"Piece {i + 1}: {names}"))
        if len(groups) > 8:
            body.append(say(f"ほか {len(groups) - 8} 個", f"and {len(groups) - 8} more"))
        # The flight lines choose which pieces to join. Draw the real gap.
        order = {cluster: i for i, cluster in enumerate(islands)}
        links = [(pya.Edge(p, q), order[a.key], order[b.key]) for _, p, q, a, b in air_lines.lines(state, islands)]
        marks.extend(Mark(RED, edge, 4) for edge, _, _ in links)
        pieces = tuple((listing((short_terminal(a.label) for a in g), 3), tuple(p for r in area.values() for p in r.each()),
                         listing((target_name(a.label) for a in g), 3))
                       for g, area in zip(groups, areas))
        box = _bounds(m for m in marks if m.color == RED)
        legend.append((RED, say("つなぐ必要がある場所", "missing connection")))
        count = len(groups)
        if all(loose):
            title = say(f"{net} がまだ配線されていない", f"{net} is not wired yet")
        elif count == 2 and any(loose):
            lone = terminal_name(groups[loose.index(True)][0].label)
            title = say(f"{lone} が {net} につながっていない", f"{lone} is not connected to {net}")
        else:
            title = say(f"{net} の配線が {count} つに切れている", f"{net} is broken into {count} pieces")
        lone = next((g[0].label for g, only in zip(groups, loose) if only and count == 2), "")
        layers = {self._layer(areas[i], areas[j], edge) for edge, i, j in links}
        on = layer_name(layers.pop()) if len(layers) == 1 and None not in layers else ""
        if count == 2 and lone and "port." not in lone and not all(loose):
            brief = say("浮遊", "floating") + f" ({short_terminal(lone)})"
        else:
            brief = say("分離", "split net") + f" ({net})"
        return Problem("open", title,
                       (say(f"回路図では 1 本の配線ですが、レイアウトでは {count} つに分かれています。",
                            f"This is one net in the schematic, but {count} separate pieces in the layout."), *body),
                       say(f"赤い線の両端を{on + ' で' if on else ''}つないでください。"
                           "間に別の配線があるときは、よけて引くか、別の層を使ってください。",
                           f"Draw a wire{' on ' + on if on else ''} between the ends of the red line. "
                           "Go around other wires, or change the layer."),
                       box, tuple(marks), tuple(legend), net=net, terminal=lone, brief=brief,
                       pieces=pieces, links=tuple(links),
                       **self._open_use(net, groups))

    def _open_use(self, net, groups):
        """The block that lacks this connection, if its own terminals fall apart the same way."""
        for scope in enclosing(scope_of([a.label for g in groups[1:] for a in g])):
            prefix, names = scope + "/", self.terminals.scopes[scope].names
            pieces = sorted(sorted(a.label[len(prefix):] for a in g if a.label.startswith(prefix)) for g in groups)
            block = self.check.block(scope)
            for local, parts in block.state._groups.items():
                if names[local] == net and pieces == sorted(sorted(a.label for a in g) for g in parts.values()):
                    return dict(key=("open", block.top.name, tuple(map(tuple, pieces))), scopes=(scope,))
        return {}

    def _layer(self, first, second, edge):
        """The metal that both ends are on, or None where the layer has to change."""
        def at(area, point):
            box = pya.Region(pya.Box(point, point).enlarged(1))
            return {layer for layer in self.state.tech.labels if not area[layer].interacting(box).is_empty()}
        return min(at(first, edge.p1) & at(second, edge.p2), default=None) or \
            min(at(first, edge.p2) & at(second, edge.p1), default=None)
