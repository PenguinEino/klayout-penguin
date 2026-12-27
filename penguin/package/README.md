# 配布物の作り方

Nix なしで、ダブルクリックだけで動く KLayout Penguin を作る。中身は、このフォークをまるごとビルドした KLayout と、`collect.py` が集めたフォルダーの 2 つ。3 つの OS で共通の約束をここに書く。

| ファイル | 役目 |
| --- | --- |
| [collect.py](collect.py) | OS に依らない中身を集める |
| [smoke.py](smoke.py) | 出来た配布物が動くかを、画面なしで確かめる |
| [examples](examples) | smoke が使うインバータ（GDS と、それに対応する SPICE） |

## 置き場所

`collect.py` の出力を `klayout-penguin` という名前で、実行ファイルから見て次の場所に置く。

| OS | 実行ファイル | フォルダー |
| --- | --- | --- |
| Linux | `bin/klayout` | `share/klayout-penguin` |
| macOS | `Contents/MacOS/klayout` | `Contents/Resources/klayout-penguin` |
| [Windows x64](windows/README.md) | `KLayout Penguin.exe` | 実行ファイルの隣の `klayout-penguin` |

```text
klayout-penguin/
  VERSION          版、コミットまたは試験ビルドの識別子、KLayout の版、PDK のコミット。起動時の目印でもある
  LICENSE  COPYRIGHT  NOTICE.md  THIRD_PARTY.md  LICENSES/
  penguin/         start.py、python/penguin、xschem/*.tcl、package/smoke.py と例
  pdk/TR-1um/      flake.lock と同じ版の PDK のうち、使う部分だけ
  python/          同梱する Python（下を参照。collect.py は作らない）
```

```sh
python3 penguin/package/collect.py 出力先/klayout-penguin
```

Python 3.9 以降の標準ライブラリだけで動く。PDK は GitHub から取り、`penguin/nix/flake.lock` のハッシュと合わなければ止まる。手元の写しを使うときは `--pdk` にフォルダーか tar.gz を渡す。git のない所では `--commit` を付ける。

各 OS の担当が足す物:

- `python/`: `KLAYOUT_PYTHONHOME` になる。標準ライブラリを、その OS の Python の並び（`python/lib/python3.13` など）で置く。フォルダーがなければ何も設定しないので、別の置き方をしてもよい。
- `LICENSES/` に、同梱したライブラリの一覧とライセンスの全文。
- Qt の `offscreen` プラグイン。smoke が使う。

## 起動

引数も環境変数も、起動用のスクリプトも要らない。KLayout の実行ファイルが起動の最初に上の場所の `VERSION` を探し、あれば配布版として動く（[penguinPackage.h](../../src/klayout_main/klayout_main/penguinPackage.h)）。なければ今までと同じで、Nix での使い方は変わらない。

- ほかの KLayout、Python、Ruby、Qt のための環境変数を消し、`PDK`、`PDK_ROOT`、`KLAYOUT_PATH`、`KLAYOUT_HOME`、`KLAYOUT_PYTHONPATH` を配布物の中に向ける。
- 設定は `~/.klayout-penguin` に作る。普段の KLayout の設定には触らない。場所は `PENGUIN_HOME` で変えられる。
- 編集モードで開き、`penguin/start.py` を読み込む。`-b` と `-zz` では読み込まず、普通の KLayout と同じに動く。
- 公式の DRC/LVS と保存の作業は、同じ実行ファイルを別プロセスで動かす。場所は `PENGUIN_KLAYOUT` に入る。
- 配布物の中には何も書かない。Python の `.pyc` も設定のフォルダーに置く。

## 守ること

- 配布物は、開いた後に場所が変わらない形にする。レイアウトに付く `.penguin.json` は、PDK の記号ファイルを絶対パスで覚える。起動のたびに場所が変わると、前に作った図の回路図を読み直せない。Linux の AppImage と、macOS で「アプリケーション」に移さずに開いたとき（App Translocation）がこれに当たる。
- Xschem は同梱しない。`PATH` とよくある場所から探し、`PENGUIN_XSCHEM` で場所を指定できる。ない PC では、レイアウトを開く、描く、公式 DRC を実行することはできる。`.sch` の読み込みと、`.sch` から作ったレイアウトの LVS はできず、理由を画面に出す。
- 個人のパスを入れない。`collect.py` は自分が集める分を調べて、見つけたら止まる。ビルドした物は各 OS の担当が調べる。

## 確かめ方

```sh
python3 配布物の中の/klayout-penguin/penguin/package/smoke.py 実行ファイル 結果のフォルダー
```

Python は 3.8 以降なら何でもよい。新しいホームフォルダーと、わざと壊した環境変数で 2 回起動する。終了コード 0 と、最後の `PASS package` で合格。結果のフォルダーに画像、デッキの記録、`checks.json` が残る。

1. 起動: パネル、PDK、Python が配布物の中の物であること
2. **File → New Layout** で未保存の図に M1 を描く。間隔不足に印が出て、Undo で消え、公式 DRC が 0 件になること
3. 同梱の例を開き、公式の DRC が 0 件、LVS が一致
4. 標準の **Path** で線を 1 本、マウスの操作として描き、もう一度 DRC 0 件、LVS 一致
5. わざと壊すと、DRC と LVS の両方が見つける。取り消すと元に戻る
6. 保存して閉じ、開き直して同じ図形
7. 回路図: Xschem があれば `.sch` から作って検証まで。なければ、理由の文が出ること
8. ダブルクリックと同じ起動で、窓が出ること。普段の KLayout の設定を作らないこと

Python のない PC での動かし方は、`smoke.py` の先頭にある。ビルドした木での同じ確認は `penguin/tests/test_package.py`。
