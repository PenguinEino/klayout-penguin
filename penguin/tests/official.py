# SPDX-License-Identifier: GPL-3.0-or-later
"""The official decks as a user starts them: the buttons DRC and LVS, then Verify again in Findings."""


def press(panel, ask, wait):
    """Return the record of one full run. ``ask`` presses a button and answers its folder dialog.

    What the two single runs say together must be what one run of both decks says.
    """
    ask("DRC")
    drc = wait()
    assert drc and drc["drc_count"] is not None and drc["lvs_match"] is None, panel.status.text
    assert panel.bottom.verdict.text == f"DRC {drc['drc_count']} · LVS —", panel.bottom.verdict.text
    panel.buttons["LVS"].click()  # The folder is known by now.
    joined = wait()
    assert joined and joined["lvs_match"] is not None, panel.status.text
    assert joined["drc_count"] == drc["drc_count"] and joined["layout_sha256"] == drc["layout_sha256"]
    verdict = panel.bottom.verdict.text
    panel.show_findings()
    panel.findings.again.click()
    full = wait()
    panel.findings.dialog.hide()
    assert full, panel.status.text
    for key in ("tool", "cell", "drc_count", "deck_lvs_match", "port_error", "omitted_ports", "lvs_match",
                "layout_sha256", "source_sha256"):
        assert joined[key] == full[key], (key, joined[key], full[key])
    decks = [{path: digest for path, digest in report["input_sha256"].items()
              if not path.startswith((joined["directory"], full["directory"], drc["directory"]))}
             for report in (joined, full)]
    assert decks[0] == decks[1] and decks[0] and panel.bottom.verdict.text == verdict
    return full
