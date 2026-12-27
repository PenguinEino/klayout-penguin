<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# 別の PDK に移植するときの確認事項

[移植の準備](https://github.com/PenguinEino/klayout-penguin/issues/9)で扱うのは、接続をたどって選択する処理と、描画・移動時の局所検査、アンテナ検査の接続、ビアの表示。**対応しているのは TR-1um だけ**。以下は公開資料とコードを読んだ結果で、ほかの PDK での動作や製造可否は未確認。

## 配布物から分かる違い

2026-12-28 調査。リンク先の版を比較した。各 PDK の全配布物に共通するとは限らない。層の表記は GDS の層番号とデータ型（文字ならテキスト型）。

- **TR-1um** — [技術定義](../python/penguin/tr1um.py)では製造グリッドは 0.05 µm。M1（13/0）から V1（19/0）で M2（20/0）へ上がる。M1 のラベルは 48/0。GC や CO が拡散と重なると、手描きの素子の一部になり得る。
- **IHP SG13G2** — [技術定義][ihp-lyt]の Via1 も 19/0。層番号だけで PDK は決まらない。[Metal1][ihp-lyp] は描画 8/0、ラベル 8/1、端子 8/2。Metal5 の上に TopMetal1 と TopMetal2 があり、[ビアの生成処理][ihp-via]はカットの行列と上下別・方向別の包囲を扱う。[素子ライブラリ][ihp-cell]には高耐圧 MOS や NPN もある。[DRC][ihp-drc] は設定 JSON を受け取り、[LVS][ihp-lvs] は既定で回路を簡約する。
- **SKY130** — [層一覧][sky-layers]の met1 は描画 68/20、端子 68/16（文字のみの 68/0 もある）、ラベル 68/5。[efabless 版][sky-lyt]の poly から met1 へは licon → li → mcon と局所配線を経由する。[NMOS の PCell][sky-cell]は標準と低しきい値などを区別する。[open_pdks][sky-opts] の A と B は ReRAM の有無が違う。採用する配布物の [DRC][sky-drc] と [LVS][sky-lvs] が検査する範囲をそれぞれ確認する。
- **GF180MCU** — [Metal1][gf-lyp] は描画 34/0、ラベル 34/10。[MOS の PCell][gf-cell] は 3.3 V、5 V、6 V を選べる。[open_pdks][gf-opts] の C と D はどちらも金属 5 層だが、最上層厚は順に 0.9 µm、1.1 µm。参照した Google 版の [DRC][gf-drc]・[LVS][gf-lvs] 起動スクリプトは A〜C のみを受け付ける。D 用の検証環境は未確定。C の結果を流用しない。

上記の [IHP][ihp-lyt]・[SKY130][sky-lyt]・[GF180MCU][gf-lyt] の KLayout 技術ファイルでは 1 DBU はいずれも 0.001 µm。一方、IHP と SKY130 の既定の編集グリッド、[GF180MCU のグリッド検査][gf-grid]の基準は 0.005 µm。ファイルの座標単位、編集の刻み、製造規則を別々に確かめる。

## 共通にする処理と PDK ごとに決めること

| 共通の処理 | プロセス側の判断と未解決点 |
|---|---|
| [接続選択](../python/penguin/connected.py)で候補をたどり、選択を広げる | どの配線をどのカットで結ぶか。素子として除く領域は `wire_exclusions` で返す。層名に TR-1um の意味を仮定しない。 |
| [局所検査](../python/penguin/click_window.py)で候補を再現し、確実な違反を確認する | `click_context` で必要な図形を集める。遠くのゲートや抵抗で判定が変わり得る。条件が未定義、または違反を確定できなければ全体を検査する。 |
| [Move・Partial](../python/penguin/move_window.py)や[ネットの変更](../python/penguin/net_window.py)を限られた範囲で試す | 単層だけで判定できる条件は `isolated_metal` で明示する。アンテナ検査だけで導通とみなす層とコンタクトの組を、通常の接続から分ける。 |
| [技術定義](../python/penguin/tech.py)でグリッドを整数 DBU に変換し、配線層の遷移を検査する | 現状の遷移は隣り合う配線 2 層とカット 1 層。端子図形と文字の扱い、ビア配列、方向ごとの包囲、素子コンタクトの扱いは実際の抽出と突き合わせる。 |
| [ビアの表示](../python/penguin/native_via.py)と配置に同じ層定義を使う | 中間の配線層は上下のビアで共有する。カット層を複数の接続で共用する場合は、接続先を一意に決められるか確認する。表示名だけで決めない。 |
| 回路図と配置の対応を保つ | [TR-1um の変換](../python/penguin/schematic_tr1um.py)では総幅をフィンガー数で割って PCell に渡す。Xschem の記号、SPICE のモデル・単位・端子順、幅の定義、D/S の交換可否を素子ごとに確認する。 |
| [検証](../python/penguin/verify.py)の入力を固定し、結果と照合する | [起動](../run)は TR-1um 限定。配布元、版、工程オプション、起動引数、結果の読み方、提出先の条件を確定する。デッキの `%include` 以外に読む設定やスクリプトも記録する。 |

## 移植の順序と合格条件（案）

最初は配布元・版・構成を明示して選び、配線だけを有効にする。未対応の操作は理由を示して無効にし、TR-1um の規則で代用しない。抽出を確かめた素子から回路図と連携し、最後に回路全体の検証と配布を確認する。

1. **編集** — [合成 3 層](../tests/test_design_technology.py)と TR-1um でタブ切替、再読込、Undo/Redo 後も層・グリッド・ネットが混ざらないこと。[接続選択](../tests/test_connected.py)は配線とビアをたどり、素子を巻き込まないこと。中間層から上下にビアを置き、表示された層・カット数と保存した図形が一致すること。[局所検査](../tests/test_click_window.py)だけで合法な編集を断らないこと。[移動](../tests/test_move_window.py)と[ネット変更](../tests/test_net_window.py)では、遠いパッドや抵抗があっても全体検査と判定が一致すること。
2. **対象 PDK の抽出** — 各ビアの単体と配列、端子と文字、鏡像・複数フィンガーの MOS を保存し直し、接続と寸法をデッキの抽出結果と照合する。カット欠落、別ネットとの短絡、グリッドを 1 DBU 外した点も用意し、該当する検査が検出すること。
3. **回路全体** — インバーターと階層回路で、指定の未改変デッキによる DRC 0 件と外部端子を含む厳密な LVS 一致を確認する。ゲートやバルクの誤接続、端子名の入れ替えは不一致になること。版や設定が異なる保存結果は再利用しない。
4. **配布** — PDK、デッキ、PCell、モデルごとにライセンスと再配布条件、必要な表示を確認する。対象版の KLayout・Python と外部依存（[efabless 版 PCell][sky-pkg] の gdsfactory など）を固定し、初期状態から手順どおりに同じ結果が得られること。

PDK・配布方法・検査条件の変更時には、該当する行の出典を新しいコミットに差し替え、違いと未確認点を更新する。試験記録には Penguin と PDK のコミット、配布元・構成、ツールの版、入力例、デッキと設定、実行手順、結果を残す。資料調査、合成入力、対象 PDK での試験を区別する。

[ihp-lyt]: https://github.com/IHP-GmbH/IHP-Open-PDK/blob/e73adb4045731ddec21634146d536380057f6a26/ihp-sg13g2/libs.tech/klayout/tech/sg13g2.lyt
[ihp-lyp]: https://github.com/IHP-GmbH/IHP-Open-PDK/blob/e73adb4045731ddec21634146d536380057f6a26/ihp-sg13g2/libs.tech/klayout/tech/sg13g2.lyp#L847-L880
[ihp-via]: https://github.com/IHP-GmbH/IHP-Open-PDK/blob/e73adb4045731ddec21634146d536380057f6a26/ihp-sg13g2/libs.tech/klayout/python/sg13g2_pycell_lib/native_pcells/via_pcell.py#L99-L124
[ihp-cell]: https://github.com/IHP-GmbH/IHP-Open-PDK/blob/e73adb4045731ddec21634146d536380057f6a26/ihp-sg13g2/libs.tech/klayout/python/sg13g2_pycell_lib/__init__.py#L44-L72
[ihp-drc]: https://github.com/IHP-GmbH/IHP-Open-PDK/blob/e73adb4045731ddec21634146d536380057f6a26/ihp-sg13g2/libs.tech/klayout/tech/drc/README.md
[ihp-lvs]: https://github.com/IHP-GmbH/IHP-Open-PDK/blob/e73adb4045731ddec21634146d536380057f6a26/ihp-sg13g2/libs.tech/klayout/tech/lvs/README.md
[sky-pkg]: https://github.com/efabless/sky130_klayout_pdk/blob/dace518392e9f0e98422359cc7063cd4e281b564/README.md#L43-L53
[sky-layers]: https://github.com/google/skywater-pdk/blob/7198cf647113f56041e02abf3eb623692820c5e1/docs/rules/gds_layers.csv
[sky-lyt]: https://github.com/efabless/sky130_klayout_pdk/blob/dace518392e9f0e98422359cc7063cd4e281b564/tech/sky130/sky130.lyt
[sky-cell]: https://github.com/efabless/sky130_klayout_pdk/blob/dace518392e9f0e98422359cc7063cd4e281b564/tech/sky130/python/cells/fet.py#L167-L189
[sky-opts]: https://github.com/fossi-foundation/open-pdks/blob/196b1cb35212a08ab2c52bf293dd96154a9e8b7d/sky130/Makefile.in#L3-L4
[sky-drc]: https://github.com/efabless/sky130_klayout_pdk/blob/dace518392e9f0e98422359cc7063cd4e281b564/tech/sky130/drc/README.md
[sky-lvs]: https://github.com/efabless/sky130_klayout_pdk/blob/dace518392e9f0e98422359cc7063cd4e281b564/tech/sky130/lvs/README.md
[gf-lyp]: https://github.com/google/globalfoundries-pdk-libs-gf180mcu_fd_pr/blob/9f992d5a9186d1f7820c58f039c484ad35b2edea/tech/klayout/gf180mcu.lyp
[gf-lyt]: https://github.com/google/globalfoundries-pdk-libs-gf180mcu_fd_pr/blob/9f992d5a9186d1f7820c58f039c484ad35b2edea/tech/klayout/gf180mcu.lyt
[gf-cell]: https://github.com/google/globalfoundries-pdk-libs-gf180mcu_fd_pr/blob/9f992d5a9186d1f7820c58f039c484ad35b2edea/cells/klayout/pymacros/cells/mos.py#L54-L65
[gf-opts]: https://github.com/fossi-foundation/open-pdks/blob/196b1cb35212a08ab2c52bf293dd96154a9e8b7d/gf180mcu/Makefile.in#L219-L222
[gf-drc]: https://github.com/google/globalfoundries-pdk-libs-gf180mcu_fd_pr/blob/9f992d5a9186d1f7820c58f039c484ad35b2edea/rules/klayout/drc/run_drc.py#L141-L145
[gf-lvs]: https://github.com/google/globalfoundries-pdk-libs-gf180mcu_fd_pr/blob/9f992d5a9186d1f7820c58f039c484ad35b2edea/rules/klayout/lvs/run_lvs.py#L59-L66
[gf-grid]: https://github.com/google/globalfoundries-pdk-libs-gf180mcu_fd_pr/blob/9f992d5a9186d1f7820c58f039c484ad35b2edea/rules/klayout/drc/README.md
