# Nix の環境と、コマンド klayout-penguin

| ファイル | 役目 |
| --- | --- |
| [flake.nix](flake.nix)、`flake.lock` | KLayout、Qt、Xschem、PDK の版。開発用の環境 `tr1um` と、パッケージ `klayout-penguin` |
| [compile](compile) | 変えた 5 つのライブラリのビルド。`penguin/build` と `package.nix` の両方が使う |
| [package.nix](package.nix) | 使う人のコマンド `klayout-penguin` と `klayout-penguin-examples` |
| [archive](archive) | ビルド済みの物を入れた書庫を作る |

## 動き

- 標準の KLayout 0.30.13（nix-eda の物）の上に、5 つのライブラリを重ねる。`penguin/run` と同じで、試験もこの形で行う。
- 環境変数はコマンドが自分で設定する。ほかの KLayout、Python、Ruby、Qt の設定には影響されない。設定は `~/.klayout-penguin`（`PENGUIN_HOME` で変えられる）に作り、普段の KLayout の設定には触らない。
- PDK は、いつも `flake.lock` の版を使う。`PDK_ROOT` がほかの版でも変わらない。
- レイアウトに付く `.penguin.json` は、PDK の中のファイルを `/nix/store` の絶対パスで覚える。開く時に、今の PDK の同じファイルへ読み替える。中身が変わっていれば、今までどおり読み直しを求める。
- PDK の中の回路図は書き換えられない。`klayout-penguin-examples 新しいフォルダ` で、練習用の回路図を作れる。

```sh
nix run '.?dir=penguin/nix#klayout-penguin'   # このソースから。最初は 5 つのライブラリをビルドする
```

## ビルド済みの物

公開の環境 [PenguinEino/eda](https://github.com/PenguinEino/eda) は、書庫を flake の入力にしている。書庫の中の並びはこのリポジトリと同じで、`src` の代わりに `native/<system>` がある。ハッシュは `eda` の `flake.lock` にあるので、署名の鍵も、使う人の設定も要らない。

ライブラリは、ビルドした時の KLayout と Qt の場所を名指しする。`eda` の側で `inputs.nix-eda.follows` を付けて違う版にすると、理由を出して止まる。

```sh
nix build '.?dir=penguin/nix#klayout-penguin.native'   # macOS と Linux のそれぞれで、同じコミットから
penguin/nix/archive klayout-penguin.tar.xz aarch64-darwin=<macOS の結果> x86_64-linux=<Linux の結果>
```

出来た物は [smoke.py](../package/smoke.py) で確かめる。終了コード 0 と、最後の `PASS package` で合格。

```sh
python3 <klayout-penguin の場所>/share/klayout-penguin/penguin/package/smoke.py <klayout-penguin の場所>/bin/klayout-penguin 結果のフォルダー
```
