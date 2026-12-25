# SPDX-License-Identifier: GPL-3.0-or-later
"""Offscreen binding, wiring and restart of hand-built TR-1um MOS and M2 ports."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import pya
from penguin import device_guard, editor, schematic as sch, schematic_spice as spice, signoff, static_ports, streams, ui, verify

package = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(package / "tests"), str(package), str(package / "xschem")]
import channels
import audit
import draw
import examples
import shards
import static_link
from static_mos_fixture import hand_mos, shapes
import together
from xschem_live import live_session, settle as settle_bridge, wait_for

dock = ui.panel
window = dock.window
app, qt = pya.QApplication, pya.Qt
P, B, R = pya.Point, pya.Box, pya.Region


def _inv_sheet(path, nf, swap_ds):
    w = f"{3.4 * nf:g}u"
    sheet = examples._Sheet(dict(A="iopin", Y="iopin", VDD="iopin", GND="iopin"))
    sheet.nmos(0, 0, "M2", "GND" if swap_ds else "Y", "A", "Y" if swap_ds else "GND", width=w, fingers=nf)
    sheet.lines.append(f"C {{MP.sym}} 260 0 0 0 {{name=M7 model=PMOS w={w} l=1u nf={nf} m=1 spiceprefix=X}}\n")
    sheet._terminal(260, 0, "A")
    sheet._terminal(300, -30, "VDD" if swap_ds else "Y")
    sheet._terminal(300, 30, "Y" if swap_ds else "VDD")
    sheet._terminal(300, 0, "VDD")
    return Path(sheet.write(path))


def fixture(source, net, nf, reverse=False):
    if reverse:
        # Keep un-swapped reference in root and route a D/S-swapped copy so
        # left diffusion islands are physically wired to D (reverse=True).
        route_dir = root / "route"
        route_dir.mkdir()
        route_source = _inv_sheet(route_dir / "INV_X1.sch", nf, swap_ds=True)
        source = _inv_sheet(root / "INV_X1.sch", nf, swap_ds=False)
        ed = dock.generate(route_source)
    else:
        source = Path(source)
        template = source.read_text().replace("nf=2", "nf=1").replace("6.8u", "3.4u").replace("10.2u", "3.4u")
        if nf > 1:
            # Keep each Xschem revision in its own folder across restarts.
            source = root / source.name
            template = template.replace("w=3.4u", f"w={3.4 * nf:g}u nf={nf}")
        source.write_text(template)
        ed = dock.generate(source)
    channels.place_and_route(dock)
    ly = pya.Layout()
    ly.assign(ed.top.layout())
    top = ly.cell(ed.top.name)
    models = {uid: d["model"] for uid, d, _ in sch._devices(ed.project)}
    leaves = {model: hand_mos(ly, model, nf) for model in sorted(set(models.values()))}
    poses = {}
    for uid, inst in sch._instances(top, ed.project).items():
        leaf = leaves[models[uid]]
        poses[uid] = (leaf.name, str(inst.cplx_trans))
        inst.cell_index = leaf.cell_index()
        inst.clear_properties()
    top.clear_properties()
    for li in ly.layer_indices():
        for shape in list(top.shapes(li).each()):
            shape.clear_properties()
    label = next(s for s in top.shapes(ly.layer(*sch._PIN)).each() if s.text_string == net)
    assert label.text.trans.disp.x == 0
    label.delete()
    rail = next(s.bbox() for s in shapes(top, "M2").each() if s.bbox().left < 0)
    y = rail.center().y
    top.shapes(ly.layer(*editor.LABELS["M2"])).insert(pya.Text(net, pya.Trans(10000, y)))
    metal = shapes(top, "M2")
    split = R(metal) - R(B(16000, rail.bottom, 24000, rail.top))
    metal.clear()
    metal.insert(split)
    for ext in ("gds", "oas"):
        top.write(str(root / ("raw." + ext)))
    return source, poses, y, net


def attach(name):
    cv = window.load_layout(str(root / name), 1)
    settle()
    dock.buttons["Attach"].click()
    settle()
    ed = dock.require()
    assert ed.top == cv.cell, dock.status.text
    return ed


def geometry(top):
    return {str(top.layout().get_info(i)): R(top.begin_shapes_rec(i)).merged()
            for i in top.layout().layer_indices()}


def unchanged(top, before):
    after = geometry(top)
    assert before.keys() == after.keys()
    assert all((before[k] ^ after[k]).is_empty() for k in before)


def settle():
    for _ in range(4):
        app.processEvents()


def broken_chains(source, nf):
    """Each negative starts with the same accepted, physically connected row."""
    project = sch.read(source)
    uid, device, label = next(row for row in sch._devices(project) if row[1]["model"] == "NMOS")
    assert device["nf"] == nf
    x = -nf * 2000 + 2200  # first gate center
    cases = [
        ("separate gates", "GC", B(x + 900, 5100, x + 1200, 6300), "ambiguous gate"),
        ("separate active", "AN", B(x + 900, -1800, x + 1200, 1800), "diffusion"),
        ("wrong W", "AN", B(x - 600, 1600, x + 600, 1800), "wrong W/L"),
        ("wrong L", "GC", B(x + 400, -3200, x + 600, 5100), "wrong W/L"),
        ("missing gate", "GC", B(x - 600, -3200, x + 600, 5100), "channels"),
        ("ambiguous channel contact", "CO", B(x - 7800, 5000, x - 6600, 6400), "gate contact"),
        ("missing shared cut", "CO", B(x + 1400, -600, x + 2600, 600), "isolated contact"),
        ("notched neighbor", "AN", B(x + 500, 1300, x + 900, 1800), "shared diffusion"),
    ]
    for case, layer, missing, reason in cases:
        ly = pya.Layout()
        ly.read(str(root / "raw.gds"))
        cell = ly.cell("HandNMOS")

        def extract(reverse=False):
            return sch.process.extract_static(device, device_guard.Geometry(cell, label), reverse)

        for reverse in (False, True):
            mapping = sch.terminal_map(dict(project, fixed_terminals={uid: reverse}))
            for pin in extract(reverse):
                assert mapping[label + "." + pin] == device["name"] + "." + pin.split("[")[0]
        mask = shapes(cell, layer)
        changed = R(mask) - R(missing)
        mask.clear()
        mask.insert(changed)
        if case == "ambiguous channel contact":
            mask.insert(B(x - 500, -500, x + 500, 500))
        try:
            extract()
        except ValueError as exc:
            assert reason in str(exc), (case, exc)
        else:
            raise AssertionError(f"Accepted {case}")
        print("Rejected", nf, case, flush=True)


def ambiguous(source, poses):
    layout = pya.Layout()
    layout.read(str(root / "raw.gds"))
    shapes(layout.cell("HandNMOS"), "M1").insert(B(5000, 0, 7000, 2000))
    layout.top_cell().write(str(root / "extra.gds"))
    ed = attach("extra.gds")
    before = verify.revision(ed.top)
    d = static_link.Review(ed, source)
    d.pair({uid: pose for uid, (_, pose) in poses.items()})
    reason = d.bind()
    assert "isolated contact" in reason and not ed.project, reason
    assert verify.revision(ed.top) == before and not d.candidates


def probe_m2(ed, net, *, copied=False):
    dock.tick()
    bridge = ed.bridge = sch.Bridge(ed.project)
    try:
        port = next(p for p in ed.project["ports"] if p["net"] == net)
        uid = sch._uid(port["name"], "port")
        label = sch._ports(ed.top, ed.project)[uid]
        assert label.layer == ed.top.layout().find_layer(*editor.LABELS["M2"])
        path = pya.ObjectInstPath()
        path.cv_index, path.top = ed.view.active_cellview_index, ed.top.cell_index()
        path.layer, path.shape = label.layer, label
        ed.view.object_selection = [path]
        dock.selection_changed()
        message = bridge._dir / "to-xschem"
        expected = "T" + port["name"] + ".p"
        assert message.read_text() == expected, dock.status.text
        ed.view.clear_object_selection()
        dock.selection_changed()
        assert not message.exists()
        (bridge._dir / "to-klayout").write_text(expected)
        dock.tick()
        assert dock.net.currentText == net and len(dock.focus) == 1
        assert ed.view.box().center().distance(label.text.trans.disp.to_p().to_dtype(ed.dbu)) < .2
        assert not message.exists()
        if copied:
            # A second M2 label carrying even the reviewed landing stamp
            # cannot redirect the approved terminal to another location.
            before = verify.revision(ed.top)
            ed.view.transaction("Duplicate approved M2 label")
            duplicate = ed.top.shapes(label.layer).insert(label)
            duplicate.transform(pya.Trans(5000, 0))
            assert duplicate.property(sch._ID) == uid
            ed.view.commit()
            assert ed.guard.vetoed and "duplicate port binding" in ed.rejected, ed.rejected
            assert verify.revision(ed.top) == before and not message.exists()
        print("M2 probe", net, expected, "copy veto" if copied else "restart", "PASS", flush=True)
    finally:
        ed.bridge = None
        bridge.close()


def live_m2(ed, net, nf):
    """Check actual Tk selection and bidirectional probes after stream restart."""
    with tempfile.TemporaryDirectory(prefix="penguin-static-") as home, live_session(Path(home), lambda: ed) as pair:
        current, tk = pair
        assert current is dock.require() is ed
        port = next(p for p in ed.project["ports"] if p["net"] == net)
        uid = sch._uid(port["name"], "port")
        label = sch._ports(ed.top, ed.project)[uid]
        assert label.layer == ed.top.layout().find_layer(*editor.LABELS["M2"])
        point = label.text.trans.disp.to_p().to_dtype(ed.dbu)
        path = pya.ObjectInstPath()
        path.cv_index, path.top = ed.view.active_cellview_index, ed.top.cell_index()
        path.layer, path.shape = label.layer, label
        ed.view.object_selection = [path]
        dock.selection_changed()
        selected = "lindex [xschem selected_set] 0"
        highlighted = "lindex [xschem list_hilights all_nets] 1"
        wait_for(lambda: tk(selected) == port["name"] and tk(highlighted) == net, "reviewed M2 port")
        ed.view.clear_object_selection()
        settle_bridge()
        ed.view.zoom_box(pya.DBox(900, 900, 901, 901))
        tk(f"::penguin::probe_pin {port['name']} p")
        wait_for(lambda: dock.net.currentText == net and len(dock.focus) == 1
                 and ed.view.box().center().distance(point) < .2, "M2 return probe")

        # A logical source pin must locate both alternate diffusion landings.
        device = ed.project["devices"][0]
        name = device["name"]
        tk(f"::penguin::probe_pin {name} S")
        wait_for(lambda: dock.status.text == "Probe · " + name + ".S" and len(dock.focus) == 2,
                 "both shared-row source terminals")
        assert tk(highlighted) == dock.net.currentText == device["pins"]["S"]
        other = next(p for p in ed.project["ports"] if p["net"] == device["pins"]["D"])
        assert other["net"] not in (net, device["pins"]["S"])
        before = verify.revision(ed.top)
        ed.view.transaction("Copy M2 label with a different port ID")
        duplicate = ed.top.shapes(label.layer).insert(label)
        duplicate.transform(pya.Trans(5000, 0))
        duplicate.set_property(sch._ID, sch._uid(other["name"], "port"))
        ed.view.commit()
        assert ed.guard.vetoed and "duplicate port binding" in ed.rejected, ed.rejected
        settle_bridge()
        assert verify.revision(ed.top) == before
        assert tk(selected) == name and tk(highlighted) == device["pins"]["S"]
        assert not (ed.bridge._dir / "to-xschem").exists()
        print("Live Xschem M2 round trip, repeated S and wrong ID veto PASS", nf, net, flush=True)


def exercise(ext, source, poses, y, net, wanted_reverse=False):
    ed = attach("raw." + ext)
    before = geometry(ed.top)
    d = static_link.Review(ed, source)
    assert any(label.text_string == net and static_ports.label_layer(ed.top, label) == "M2"
               for label, _ in d.ports.values())
    where = {uid: pose for uid, (_, pose) in poses.items()}
    if len({name for name, _ in poses.values()}) == 2:
        # Both transistors have identical W/L. Swapping polarity must fail
        # at extraction, before a reviewable terminal assignment exists.
        revision = verify.revision(ed.top)
        d.pair(where, swap=True)
        reason = d.bind()
        assert not ed.project and "Static extraction failed" in reason, reason
        assert not d.candidates and verify.revision(ed.top) == revision
        unchanged(ed.top, before)
    for reverse in (not wanted_reverse, wanted_reverse):
        d = static_link.Review(ed, source)
        d.pair(where, reverse=reverse)
        reason = d.bind()
        assert not ed.project and len(d.candidates) == 2, reason
        for candidate, (uid, device, _) in zip(d.candidates, d.rows):
            nf = device.get("nf", 1)
            assert f"nf={nf} W/finger=3.4 L=1" in candidate, candidate
            for j in range(nf + 1):
                terminal = ("DS" if reverse else "SD")[j % 2]
                suffix = f"[{j // 2}]" if j > 1 else ""
                assert f"{terminal}{suffix}={device['pins'][terminal]} @" in candidate, candidate
            print(candidate, flush=True)
            assert "/" + poses[uid][0] in candidate and "BG=" + device["pins"]["BG"] in candidate
        reason = d.bind(metal=True)
        assert not ed.project and "nonstandard port" in reason, reason
        reason = d.bind(metal=True, ports=True)
        if reverse != wanted_reverse:
            assert not ed.project and "Short" in reason, reason
            unchanged(ed.top, before)
    assert ed.project, reason
    sch.check_probe_ports(ed.top, ed.project)
    assert set(sch.terminal_map(ed.project)) == {label for _, _, _, label, _ in sch.anchors(ed.top, ed.project)}
    for action, linked in ((window.cm_undo, False), (window.cm_redo, True)):
        action()
        dock.tick()
        assert bool(ed.project) == linked
        unchanged(ed.top, before)
    probe_m2(ed, net, copied=True)
    unchanged(ed.top, before)
    static_link.release(ed, verify.revision(ed.top))
    dock.bind(ed)
    assert not ed.project
    unchanged(ed.top, before)
    for action, linked in [(window.cm_undo, True), (window.cm_redo, False), (window.cm_undo, True)]:
        action()
        dock.tick()
        assert bool(ed.project) == linked
        unchanged(ed.top, before)
    ed.view.transaction("Modify extracted active")
    leaf = ed.top.layout().cell("HandPMOS")
    if leaf:
        shapes(leaf, "WN").clear()
    else:
        shapes(ed.top.layout().cell("HandNMOS"), "AN").insert(B(-3600, -1700, -3400, 1700))
    ed.view.commit()
    assert ed.rejected, dock.status.text
    unchanged(ed.top, before)
    dock.call(dock.refresh)
    assert [i.rule for i in ed.issues] == ["OPEN"], ed.issues
    draw.wire(ed, net, "M2", [P(10000, y), P(28000, y)], 3000)
    dock.call(dock.refresh)
    assert not ed.issues, (ed.issues, dock.status.text)
    dock.save(root / ("linked." + ext))
    print(ext, "release, undo/redo, stale edit veto, M2 route PASS", flush=True)


# case: net of the M2 port, nf, reversed. Each case has its own sources, windows and restart.
CASES = dict(inv2=("A", 2, False), inv1_rev=("A", 1, True), inv3=("A", 3, False), mirror=("REF", 1, False),
             inv=("A", 1, False), inv2_rev=("A", 2, True), inv3_rev=("A", 3, True))
PAIRS = ("inv2", "inv1_rev"), ("inv3", "mirror"), ("inv", "inv2_rev"), ("inv3_rev",)  # These run side by side.
assert sorted(sum(PAIRS, ())) == sorted(CASES)
stage = os.environ.get("PENGUIN_STATIC_STAGE")
if stage:
    root = Path(os.environ["PENGUIN_STATIC_ROOT"])
    window.resize(1500, 1000)
    window.show()
    settle()
    directory = root
    if stage == "write":
        sources = examples.make(directory)
    for case in (os.environ["PENGUIN_STATIC_CASE"],):
        net, nf, wanted_reverse = CASES[case]
        root = directory / case
        if stage == "write":
            root.mkdir()
            params = fixture(sources["inv" if nf > 1 else case] if not wanted_reverse else sources["inv"],
                             net, nf, reverse=wanted_reverse)
            if nf > 1 and not wanted_reverse:
                broken_chains(params[0], nf)
            if case == "mirror":
                ambiguous(*params[:2])
            for ext in ("gds", "oas"):
                exercise(ext, *params, wanted_reverse=wanted_reverse)
            continue
        for ext in ("gds", "oas"):
            ed = attach("linked." + ext)
            assert ed.project and not ed.issues
            probe_m2(ed, net)
            raw = pya.Layout()
            raw.read(str(root / ("raw." + ext)))
            for name in set(ed.project["fixed_masters"].values()):
                unchanged(ed.top.layout().cell(name), geometry(raw.cell(name)))
            revision = verify.revision(ed.top)
            result = verify.run(ed.top, ed.project, root / ext)
            audit.check(root, case + "." + ext, Path(result["directory"]), revision,
                        sidecar=streams.sidecar(root / ("linked." + ext)))
            print(ext, result["directory"], result["drc_count"], result["deck_lvs_match"], result["lvs_match"], result["port_error"], flush=True)
            assert not result["drc_count"] and result["deck_lvs_match"] and result["lvs_match"] and not result["port_error"]
            if wanted_reverse:
                extracted = (Path(result["directory"]) / "layout.extracted").read_text()
                actual_rows = sorted(tuple(spice.split(row)[0][1:])
                                     for row in spice._circuits(extracted)[ed.project["cell"]][2])
                assert actual_rows == [("GND", "A", "Y", "GND", "NMOS"),
                                       ("Y", "A", "VDD", "VDD", "PMOS")], actual_rows
                # Negative swap checks against the real extracted SPICE and GDS.
                for bad_terms in (
                    dict.fromkeys(ed.project["fixed_terminals"], False),
                    *({**ed.project["fixed_terminals"], uid: False} for uid in ed.project["fixed_terminals"]),
                ):
                    try:
                        signoff.compare(dict(ed.project, fixed_terminals=bad_terms),
                                        sch.process.SPICE_TERMINALS, ed.project["spice"], extracted)
                    except ValueError as exc:
                        assert "external pin" in str(exc), exc
                    else:
                        raise AssertionError(f"Accepted unapproved reverse {case}.{ext}")
                for wrong in ("Y A GND GND", "A GND Y GND", "GND A Y VDD"):
                    try:
                        signoff.compare(ed.project, sch.process.SPICE_TERMINALS,
                                        ed.project["spice"], extracted.replace("GND A Y GND", wrong))
                    except ValueError as exc:
                        assert "external pin" in str(exc), exc
                    else:
                        raise AssertionError(f"Accepted corrupted row {wrong} in {case}.{ext}")
                gds = Path(result["directory"]) / "layout.gds"
                try:
                    verify._check_terminals(
                        gds, dict(ed.project, fixed_terminals=dict.fromkeys(ed.project["fixed_terminals"], False)), [])
                except ValueError as exc:
                    assert "Fixed terminal metal changed" in str(exc), exc
                else:
                    raise AssertionError(f"Accepted stale fixed_terminals on {case}.{ext}")
            before = geometry(ed.top)
            static_link.release(ed, verify.revision(ed.top))
            dock.bind(ed)
            assert not ed.project
            released = ed.top.property(editor.REVISION)
            window.cm_undo()
            dock.tick()
            assert ed.project and not ed.issues
            unchanged(ed.top, before)

            # A history step may also detach the project while changing
            # geometry. Re-enabling protection must still reject that Redo.
            prior = ed.top.property(editor.REVISION)
            dock.protected.checked = False
            # Loose poly alone may wait for its contact. A thin one may not.
            ed.view.transaction("Detach and add thin gate")
            if released is None:
                ed.top.delete_property(editor.REVISION)
            else:
                ed.top.set_property(editor.REVISION, released)
            shapes(ed.top, "GC").insert(B(300000, 300000, 300500, 305000))
            ed.view.commit()
            window.cm_undo()
            dock.tick()
            dock.protected.checked = True
            window.cm_redo()
            assert ed.rejected and ed.last_fault.rule == "GC.W1", ed.rejected
            assert window.manager().has_redo() and ed.top.property(editor.REVISION) == prior
            unchanged(ed.top, before)
            print(ext, "changed geometry on release rejected PASS", flush=True)
            if nf > 1 and not wanted_reverse:
                dock.tick()
                live_m2(ed, net, nf)  # Closes the view.
else:
    root = Path(tempfile.mkdtemp(prefix="static-mos-", dir=os.environ.get("PENGUIN_RESULTS"))).resolve()
    print(root, flush=True)

    def restart(case):
        """The log of both stages. The second one starts only after the first one has passed."""
        folder = root / f"restart-{case}"
        folder.mkdir()
        with (folder / "log").open("w+") as log:
            code = 0
            for stage in ("write", "verify"):
                home = folder / stage
                home.mkdir()
                env = dict(os.environ, PENGUIN_STATIC_STAGE=stage, PENGUIN_STATIC_ROOT=str(folder),
                           PENGUIN_STATIC_CASE=case, KLAYOUT_HOME=str(home), PENGUIN_HOME=str(home),
                           QT_QPA_PLATFORM="offscreen")
                try:
                    code = subprocess.run(["klayout", "-e", "-nc", "-z", "-rm", str(package / "start.py"),
                                           "-r", str(Path(__file__).resolve())], env=env, timeout=420,
                                          stdout=log, stderr=subprocess.STDOUT).returncode
                except subprocess.TimeoutExpired:
                    code = f"{stage} timed out"
                if code:
                    break
            log.seek(0)
            return code, log.read()

    for pair in shards.part(PAIRS):
        results = []
        together.in_order(restart, [(case,) for case in pair], lambda result, case: results.append(result))
        for _, log in results:
            print(log, flush=True)
        assert [code for code, _ in results] == [0] * len(pair), (pair, [code for code, _ in results])
    print("Static MOS restart PASS")
