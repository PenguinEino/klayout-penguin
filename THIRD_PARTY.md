# 他人の物の一覧

KLayout Penguin は [KLayout](https://www.klayout.de/) の改変版です。このリポジトリに入っている、ほかの人が作った物と、それを元に書いた物をここに並べます。2026-12-25 に、ファイルの中身と元のソースを見比べて確かめました。

KLayout 本体の著作権者は Matthias Köfferlein で、表示は [COPYRIGHT](COPYRIGHT) と各ファイルの先頭、ライセンスの全文は [LICENSE](LICENSE)（GPL の 3 版）にあります。

## Penguin で足した物

### KiCad 10.0.8

- 出どころ: <https://gitlab.com/kicad/code/kicad>、コミット `e432beac2668303194ba2040274f9e5efe773fc0`
- 著作権者: CERN、Torsten Hueter、The KiCad Developers。ファイルごとの年と作者は、下の各ファイルの先頭
- ライセンスの全文: [LICENSE](LICENSE)（2 版以降の物も、3 版を選んで配れる）

| ファイル | 元のファイル | ライセンス | 使い方 |
| --- | --- | --- | --- |
| [layKiCadViewControls.h](src/laybasic/laybasic/layKiCadViewControls.h) | `common/view/wx_view_controls.cpp`、`common/view/zoom_controller.cpp`、`include/view/zoom_controller.h` | GPL-2.0-or-later | Qt に移植 |
| [click_choice.py](penguin/python/penguin/click_choice.py) | `pcbnew/tools/pcb_selection_tool.cpp` | GPL-2.0-or-later | Python に移植 |
| [ratsnest.py](penguin/python/penguin/ratsnest.py) | `pcbnew/ratsnest/ratsnest_view_item.cpp`、`common/gal/shaders/kicad_vert.glsl`（2 版以降）、`pcbnew/router/pns_kicad_iface.cpp`（3 版以降） | GPL-3.0-or-later | 色、濃さ、線の幅の決め方を Python で書き直し |

[snap_marks.py](penguin/python/penguin/snap_marks.py) の丸印と相手への線は、`common/preview_items/snap_indicator.cpp` と `construction_geom.cpp` の考え方だけに従い、コードは入っていません。[kicad_compare.sh](penguin/nav/kicad_compare.sh) は、試験の時に KiCad のソースを取ってきます。写しは入っていません。

### OpenSUSI TR-1um の PDK

- 出どころ: <https://github.com/OpenSUSI/TR-1um>、コミット `2872e411554dd9bb9f9026a57c76228ce8782b0b`
- 著作権者: Copyright 2025 OpenSUSI、Copyright 2025 ISHI-KAI、Copyright 2025 TOKAI RIKA CO., LTD。デッキの元の版の作者は jun1okamura
- ライセンス: Apache-2.0。全文は [LICENSES/Apache-2.0.txt](LICENSES/Apache-2.0.txt)。PDK に `NOTICE` はない

DRC/LVS デッキ、PCell、技術ファイルの写しは入っていません。入っているのは次の物です。

| 場所 | 中身 |
| --- | --- |
| [tr1um.py](penguin/python/penguin/tr1um.py) | `libs.tech/klayout/tech/drc` のデッキの規則の番号、数値、層、条件を Python で書き直した物。LVS の結果の文言 |
| [signoff.py](penguin/python/penguin/signoff.py)、[schematic_tr1um.py](penguin/python/penguin/schematic_tr1um.py)、[explain_tr1um.py](penguin/python/penguin/explain_tr1um.py)、[explain_submission.py](penguin/python/penguin/explain_submission.py) | デッキの動きに合わせて書いたコード。層、素子、規則の名前 |
| [drawing-layers.md](penguin/docs/drawing-layers.md) | 規則の番号の一覧 |
| [inverter.gds](penguin/tests/inverter.gds) | 試験に使うインバーター。PCell が作った図形 |


### OpenSUSI TR-1um MPW template 2027

- 出どころ: <https://github.com/OpenSUSI/TR-1um_MPW_template_2027>、コミット `b5a006b1b3d7cb0165630a634f01ae3deabd270f`
- 著作権者とライセンス: 上の PDK と同じ（Apache-2.0）
- `tr1um.py` のチップの大きさ、枠のセルの名前、名前の付け方の条件は、`scripts/pre_check.py` と `pdk/profiles/tr1um.yaml` から来ています。

## KLayout 本家に元から入っている物

Penguin では変えていません。

| 場所 | 出どころ | 著作権者 | ライセンス |
| --- | --- | --- | --- |
| [src/plugins/streamers/lstream/runtime](src/plugins/streamers/lstream/runtime) | Cap'n Proto と KJ 1.0.1 | Sandstorm Development Group, Inc.、Cloudflare, Inc. とほかの貢献者 | MIT（[capnp](src/plugins/streamers/lstream/runtime/capnp/LICENSE)、[kj](src/plugins/streamers/lstream/runtime/kj/LICENSE)） |
| [ruby.xml](src/lay/lay/syntax/ruby.xml) | Kate の構文定義 | Sebastian Vuorinen、Stefan Lang、Robin Pedersen、Miquel Sabaté | LGPL-2.0-or-later（表示はファイルの先頭） |
| [makeDMG4mac.py](macbuild/makeDMG4mac.py)、[template-KLayoutDMG.applescript](macbuild/Resources/template-KLayoutDMG.applescript) | [create-dmg](https://github.com/andreyvit/create-dmg) | Andrey Tarantsov | MIT（[macbuild/LICENSE](macbuild/LICENSE)） |

## 確かめられていないこと

- `testdata/` の図形、`src/icons/` などのアイコンは本家のままです。1 個ずつの作者とライセンスは、本家にも書かれていません。
- `macbuild/Resources/script-bundle*.zip` も本家のままです。中の `.app` は macOS の Automator で作られていて、Apple の部品のライセンスは調べていません。
- 表示のない写しがほかにないかを、KiCad やほかのソフトの全体とは比べていません。
