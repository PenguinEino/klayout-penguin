# KiCad のビュー操作を Qt に移植する

この Mac の KiCad.app の CFBundleShortVersionString と同じ 10.0.8 を採用した。原本は [KiCad 10.0.8 のコミット e432bea](https://gitlab.com/kicad/code/kicad/-/tree/e432beac2668303194ba2040274f9e5efe773fc0)。[wx_view_controls.cpp](https://gitlab.com/kicad/code/kicad/-/blob/e432beac2668303194ba2040274f9e5efe773fc0/common/view/wx_view_controls.cpp)、[zoom_controller.cpp](https://gitlab.com/kicad/code/kicad/-/blob/e432beac2668303194ba2040274f9e5efe773fc0/common/view/zoom_controller.cpp)、[zoom_controller.h](https://gitlab.com/kicad/code/kicad/-/blob/e432beac2668303194ba2040274f9e5efe773fc0/include/view/zoom_controller.h) の各ファイルに記載された GPL-2.0-or-later と著作権表示を移植先に残した。

[layKiCadViewControls.h](../../src/laybasic/laybasic/layKiCadViewControls.h) が入力の解釈と移動量・倍率を担当する。[layTrackpadNavigation.h](../../src/laybasic/laybasic/layTrackpadNavigation.h) は Qt のイベントを渡し、表示倍率・反転・回転を含む座標変換とフレーム更新を KLayout 上で行う。

## macOS の標準操作（`7e522ef`）

|操作|Penguin の動作|
|---|---|
|縦ホイール・二本指の縦スクロール|最初の有効入力でカーソル下の点を中央に移して拡縮する。水平成分は無視し、斜めでも縦成分だけを使う。|
|Shift・⌘ と縦スクロール|Shift で縦、Qt の `ControlModifier`（通常の macOS では ⌘）で横へパンする。移動量は回転量 × 表示の高さまたは幅 × 0.001。|
|ピンチ|開始点を中央に移し、更新ごとに `1.0f + float(value)` を掛ける。Qt 6 の実入力ではウィンドウ座標をそのまま使わず、グローバル位置からキャンバス座標を求める。|
|右・中ボタンのドラッグ|右は押下位置から 1 論理 px に達した時点で最初の移動分も含めてパンする。そこまでの手ぶれはクリックとして解放時に渡す。中は最初の移動からパンする。|
|右ボタンを押しながら二本指で移動|精密スクロールの `pixelDelta` を両軸に適用する。右を離しても同じ列の慣性はパンを続ける。この入力が実機で届くかは未確認。|

**ズームが速いとき**は設定の `Navigation → Zoom And Pan → Scroll zoom speed` を下げる。macOS の `Auto`（`kicad-zoom-speed=0`）は手動の 10 と同じ。1〜10 の値を `s` とすると、回転量 `r` が正なら倍率は `1 + min(abs(r), 100) × 0.001 × s`、負ならその逆数。例えば `r=+10` のとき、Auto で 1.10 倍、5 で 1.05 倍、1 で 1.01 倍になる。調整できるのは一回の増減量で、入力の検出しきい値やピンチ倍率は変わらない。描画をまとめても倍率は入力ごとに掛ける。

設定の `Pan instead of zooming when scrolling`（旧 `Mouse wheel alternative mode`） を有効にすると、修飾なしの精密スクロールは二軸パン、通常ホイールは縦パン、⌘ はズーム、Shift は横パンになる。ズームとピンチはカーソル位置を保つ。

### 画面端の自動パン（macOS）

長い配線では、設定の `Navigation → Zoom And Pan → Auto-pan at canvas edges` をオンにする。初期値はオフ（`edge-auto-pan=false`）。Penguin の Route や Box で始点を置いた後、または接続したセルで Protect edits を有効にして標準の Move・Box・Path・Polygon などを編集中に、キャンバス端の 24 論理 px 以内へポインターを動かす。端に近いほど速く進み、静止中もポインター直下の候補と違反マーカーを更新する。パンだけでは頂点や移動先は確定しない。

内側に戻すと停止する。Esc で編集を中止したとき、キャンバスを離れたとき、ウィンドウの非アクティブ化やモーダルダイアログでも停止する。再開するには端でもう一度ポインターを動かす。右・中ドラッグ、スクロール、ピンチの間は手動操作が優先される。慣性スクロール中も端パンは再開しない。手動操作が終わってから端でポインターを動かすと再開する。

### 矩形ズームと設定の復帰

- **矩形ズーム**は Option を押しながら右ボタンで左上から右下へドラッグし、枠を確認して離す。枠が出ている間に Esc を押すと矩形ズームだけを中断できる。配線中は Esc を押し続けても経路が残り、離してからもう一度押すと配線を中断する。右上へドラッグすると全体表示、左へドラッグすると縮小する。
- **既定値への復帰**は設定の `Navigation → Zoom And Pan → Restore Zoom and Pan Defaults` を押し、OK で確定する。スクロールをズームに戻し、速度を Auto、パン距離を 15% にし、画面端の自動パンをオフにする。同じページの貼り付け時の動作は維持する。確定前なら Cancel で変更を破棄できる。
- **保存の確認**は速度を 4 にして OK で確定し、通常終了後に同じ Penguin ホームで再起動して値を確認する。従来の `mouse-wheel-mode`、`pan-distance`、`kicad-zoom-speed` をそのまま使い、速度設定がない場合は Auto になる。

`penguin/nav/test.sh "$PWD/build-release"` は Qt オフスクリーンで矩形の確定・中断と表示履歴、感度、設定ページの操作、旧設定の読込と保存後の再読込を検査する。実機のボタン併用やアプリの終了・再起動は別途確認する。

### KiCad との差が残る操作

- 指定されたピンチの中央寄せは、KiCad の `CenterOnCursor` と `onMagnify` を組み合わせたもの。KiCad 単体の `onMagnify` はイベント位置を保つ。右ボタン併用スクロールも Penguin 固有の割り当てで、移動量の計算に `onPanGesture` を使う。KiCad の macOS 版はこのタッチパンを登録しない。
- KiCad の `onWheel` はその都度ポインタ位置を確認し、中央への移動が成功するとビューを移す。Penguin は移動前の座標が遅れて届いても、連続操作の最初に決めた点を保つ。途中でポインタを動かしても追従しない。実ポインタの移動要求はアクティブなウィンドウの `spontaneous` 入力に限る。スナップした十字位置、移動要求の失敗、画面端から反対側へのワープは再現していない。

### Cocoa の回転量と丸め

符号付きの `scrollingDeltaY` を `d` とする。[wxWidgets 3.2.8](https://github.com/wxWidgets/wxWidgets/blob/v3.2.8/src/osx/cocoa/window.mm#L776-L847) と [Qt 6.11.0](https://github.com/qt/qtbase/blob/v6.11.0/src/plugins/platforms/cocoa/qnsview_mouse.mm#L647-L675) の変換を[比較試験](kicad_compare.cc)で次のようにモデル化した。Penguin は位相があるか `MouseEventSynthesizedBySystem` なら精密入力と扱う。

|入力|wx の縦回転量|Penguin が Qt から取り出す値|
|---|---|---|
|精密| `int(float(d))` | `angleDelta().y() / 2`。分子は `int(2*d)` |
|非精密| `int(float(10*d))` | `pixelDelta().y() / 2`。分子は `int(20*d)`。角度値は別の `deltaY` 由来で ±120 に飽和する |

整数除算は正負ともゼロ方向へ切り捨てる。精密入力の `d=±0.75` は角度値が ±1 でも回転量は 0。整数境界の直前では wx の単精度丸めで整数をまたぐ場合があり、Qt が捨てた小数は復元できない。さらに wx が小数の縦移動を回転量 0 で通知すると、KiCad は倍率を変えず中央寄せだけ行う可能性がある。Penguin は回転量 0 で移動しない。比較器も縦の 0 を参照関数へ渡さないため、この差は検出しない。

## ソース比較の範囲

`7e522ef` では DPR 1・2 で各 **231 件、失敗 0 件**。中心誤差の最大は順に 0.707107、0.353553 論理 px。判定は中心誤差 ≤ 0.71、`abs(表示幅 × 参照倍率 − 800) < 1e-5` と参照側のワープ回数。

|条件|各 DPR の件数|
|---|---:|
|移動量 19 通り × 精密・非精密 × 縦・Shift・⌘・横のみ・斜め|190|
|手動速度 1〜10、回転量 ±15（ビューの設定値を直接変更）|20|
|中央寄せを組み合わせたピンチ|6|
|右併用パン、右ドラッグ、中ドラッグをそれぞれ 5 種類の移動ベクトルで比較|15|

[比較スクリプト](kicad_compare.sh)は冒頭のコミットと 3 ファイルの SHA-256 を照合し、KiCad の関数とドラッグ中の計算部分を抽出してコンパイルする。参照側は wx の入力と回転なしの 800 × 600 ビューを模し、水平パン無効、方向反転なし、ポインタ移動成功を仮定する。Penguin 側はビルド済みキャンバスに Qt イベントを送る。実際の両アプリに同じ物理入力を与えた比較ではなく、OS の配信、設定画面の操作、実ポインタの軌跡、操作感の一致は評価していない。

