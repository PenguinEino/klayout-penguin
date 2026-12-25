# TR-1um の作図層と検査の範囲（#66）

[測定値と限界](drd-measurements.md) · [前の版のファイル](older-files.md)

操作の基準は `af595ecf6f41b8e9d5a54e42d794bfcedb2bc685`、TR-1um `2872e411554dd9bb9f9026a57c76228ce8782b0b` の `libs.tech/klayout/tech`。標準の `drc/run.drc` とそこから読み込む `00_Layers.drc` ～ `04_TapeOut.drc` を照合した。カット検査は `7cc57bdb4`、既存パッド周辺の検査はそれに続く本変更を含む。別デッキの IP62・MDP・tile は含めない。

## どこまで描けるか

公式の入力は **18 組**。表の数字は GDS 層番号 / データ型、寸法は µm。適用条件は接続済みの編集セルで Protect edits と Enforce が有効な場合。Smart snap が補正する範囲は検査範囲より狭い。Notify と Post Edit では寸法違反の確定を許すが、短絡、回路図の素子を変える編集、検査範囲を変える SCRB の編集は拒否する。ただし、回路図の素子を変える編集は 1 回目だけ警告して止め、次は通して「回路図と違う可能性」の印を付ける。以下の表で「回路図の素子」への変更を拒否とある所も同じ。

素子の層も配線と同じように検査する（#184）。規則に合う手描きは通し、回路図とつながっているときは「回路図にない素子」を一覧に出す。必要な層がまだない違反は警告にとどめる。回路図の素子に触れる変更は、その素子の名前を出して 1 回止める。

| 入力と主な派生領域 | 操作・判定 | 注意点 |
|---|---|---|
| M1 `13/0`、M2 `20/0` → M1W、M1S/M2S、M1C、M1P/M2P | 配線、図形、移動・伸縮。幅・間隔、包囲、接続先を検査 | 導体を横切る補正や分割後の所属は確定時も検査。パッド周辺は Cat-8、ガードリングは一部公式専用 |
| GC `8/1`、GR `8/2` → GA＝両者の和、RS | GC は配線対象。回路図の MOS を変える活性上の GC 追加を拒否。GR も描け、検査する | 既存抵抗端子を GC と同じ導体として配線しない。手描きのトランジスタは「回路図にない素子」と示す |
| CO `11/0` → CL、COM、COE、CS、CRS。V1 `19/0` → V1P | 標準図形のカット検査。Path の V は M1–V1–M2 のビアを置く | 回路図の AR・AC・GR への CO の追加は拒否。前の版で置いたタップは専用の検査。任意の下地への自動着地はしない |
| WN `140/0` → WR、WC、WM、WB。BULK から WN を除いた WP | 図形の追加・変更と Partial。回路図の素子の活性にかかる変更は拒否 | 間隔規則の通常ウェルは `WN − WC − WR`。PMOS を含む WM だけに限定しない |
| AP `3/1`、AN `3/2` → MP/MN、DP/DN、GP/GN、BG、S/D | MOS、ダイオード、タップの配置・移動等で専用検査。生成 MOS の端子は接触と活性領域の役割を確認。手描きの拡散も検査し、拡散を通した短絡を止める | 回路図の素子の拡散に触れる追加・削除は拒否。GN は PTAP、GP は NTAP に対応 |
| AR `3/3`、AC `3/4` → RR、容量領域、端子、ANC。AA は活性4種の和 | 素子の生成・端子照合と、手描きの規則検査 | 抵抗・容量の内部形状から素子値や全端子を再抽出する処理は公式側 |
| PO `14/0` → PP、V1P、M1P/M2P | 寸法、離隔、上下の金属を検査。PO は通常金属幅の除外域、ビアの分類、ゲート放電先、金属の包囲・離隔・引出しの判定に使用 | 既存パッド周辺の金属補正は下記。PO・PP 自体の寸法は全体検査 |
| PTECT `63/1`、ESD `63/2` → MPE/MNE、AME、SPE/SNE、DPE/DNE | 禁止領域との重なり、通常 MOS と ESD の分類、ESD 面取りを検査 | ESD 用端子列・保護構造の認定はしない |
| SCRB `80/0` → TEMP の穴からチップ内外を導出 | 閉じたリングで内外の同層金属間隔とゲートの放電条件が変わる。実効範囲が変わる編集は拒否 | 塗り潰した矩形だけではリングにならない。局所規則すべてをチップ内に切り抜く処理ではない |
| MASK `63/0` | 公式は多くの入力からこの領域を除外。局所検査では免除しない。管理タップとの重なりは拒否 | 一般のマスク変更保護の登録外。公式 `04_TapeOut.drc` も金属とビアを直接読み直すため、全項目の免除にはならない |
| TXM1 `48/0`、TXM2 `49/0` → M1/M2 ラベル | 文字位置から導体を照合。階層名を区別し、非チップ時の GC 放電判定にはトップの文字を使用 | 文字の移動・名前変更は電気的変更になり得る。配線のネット属性だけでは放電と認めない |

`TR-1um.lyp` に表示設定があっても、次の層にはこの入力表の役割がない。標準ツールで編集可能な場合も、Penguin が電気的な意味や合法性を保証しない。

| 表示設定上の層 | 区別するもの |
|---|---|
| M1PIN `48/1`、M2PIN `49/1`、prBoundary `235/0`、RS `63/61` | 端子文字の `48/0`・`49/0` や GR から導出した抵抗 RS と別 |
| NW `36/0`、HVNW `141/0`、NF `25/0`、PF `26/0`、L `3/0`、HPBE/HNBE/PBE/NBE `144～147/0` | WN や AP・AN の代用にできない |
| SG `8/0`、PM `35/0`、NM `7/0`、NSD `28/0`、PSD `9/0`、CL `143/0`、HPM `33/0` | TapeOut 内で計算する implant や大面積 CO の CL と別 |
| TC23 `121/0`、M3 `122/0`、RHP `148/0`、COVER `199/0`、名前指定の `ERR02@1`、その他未登録層 | 第3配線層・ビアの導通や独自層の規則は未定義。`ERR02@1` は規則の実装を示さない |

## 操作ごとの検査時点

| 操作 | 決定前 | 確定時と未判定の範囲 |
|---|---|---|
| 標準 Path・Box・Polygon の追加 | M1・M2・GC の面と所属が決まってから幅、間隔、ノッチ、隣接層を検査。どのネットにも届かない図形は UNCONNECTED として確定でき、回路図の素子の未割当端子に触れると UNKNOWN。CO・V1 も同じ。形状の規則は変わらない | 最終形状で再検査。未完成の線や空白始点は未判定 |
| Move・Partial・置換 | 仮置換で検査。軸方向の間隔・広幅、単一 WN 辺などに補正を限定 | 変更前と全体報告を比較。共有セル・穴・複数選択で同じ補正は保証しない |
| 削除・切取・論理演算 | 標準の入力輪郭から結果は未判定 | 保護されたトランザクションでは残った接続とマスクを検査。配線途中の開放は許容。放電先喪失は別判定 |
| 階層・配置 | Edit cell の親検査と、Place の Pick up で動かす素子の検査。標準 Descend・新規 Instance・Text は同等の案内なし | 配置の変更は素子定義と端子を確認。子セルとその親で素子の層を検査。素子は回路図から生成・配置する。前の版で置いたタップと、対応づけた既存素子は、読んで検査する（[前の版のファイル](older-files.md)） |
| 公式専用条件 | 下表右列は局所で無印でも未確認 | 保存版の公式 DRC・strict LVS を別に実行。マスク変更の拒否は公式合格の根拠にならない |

## 公式のどの判定に対応するか

件数はコメント行を除いた `.output(` の**宣言数**。同一 ID で複数条件を出す場合や警告を含む。計 302 件を分母にした合格率は求められない。以下は実装の照合であり、全形状・全階層で公式と一致したという試験結果ではない。

| デッキ区分・宣言数 | Penguin の対応 | 公式で別途確認する主な条件 |
|---|---|---|
| 01 基本 48 | 12 層の ERR00 禁止域、ERR01 格子 0.05、ERR03 辺の方向。素子層は全体検査 | ERR02 の生ポリゴンのねじれは、合成前の図形をドックが別に調べる（`twisted.py`） |
| 02 抽出 9、03 電気 2 | 生成端子と接続を照合。ゲート放電用に独立した導通グラフ。抵抗の `[EXT]` 6 条件を `EXT.*` で報告 | 未判定: 容量・ガードリングの CO 不足警告 3 条件、ESD ソースとタップの接続警告 2 条件 |
| Cat-1 禁止 10 | CO.Z1/Z3、V1.Z1/Z2 の上下のはみ出し、PO.Z1/Z2 の金属不足と PO.Z3 のカット欠落、WN.Z1～Z3 | MASK・SCRB による切り抜きの差 |
| Cat-2 ウェル・容量 29 | WN.W1/N1/S1～S7、WN.AP/AN、AR.S1/WR、AN.WR/WC、AR.AN、AC.S1/WC と AC.W1 の幅 28.5～120・矩形、GA.CX（AC を覆わない GA と WC の重なり・間隔 1.5）、AC.AN/GC/R1 | 不完全な素子の全端子抽出 |
| Cat-3 活性・ダイオード 28 | AP・AN の W1/S1 とウェル包囲、両者の間隔・重なりを AP.AN で報告、DP/DN の幅と間隔・重なり、AP・AN の WM/LM | 公式は AN.AP も出す |
| Cat-4 ポリ・接触 35 | GC.W1/S1、GC.GR、GA.AP/AN/CO、CO.W1/S1/CL/GC/AP/AN、CL.GC、通常 MOS の CO.WM/SM/GG、GC.EP/EN、GA.BG、CO.WB、CO.WD/SD/AD、GC.E2 | 複合形状の全配置は未比較 |
| Cat-5 抵抗・容量 44 | AR.XY の八角形と角の面積、AR.PW、GR.AP/AN、CR.W1/AR、CC.W1/AC/AN、CO.SC/GR、AR.W1/L1/GC、RR.SZ、RS.SZ、GC.R1～R3、GR.W1/L1/S1、CR.W2/W3/AT/ASN/ASW、CO.GS/RT | RR.RT・RS.RT は、デッキが先に矩形以外を除くので出ない。同じ形は `[EXT]` で出る |
| Cat-6 配線 26 | M1・M2 の W1/W3/S1/SCR、M1.SW/CO/CC/CL、V1.W1/WP/S1/M1/GA/CO/CL、M2.V1、M1.SC の容量ガードリング | パッド用金属包囲は Cat-8 |
| Cat-7 ESD 34 | APE.XY と ANE.XY の面取り、APE.AN、ANE.AP、APE.CO、ANE.CO、COE.W1/S1/SE/AP/AN/APT/ANT、CDE.GC、CSE.GC、APE・ANE の WM/LM | ESD 保護素子としての認定 |
| Cat-8 パッド 21 | M1・M2 の PO/V1P 包囲、M1P・M2P の AA/GA・同層金属との離隔、引出し PE、PO.W1/S1（矩形条件を含む）、PP.W1/S1 | 複雑な引出し形状の一致は未検証 |
| Cat-9 電気 1 | GC.ANT。根拠のある未完成端子は保留、既存の放電先の喪失を区別 | 公式の最終抽出では保留なし。端子ごとの一致は strict LVS で確認 |
| 04 TapeOut 15 | ER0045/0047 は M1.S1/M2.S1 として報告。ER1402、ER1811/1812、ER1903/1904、ERMP08/11、ERMN09/12、ERCSIO06/13/16 は同じ ID で報告 | ERCSIO16 は、ウェルが格子上の直交形状のとき公式と同じ式になる |

規則ごとの対応は [アダプタ](../python/penguin/tr1um.py) の `JUDGED_AS` に置く。局所で判定しない規則は理由を書く。ERR02（合成前の図形が要るので、ドックが別に調べる）と警告 5 件だけが当たる。[素子の規則の試験](../tests/test_device_rules.py)は、デッキの規則がこの表にないと失敗する。

同じ試験が、2026-12-23 に加えた規則を公式デッキと比べる。各境界の −50、0、+50 nm で、対象の規則だけでなく、その場所に出た全部の規則を突き合わせる。見逃しと誤拒否は別々に数え、どちらも 0。素子は合成の図形で、階層と実機の入力は含まない。

### 乱数の作図と編集の比較（#299）

[試験](../tests/test_live_official.py)は、素の MOS の INV、NAND2、INV 2 段の階層のある回路で、種を固定した作図と編集を行い、1 回ごとの結果を公式デッキと比べる。描く時は標準ツールがクリックごとに呼ぶ判定と確定の検査を、編集は標準の編集と同じ確定を通す。層は M1、M2、V1、CO、GC、拡散、ウェル。位置は、今ある縁から規則の値の前後に多く取る。次を数え、理由のある違い（試験の `MAY`、`MAY_RULE`）以外が 1 つでもあれば落ちる。

- 描く時: 止めなかったが公式では違反、止めたが公式では違反なし（短絡でもない）
- 編集の後: 新しくできた違反に枠が出ない、公式では違反でないのに枠が出る

`PENGUIN_LIVE=500 PENGUIN_LIVE_SEED=7` のように回数と種を変えられる。種 299、回数 500（4,491 件）の結果。

| 違い | 直す前 | 直した後 |
|---|---|---|
| 止めずに何も言わない: ERR02（自分に重なる Path） | 40 | 0 |
| 描きかけなのに止める: GA.CO（素の MOS の配置） | 9 | 0 |
| 止めたが違反なし: ERR01（45° の Path） | 1 | 0 |
| 編集で壊したのに枠なし: CO.GG 25、GA.BG 17、CO.AD・CO.WD・DN.W1 各 9、CO.SM 8、DP.AP・DP.W1 各 3、DN.AN・ERMN09 各 2、ERMP08 1 | 88 | 0 |
| 公式では違反でないのに枠 | 0 | 0 |

残る違い。

- 層を足せば直る違反（CO.Z1・Z3、V1.Z1・Z2、GA.CO、GC.ANT など）は、作図を止めずに一覧に出す。
- ゲートのコンタクトを 1 クリックで置き、まだ放電先のないネットに触れると、GC.ANT で止める（1 件）。公式でも違反。
- 回路図の素子を変える作図は、1 回目だけ確認のために止める。
- ポートを消したときの GC.ANT は、枠を出さず一覧に出す。
- 折り返して自分の切り欠きを後から埋める Path は、途中のクリックで切り欠きの間隔違反として止めることがある（種 7 で 1 件）。

特殊カット（ガードリング、容量、ESD、抵抗）の図形を半分ずつ別の子セルに分けた比較は `test_device_rules` にある。

### コードと再現手順

- [標準ツール](../python/penguin/stock_preview.py)の `_check` は未所属の追加を区別する。形状への吸着は、CO・V1 と素子の層の規則境界にも効く（#190）。カット寸法の検査とは独立している。[移動と部分編集](../python/penguin/stock_move.py)では仮置換を使う。
- [Physical](../python/penguin/physical.py) の `check` は追加候補、`report(True)` は現状全体、`violations_since` は変更前後を比較する。[Rules](../python/penguin/tr1um.py) の `drc`、`device_drc`、`completion` と [素子の端子検査](../python/penguin/schematic_tr1um.py) を区別する。後者は PCell の制約や端子の証明で任意形状の公式抽出を代替しない。
- 新しい条件は境界の前後 1 格子と境界値で、通常・階層・確定後の再読込を比較する。[既存の境界試験](../examples/snap/boundary/README.md)は 26 条件。M1.S1 に併発する ER0045 も記録する。AC.W1 の非矩形は未比較。
- [公式検査](../python/penguin/verify.py)は保存した GDS を `drc/run.drc` と `lvs/run.lvs` へ渡す。規則 ID、マーカー位置、階層、比較対象の端子を照合する。ローカルで変更を拒否しただけのケースは公式判定との一致件数に含めない。

## 再現と残る差

TR-1um の Nix シェルで、リポジトリ直下から実行する。通常の `penguin/test` も各試験を拾う。

```sh
export QT_QPA_PLATFORM=offscreen KLAYOUT_PYTHONPATH="$PWD/penguin/python"
export PENGUIN_RESULTS="$(mktemp -d)"
export KLAYOUT_HOME="$PENGUIN_RESULTS/home"
mkdir "$KLAYOUT_HOME"
klayout -b -r penguin/tests/test_drawing_inventory.py
klayout -b -r penguin/tests/test_drawing_boundaries.py
klayout -b -r penguin/tests/test_conditional_boundaries.py
```

[合成境界試験](../tests/test_drawing_boundaries.py)は各境界の −50、0、+50 nm で GDS を再読込し、全体報告と公式の対象 ID の有無を比較する。単位は µm。WN.S2～S6 は順に 9.5、12、9.5、8、12、AR.WR は 10、AC.WC は 8、GA.CX は 1.5。M1.SW は幅 12 で間隔 2、M1.S1 はノッチ 1.4。併発する ER1402、ER0045 も確認する。CO.W1 は 1、通常 V1.W1 は 1.4 固定で超過も違反。

CO.AP・CO.AN は活性層による包囲 0.8、V1.WP は PO と接触するマージ済み V1 全体の最小幅 60。以前の見逃し 2 件を含む 45 境界例と、重なったカットの合成・PO との重なり／辺接触／離隔を試す 10 例で、対象 ID の局所見逃しと誤拒否は各 0。件数はマーカー数でなく規則と入力の組。未完成の抵抗・容量には他の警告や違反も残るため、境界上の対照は対象規則についてのみ合法。全結果は `drawing-*/規則名_差分nm/` と `cuts-*/条件名/` の GDS、drc.lyrdb、drc.log、rules.json で確認する。

既存パッドの追加 18 例は `pads-*/条件名/` に記録する。M1・M2 の PO 包囲 5 と V1P 包囲 15、AA・GA・同層金属への離隔 14、引出し幅 40、通常カットとパッドカットの間隔 1.5 を各境界と前後 50 nm で比較する。残りは活性・ポリの重なり、最後のカット削除、上下金属の削除。対象 ID の有無は全例で一致。別途発生する TapeOut の ER1811/1812 などは公式で確認する。

[標準ツールの試験](../tests/test_cut_guard.py)はビルド後に `QT_QPA_PLATFORM=offscreen PENGUIN_HOME="$(mktemp -d)" ./penguin/run -nc -z -r "$PWD/penguin/tests/test_cut_guard.py"` で実行する。所属が確定した CO と V1 の追加・置換候補を検査し、独立した確定検査で拒否、再入力、Undo・Redo を確認する。最後のカット削除と狭い引出しを拒否し、合法な引出しの追加・削除を許すことも確認する。[Move の試験](../tests/test_move_window.py)は離隔判定に必要な PO が通常の探索範囲外にある場合に全体検査に戻す。候補は Python から渡す。マウス操作や吸着の試験ではない。[差分試験](../tests/test_incremental_contacts.py)では追加位置から離れた PO も検査する。

[条件付き規則の試験](../tests/test_conditional_boundaries.py)は 47 箇所を 500 µm ごとに分け、−50、0、+50 nm の 141 条件で対象 ID と位置を比較する。`conditional-*/差分nm/sites.json` に各判定を記録する。CO.WB/WD、CC.W1、COE.W1、M1.SC は不足と超過をともに検出する。別の 3 入力で AR・AC が WN から 50 nm はみ出す場合、辺一致、内側の分類（WN.Z1/Z2）と M1.SCR、M2.SCR を同時に調べる。いずれも合成 GDS。既存違反の同一・重複・移動は全体報告の差分、配線層とカットの追加は該当する最終図形のプレビューと全体差分を比較する。補正候補の生成や保護された素子層の直接編集を許可する試験ではない。

同じ試験の `test_neighbor_gate` は AN・AP の隣接拡散にある遠端のゲートを含め、GC 追加候補・全体差分・再読込・公式 DRC を比較する。ゲートがある場合は合法、ない場合は DN.AN または DP.AP。追加で見つかった拡散の分類には、その外接矩形に接する GC・WN・ESD を索引から取得する。

`test_gate_sites` は 42 箇所で、AC.AN の間隔 2.8、AC.GC の包囲 1.4、AC.R1 の閉じた AN リング、GC.E2 の凹部の両側 1.2 と端部 2.4、CDE.GC と CSE.GC の 7・3 を比較する。ESD では AP と AN の両方で端の支持 5.1、ソース判定 5.2、欠落列、遠方の GC を含める。対象 6 規則の件数を位置ごとに照合する。ESD 認定や自動補正の試験ではない。

既存ノッチの差分は同一形状・重複による同一マージ結果なら空、50 nm 移動なら再検出する。特殊カット全種、全階層と全ツールの組合せ、実機入力、LVS はこの試験の対象外。#66 は継続。

## 既存パッドの境界で吸着する操作

Protect edits、Enforce、Smart snap が有効な標準ツールで、M1・M2 を対象にする。PO や V1P の位置は固定。Box の自由角と直線 Path の端点、単独矩形の Move・Partial で、同層の離隔 14 µm に足りない分を編集グリッドと製造グリッド上で補う。Partial は開口の包囲 5 µm とカットの包囲 15 µm の候補も表示する。引出しの幅不足が矩形で現れる場合は 40 µm も候補に含める。測定値は[対話 DRC](drd-measurements.md)を参照。

候補の接触先を照合し、別コピーで変更後の全体を再抽出してから補正する。自動補正による別の島への接触や切断は同じネット名でも許可しない。作図層上の対象を直接指定した場合はその位置の島への接続を許す。定規・他層・軸の参照にはこの例外を適用しない。複数矩形の Move と子セルの Move・Partial は、共通補正で各配置の変更前・要求位置・補正位置の接触を照合する。回転・鏡映を含む等倍直交配置が対象。親と子の全体を再検査し、非矩形、共通の合法位置が見つからない場合はパッド補正を見送る。[親子の試験](../tests/test_stock_hierarchy.py) は配置ごとの上限 107.5 と 107.4 µm、別配置との競合、既存接続の切断を比較する。確定時は実形状を独立して検査する。PE の差分には表示用の枠とは別に穴を含む全辺を使う。

[合成 Qt 試験](../tests/test_pad_snap.py)は 13.95、14、14.05 µm の離隔、開口とカットの包囲が別々または同時に効く場合、39.95 µm の引出し、接続変更、吸着無効、確定後の形状と履歴を確認する。[既存違反の回帰試験](../tests/test_pad_residual.py)は、最大片が変わらない領域の拡大と同面積の別形状、変更なし、40 µm への修正を比較する。いずれも上記の標準ツールと同じ offscreen 手順で実行する。同層の辺を始点と終点にした接続、定規候補の N 巡回と S 一時解除、[定規と他層が同じ位置を示すときの意図しない側面接触](../tests/test_path_diagonal_contacts.py)も比較する。角同士の離隔補正は #118（`35823df40`）を統合し、直交辺の最短距離と接触維持を検査する。物理入力、性能、全組合せの一致は未検証。

## デッキの照合表

[一覧試験](../tests/test_drawing_inventory.py)は入力とアダプタの層番号を突き合わせ、宣言の順序（ID の初出順）と重複数を以下と比較する。条件式だけの変更も検出するため、読み込むデッキとアダプタの SHA-256 を固定する。差が出たら分類・検査時点と境界試験を再確認して更新する。

| 区分 | 宣言数 | ID と重複数 |
|---|---:|---|
| 01_Basics | 48 | ERR00×12 ERR01×12 ERR02×12 ERR03×12 |
| 02_Device | 9 | [EXT]×6 Warning×3 |
| 03_Electrical | 2 | Warning×2 |
| 04_TapeOut | 15 | ER0045 ER0047 ER1402 ER1811 ER1812 ER1903 ER1904 ERMP08 ERMP11 ERMN09 ERMN12 ERCSIO06×2 ERCSIO13 ERCSIO16 |
| Cat-1 | 10 | WN.Z1 WN.Z2 WN.Z3 CO.Z1 CO.Z3 V1.Z1 V1.Z2 PO.Z1 PO.Z2 PO.Z3 |
| Cat-2 | 29 | WN.W1 WN.S1 WN.N1 WN.S2 WN.S3 WN.S4 WN.S5 WN.S6 WN.S7 WN.AP×2 WN.AN×2 AR.S1 AR.WR AN.WR AR.AN×2 AC.W1×3 AC.S1 AC.WC AN.WC AC.AN AC.GC AC.R1 GA.CX×2 |
| Cat-3 | 28 | AP.W1 AP.S1 AP.AN×2 AP.WM×2 AP.LM×2 AP.WN DP.W1 DP.S1 DP.AP DP.AN×2 AN.W1 AN.S1 AN.AP×2 AN.WM×2 AN.LM×2 AN.WN DN.W1 DN.S1 DN.AP×2 DN.AN |
| Cat-4 | 35 | GC.W1 GC.S1 GC.GR×2 GA.AP GA.AN GC.EP GC.EN GC.E2 GA.BG GA.CO CO.W1×3 CO.WM×3 CO.WB×3 CO.S1 CO.CL CO.SM×2 CO.WD×3 CO.SD CO.AD CO.AP CO.AN CL.GC CO.GG×2 CO.GC |
| Cat-5 | 44 | AR.W1×2 AR.L1×2 RR.SZ RR.RT AR.GC×2 AR.PW AR.XY×2 GC.R1 GC.R2 GC.R3 GR.W1×2 GR.L1×2 RS.SZ RS.RT GR.S1 GR.AP×2 GR.AN×2 CR.W1 CR.W2×2 CR.W3×3 CR.AR CR.AT CR.ASN CR.ASW CC.W1×3 CO.SC CC.AC CC.AN CO.GR CO.GS CO.RT |
| Cat-6 | 26 | M1.W1 M1.W3 M1.S1 M1.SC×2 M1.CO M1.CC M1.CL M1.SW V1.W1×3 V1.WP V1.S1 V1.M1 V1.GA×2 V1.CO×2 V1.CL M2.W1 M2.W3 M2.S1 M2.V1 M1.SCR M2.SCR |
| Cat-7 | 34 | APE.WM×2 APE.LM×2 APE.AN×2 APE.XY×2 APE.CO×2 ANE.WM×2 ANE.LM×2 ANE.AP×2 ANE.XY×2 ANE.CO×2 COE.W1×3 COE.S1 COE.SE×2 CDE.GC×2 CSE.GC×2 COE.AP COE.AN COE.APT COE.ANT |
| Cat-8 | 21 | PO.W1×2 PO.S1 PP.W1 PP.S1 M1.PO M2.PO M1.V1P M2.V1P M1P.AA×2 M2P.AA×2 M1P.GA×2 M2P.GA×2 M1P.M1 M2P.M2 M1P.PE M2P.PE |
| Cat-9 | 1 | GC.ANT |

<!-- sources -->
```text
6f1ece6c37de872af75c4249eb02e9d211b2e13a29661dd20b95806ae72435e2  00_Layers.drc
b8cfb0df7b6e98db833a8019b50fad3be9672b91793d215690c4e0dfb480c2ff  01_Basics.drc
f2a79da0cfe7f1bca89b2b00bd7576393eb302a20b8568f16f6214f4bf2729bc  02_Device.drc
497d9cd3ddbccbba68f73553618b455fecffe849b4be37f10d750030b7bde085  03_Electrical.drc
56b7d1905429bf49bcc1313413e33f1fe69d87af104e287ecfa1a9981447ae6f  04_TapeOut.drc
8ffc43f3ea42fedf8f6f39facfada8309cd16d089a3af1b26016526e215f56ca  run.drc
48f5a04406729925f7877355cf90301062f19c2340b010fe910ceb783b0153bf  tr1um.py
```
