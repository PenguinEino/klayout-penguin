# Xschem と KLayout Penguin の回路図連携

## 操作

1. 保存した回路図を、上のツールバーの **Schematic → Open .sch…** で開く。例題は `./penguin/env python3 penguin/xschem/examples.py <新しい出力先>` で作る。回路図の書き出しには実際の Xschem と各 PDK のシンボルが必要。
2. [Xschem] で連携ウィンドウを起動する。回路図側で素子、ラベル、配線を選ぶとレイアウトに反映する。素子を一つ選んで Penguin メニューから端子を選ぶと、その端子の物理的な接続点を表示する。
3. レイアウトの選択ツールで素子や端子パッドを一つ選ぶと、Xschem 側でも選ばれる。多指の同一端子が複数の拡散領域に分かれる場合、回路図の一つの端子からすべての接続点を表示する。
4. 変更した回路図を保存し、トップセルで [Update] を開く。単独の改名も初期状態では削除と追加で表示する。配置を引き継ぐ場合は旧名と新名を確認して [Pair rename] を押す。適用する行を選び [Apply selected] を押す。保留中の変更がある間は配線とサインオフを再開できない。レビュー後に回路図を変更した場合は保存して [Reload] で読み直す。
5. [Export] で出力したストリームと同じ場所に .penguin.json を保管する。再開時には元の回路図、子回路、参照シンボルも必要。接続点の位置や名前とファイルの組が合わない場合は対応する組を開き直す。ファイル間の整合性を確認するダイジェストには電子署名の機能はない。

## 複数の素子を選んで配置する

Xschem で同じ階層の素子または子回路を複数選択する。配線やラベルは選択に含めない。Placement が開き、対応する行が選ばれる。配列や並列素子は対応する全行に展開する。

- 配置済みと未配置が混在するとき、未配置だけを動かすには 一覧で **Staged** の行だけを選び、[Pick up] を押して置く。
- Placement の選択行と違う組が届いた場合は、現在の行を維持して通知する。変更するには行の選択を解除し、Xschem 側で選び直す。
- 子回路内の選択はトップで該当箇所だけを拡大する。**Schematic → Edit cell…** で表示されたセル名を選び **Edit cell** を押すと選択を引き継ぐ。共有セルを編集すると全配置に反映される。

描画中に届いた選択は破棄する。描画終了後に選び直す。回路図を変更した場合は保存と [Update] を済ませてから再選択する。

## 公式検証の結果から位置を特定する

上のツールバーの **DRC** か **LVS** が終わったら、下の行の右端の結果を押して **Findings** を開く。規則 ID、セル、ネット、素子名で結果を絞り込み、行をクリックして該当箇所を拡大する。子セルの指摘はインスタンスごとの向きと位置で表示する。Xschem を連携している場合、端子や素子、ネットとの対応が一意の指摘は回路図にも表示する。短絡して複数ネットに属する金属など、対応を特定できない場合は[公式の結果](../docs/verification-results.md)で詳細を調べる。レイアウト、回路図、検証時の入力、レポートが変わった場合は検証を再実行する。

## TR-1um の素子と検証範囲

寸法は µm 表記。表の範囲はアダプターの入力条件で、全組合せをサインオフしたという意味ではない。中心基準で 0.05 µm グリッドを保つため、幅と長さは 0.1 µm 刻み。SPICE の無接尾辞の値は SI 単位で解釈する。

| Xschem モデル | 接続点 | PCell と入力条件 | 実 PDK での検証例 |
| --- | --- | --- | --- |
| NMOS、PMOS | D、G、S、BG | fet_n、fet_p。指当たり W は 3.4–60、L は 1–30 | インバータ、NAND、二指電流ミラー、差動対 |
| F_RS | PLUS、MINUS | res_poly。W は 4、6、12、20、L は 20–100 | W 4、L 20 |
| F_RR | PLUS、MINUS、SUB | res_diff。W は 2.8、4、6、12、20、L は 13–100 | W 4、L 13 |
| F_CSIO | 1、2、3 | moscap。X、Y は各 28.5–120 | X 28.5、Y 28.5 |
| DN、DP | PLUS、MINUS | diode_n、diode_p。W、L は各 3.6–45 | W 3.6、L 3.6 |
| ipin、opin、iopin | 各ネット | M1 と端子ラベル | スカラー、バス |
| subcircuit | 子セルのポート名 | 子回路のセルを再利用。数値パラメータの異なる呼出しは別マスター | インバータの 0° と 180°、二要素配列 |

MOS の W は一素子の合計幅。nf は物理的な指の本数で、隣り合う指の拡散を共有する。m は独立配置できる並列素子の個数。タップとゲートコンタクトは対応する素子と一緒に生成する。基板とウェルの取り違え、フィンガ間の配線漏れなどはレイアウト側で検査する。

Xschem が出力した端子順を使い、数値の .param、階層のパラメータ、SI 接尾辞、四則演算、べき乗、abs、min、max、sqrt を解決する。未定義の式、循環参照、未対応のシミュレータ指令は拒否する。任意のシミュレーション用ネットリストを取り込む機能はない。アダプターの対応モデルと生成処理は [schematic_tr1um.py](../python/penguin/schematic_tr1um.py) を参照。

## 再現試験

ビルド済みの fork と TR-1um 環境でリポジトリ直下から実行する。

~~~sh
klayout -zz -r "$PWD/penguin/tests/test_schematic.py"
klayout -zz -r "$PWD/penguin/tests/test_schematic_eco.py"
QT_QPA_PLATFORM=offscreen ./penguin/run -nc -z -r "$PWD/penguin/tests/test_schematic_gui.py"
QT_QPA_PLATFORM=offscreen ./penguin/run -nc -z -r "$PWD/penguin/tests/test_schematic_tk.py"
QT_QPA_PLATFORM=offscreen ./penguin/run -nc -z -r "$PWD/penguin/tests/test_reports.py"
QT_QPA_PLATFORM=offscreen ./penguin/run -nc -z -r "$PWD/penguin/tests/test_channels.py"
~~~

- [回路図・素子](../tests/test_schematic.py) は全標準セルの生成、個別素子の公式 DRC/LVS、階層パラメータ、Tcl の双方向連携、保存後の対応検査を含む。
- [設計変更](../tests/test_schematic_eco.py) は改名候補の衝突、部分更新、独立した配線の保持、子セル更新、古いレビューの拒否を扱う。
- [GUI](../tests/test_schematic_gui.py) は実際の Qt コントロール、パッドのマウス選択、Undo/Redo とエラーからの復帰を確認する。[Tk 連携](../tests/test_schematic_tk.py) は専用の Xvfb で実際の Xschem を立ち上げ、階層端子への移動、メニューからの選択、未保存配線の検出を確認する。未保存の検出は Xschem の modified 状態に依存する。Tcl で直接 setprop を呼ぶなど、Xschem 自身が変更扱いしない操作は、保存してから更新する。
- [検証結果の参照](../tests/test_reports.py) は実際に違反を発生させ、公式デッキの座標、誤った対応先へのジャンプの抑止、設計変更後の無効化を確認する。
- 再起動後の公式検証 は七回路を配線し、別プロセスで GDS と OASIS を読み直して公式デッキを実行する。
