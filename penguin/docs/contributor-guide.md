# 環境・ビルド・試験

進め方は [CONTRIBUTING.md](../../CONTRIBUTING.md) にある。ここには、コードの地図とコマンドだけを置く。


## コードの構成
- **C++ ネイティブ層（`src/db`, `src/laybasic`, `src/layui`, `src/edt`, `src/lay`）**:
  - `db::EditGuard`（保護中のトランザクション監視・ロールバック）、`edt::EditorHooks`（標準ツールのホバー検査・境界スナップ・確定前拒否）、Undo 時の図形スロット順序維持、KiCad 相当のパン／ズーム／ピンチ処理。
  - `./penguin/build` は上記 5 ライブラリ（`libklayout_{db,laybasic,layui,edt,lay}`）のみをソースから再ビルドし、それ以外は Nix の KLayout 0.30.13 を利用する。
  - Nix 側の `libklayout_layview` などは、再ビルドするクラスを継承している。`LayoutViewBase` のように外から継承されるクラスには、メンバ変数と仮想関数を足さない（起動後に落ちる）。状態は `LayoutCanvas` などに置く。
- **Python 層（`penguin/python/penguin/`）**:
  - 回路図同期・相互プローブ・ECO: `schematic.py`, `schematic_tr1um.py`, `probe.py`, `eco.py`, `eco_nets.py`
  - 配置・アナログ制約・階層: `placement.py`, `pick_up.py`（未配置の素子を Move に渡す）, `child_context.py`, `occurrences.py`
  - 移動中の補助線: `move_guides.py`（動かす素子を除いて一度だけ抽出し、端子を移して線を組み直す）
  - 未配線の補助線の描き方: `ratsnest.py`（太さ、濃さ、色。画面の上に重ねた 1 枚の透明な部品に描く）
  - 吸着の値と、どこに合うかを選ぶ処理: `snap_pick.py`（全部の操作が使う）。描く時の候補を集める所: `drawing_snap.py`（ウェルや拡散の縁は `layer_borders.py`）、貼り付け: `paste_snap.py`、Instance: `instance_snap.py`
  - 吸い付いた相手の印（間隔の寸法、白丸、線）: `snap_marks.py`（見え方は `LOOK` の 1 行で決める）
  - 置けない領域の見え方: `closed_area.py`（`LOOK` の 1 行で 3 案を切り替える。止まる位置には使わない）
  - 選択: `overlap.py`（重なった候補の一覧）, `connected.py`（つながる配線）
  - 接続抽出・対話 DRC・スナップ・配線: `physical.py`, `editor.py`, `stock_preview.py`, `stock_move.py`, `keep_connected.py`（配線が素子についてくる）, `wire_follow.py`（配線の変形の計算）, `wire_drag.py`（Partial でずらす区間）, `native_snap.py`, `router.py`, `taps.py`（前の版で置いたタップの検査）, `ui.py`
  - 編集グリッドを PDK の製造グリッドに合わせる: `pdk_grid.py`
  - 断るクリックの確認: `stock_click.py`, `click_window.py`（周りの図形だけで違反を確かめる。確かめられなければ全体を検査する）
  - ネットと層の強調、金属のネット名: `net_focus.py`（C++ の `LayoutView#set_layer_focus`）
  - 標準の Path の配線中に、接続先を示す: `net_guides.py`
  - ひとりでに消える印（クリックを断った理由、編集で新しくできた違反と動かした物の違反）: `passing.py`
  - 短絡した図形が触れ合う場所: `meetings.py`
  - 違反の描き方（辺、矢印、必要な位置、値）: `dimension.py`。標準ツールと一覧の表示が共通で使う。ふだん出さない補助表示は `panel.details` を見る。
  - 置ける範囲の計算と表示: `placeable.py`, `placeable_ui.py`。指定した範囲の外を暗くする共通の部品: `spotlight.py`（C++ の `LayoutView#set_spotlight`）
  - 正式 DRC/LVS・保存結果復元: `verify.py`, `save_verify.py`, `save_worker.py`, `submission.py`（提出前の検査）, `chip_reference.py`（枠つきチップの回路図）, `saved_results.py`, `reports.py`, `rebuild.py`, `signoff.py`
  - 保存前の控えと復旧: `recovery.py`
  - 検証結果の説明: `explain.py`（入口）, `explain_layout.py`（図形と端子）, `explain_nets.py`（断線と短絡）, `explain_devices.py`（素子）, `trace.py`（短絡した図形）, `explain_tr1um.py`（TR-1um の言葉）, `explain_submission.py`（名前と製造用の層）, `wording.py`（日本語と英語）
  - PDK アダプタ: `tech.py`（汎用インタフェース）、`tr1um.py`（TR-1um 固有ルール）。[別の PDK に移植するときの確認事項](process-portability.md)
- **Xschem 連携（`penguin/xschem/bridge.tcl`）**: ファイルベースのメールボックス経由で双方向ハイライト・端子プローブを行う。

## Mac がない場合（GitHub Actions）

[Penguin macOS](../../.github/workflows/penguin-macos.yml) は、選んだブランチを macOS ランナーでビルドして試験する。必要なのは push 権限と `gh` だけ。編集と `Penguin checks` 相当の確認は Linux や Windows でもできる。

`gh` は、相手を書かないと元の KLayout を相手にすることがある。先に、push できるリポジトリ（自分の Fork など）を `GH_REPO` に入れる。

```sh
# 関係するスイートだけを実行（普段はこちら）
gh workflow run penguin-macos.yml -R "$GH_REPO" --ref <ブランチ名> -f suites="test_path_trials test_history"
# C++ を変えたブランチの初回だけ、ビルドを許可する
gh workflow run penguin-macos.yml -R "$GH_REPO" --ref <ブランチ名> -f suites="test_shape_churn" -f build=true
# 全スイート、サインオフ監査、ナビゲーション試験
gh workflow run penguin-macos.yml -R "$GH_REPO" --ref main -f suites=all

gh run list -R "$GH_REPO" --workflow penguin-macos.yml --limit 3
gh run view <実行番号> -R "$GH_REPO" --log-failed
gh run download <実行番号> -R "$GH_REPO"   # 各スイートのログ（7 日間保存）
```

このワークフローより前に作ったブランチは、最新の `main` を取り込むと起動できる。性能測定、実機のトラックパッド・マウス、画面の見た目は対象外。結果は合成入力として報告する。同じコミットで合格した試験の繰り返しと、頼んでいないビルドは、macOS を起動する前に自動で止まる（[判定](../../.github/scripts/macos_gate.py)）。


## 手元で試験する場合
- macOS（Apple Silicon）、Xcode Command Line Tools、Nix。[入れ方](../README.md#macos-で起動する)。
- KLayout、Qt、Xschem、PDK の版は [penguin/nix](../nix/flake.nix) と、その `flake.lock` で決まる。`./penguin/env <コマンド>` は、その環境でコマンドを動かす。別の flake を試すときは、フォルダを `PENGUIN_EDA` に設定する。使う人に配るコマンド `klayout-penguin` も[ここで作る](../nix/README.md)。

### ビルドと試験
```sh
# 1. 新しい worktree でビルド（並列度は CPU コア数の 7 割以下を目安）
JOBS=3 ./penguin/build

# 2. 単体スイートをオフスクリーン・隔離ディレクトリで実行
OUT=$(mktemp -d)
mkdir -p "$OUT/home" "$OUT/results" "$OUT/pycache"
./penguin/env env \
  QT_QPA_PLATFORM=offscreen \
  DYLD_LIBRARY_PATH="$PWD/build-release" \
  KLAYOUT_PYTHONPATH="$PWD/penguin/python" \
  PYTHONPYCACHEPREFIX="$OUT/pycache" \
  PENGUIN_HOME="$OUT/home" \
  KLAYOUT_HOME="$OUT/home" \
  PENGUIN_RESULTS="$OUT/results" \
  klayout -e -nc -z -rm "$PWD/penguin/start.py" -r "$PWD/penguin/tests/test_stock_draw_veto.py"
```

- **既存ビルドの読み取り専用再利用（高速化のコツ）**: C++ 変更がないブランチやレビュー対象で、手元に別 worktree の `build-release` がある場合、`git diff <build_sha>..HEAD -- src/` が完全に空であることを確認したうえで `DYLD_LIBRARY_PATH=/path/to/verified/build-release` を指定すれば再ビルドを省ける。
- **`Penguin checks` と同じ確認**:
  ```sh
  PYTHONPYCACHEPREFIX="$(mktemp -d)" python3 -m compileall -q -f penguin
  python3 -I .github/scripts/test_macos_gate.py
  ```
- **全スイート一括実行**: `PENGUIN_JOBS=6 PENGUIN_BENCHMARK=0 ./penguin/test`。`PENGUIN_JOBS` は同時に動かす数で、省略すると 1 本ずつ。選んだスイートだけなら `./penguin/test <新しい出力先> test_path_trials test_history`（`ERROR:` / `FAILED` / `Warning: Duplicate GSI` / `skipped=` が出ると失敗扱い）。
- **スイートを分ける**: `PENGUIN_JOBS` が 2 以上なら、長いスイートは何個かの KLayout が試験を 1 件ずつ取り合って進める。順番は決まっていないので、前の試験が残した状態に頼らない。書き方は [Linux の試験](linux-test.md) の「スイートを分ける」。
- **スイートの中の並列**: 互いに独立した公式の検査を続けて流すスイートは `tests/together.py` で並べる。検査は 1 つも省かず、それぞれ自分の入力で最初から走り、判定は並べた順に行う。`PENGUIN_DECKS` は 1 スイートの中で同時に動かす数（省略すると 3、`PENGUIN_JOBS` が 2 以上なら CPU の数に合わせて 2〜6。1 なら順番に）。
