# KLayout Penguin

English | [日本語](README.ja.md)

> [!NOTE]
> OpenSUSI TR-1um is the only supported PDK for now.
>
> いま対応している PDK は OpenSUSI の TR-1um だけです。

An unofficial fork of KLayout 0.30.13 for IC layout; not an official KLayout release. It supports rule-checked drawing, device placement from Xschem schematics, and official PDK DRC / LVS runs.

![Device placement from a schematic, DRC while drawing, snapping and vias, and DRC / LVS results](penguin/docs/images/readme/hero.gif)

Article (in Japanese): [KLayoutの不満点を全部なくしてみた](https://qiita.com/Penguin-Buritin/items/6cd4a4203050ac6507d6)

## Features

### Stop at minimum spacing
Drawing is blocked where it would violate a rule.

![A path stopping at minimum spacing before another wire](penguin/docs/images/readme/stop.gif)

### Snap to minimum spacing and alignment
![Shapes moved roughly snapping to minimum spacing or aligning with nearby shapes](penguin/docs/images/readme/snap.gif)

### Bend at 45° along design rules
![A path bending at 45° along the rule-defined corner](penguin/docs/images/readme/corner.gif)

### Place a via with V and move up a layer
![Pressing V while drawing to place a via and move up to the upper layer](penguin/docs/images/readme/via.gif)

### Mark violations with a red box
Edits like moving and deleting are not blocked; click "…" to see the violation.

![A red box appearing after moving too close, and clicking "…" to view the violation](penguin/docs/images/readme/mark.gif)

### Place devices from a schematic
![Opening a schematic and placing devices in order with flight lines to their targets](penguin/docs/images/readme/place.gif)

### Share diffusion between adjacent MOS devices
![Overlapping adjacent MOS devices to share diffusion](penguin/docs/images/readme/share.gif)

### Apply schematic changes with Update
![Changing the schematic, clicking Update, and picking differences from the list to apply](penguin/docs/images/readme/update.gif)

### Run official DRC / LVS
![Clicking DRC and LVS on the toolbar and jumping to a violation from the results list](penguin/docs/images/readme/check.gif)

## Install

### Windows 10 / 11 x64 (experimental)

1. [Build the ZIP](penguin/package/windows/README.md) and extract the entire archive. This build is unsigned.
2. Double-click **KLayout Penguin.exe** in the extracted folder. Python, Ruby and the TR-1um PDK are included.
3. Choose **File → New Layout**. Snapping and DRC work before you save the layout. Reading `.sch` schematics requires a separate Xschem installation.

### macOS and Linux

1. First time only: install Nix following the install section of [PenguinEino/eda](https://github.com/PenguinEino/eda). Skipping the cache settings starts a KLayout build, which takes a long time.
2. Run:

```sh
nix run github:PenguinEino/eda#klayout-penguin
```

- To also use Xschem and other tools, enter `nix develop github:PenguinEino/eda` and run `klayout-penguin`.
- For example schematics, run `klayout-penguin-examples <new-dir>` inside that shell.
- On first launch, a guided tour lets you try the added features. Reopen it later from Assist ▾ → Open feature tour.

## Support

- PDK: OpenSUSI TR-1um only for now.
- OS: macOS 14 or later (Apple Silicon), Linux (x86_64). Windows 10 / 11 x64 builds are experimental. Intel Macs and ARM Linux are not supported.

## Status

In development; most tests use synthetic mouse input. Report bugs in this repository's Issues, not to the KLayout authors.

## Build

See [CONTRIBUTING.md](CONTRIBUTING.md).

## Authors

- [PenguinEino](https://github.com/PenguinEino)
- [teacat1005](https://github.com/teacat1005)

## License and upstream

Licensed under GPL-3.0-or-later ([LICENSE](LICENSE)), with no warranty. The PDK is Apache-2.0. See also [THIRD_PARTY.md](THIRD_PARTY.md).

This is an unofficial fork of KLayout 0.30.13 and is not an official [KLayout](https://www.klayout.org) release.
