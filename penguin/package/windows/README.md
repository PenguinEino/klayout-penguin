# Windows 10 / 11 x64 の試験版

ZIP 全体を展開し、`KLayout Penguin` フォルダーの **KLayout Penguin.exe** をダブルクリックする。未署名の試験版。インストーラーは使わない。起動する PC に Python、Ruby、MSYS2、Nix、TR-1um の PDK を別に入れる必要はない。

- **File → New Layout** で新しい図を作る。M1 を選んで Box を描けば、保存前から吸着とリアルタイム DRC が働く。**DRC** を押し、結果を置くフォルダーを選ぶと、公式デッキで検査する。
- 既存の図を試すには **File → Open** で `klayout-penguin/penguin/package/examples/INV_X1.gds` を開いて **Attach** を選ぶ。
- `.sch` を読むには Xschem が別に要る。設定はユーザーフォルダーの `.klayout-penguin` に保存する。

## ZIP を作る

[Windows 用ワークフロー](../../../.github/workflows/penguin-windows.yml)と同じ順で作る。以下の Python 3.10 以降、MSYS2、PowerShell 7 はビルド・試験用。ソースを `klayout-penguin` に置き、その親フォルダーから実行する。ビルドには専用の MSYS2 を使い、下の例では `C:\msys64` に置く。ダウンロードにはネットワークが必要。

1. PowerShell で [固定した部品](packages.lock)をハッシュで照合して展開する。

   ```powershell
   python -I klayout-penguin\penguin\package\windows\lock.py --unpack C:\msys64
   ```

2. MSYS2 の UCRT64 シェルで、同じ親フォルダーからビルドする。パスは短くし、ビルド中は空白を避ける。

   ```sh
   PENGUIN_REVISION=package bash klayout-penguin/penguin/package/windows/build.sh build
   bash klayout-penguin/penguin/package/windows/pymod.sh build
   ```

   本体の DLL をキャッシュから復元したときも、2 行目は実行する。起動時に読む `pya` と `klayout.QtCore` を含め、同梱の KLayout と Qt に対応する Python 拡張 14 個と Python ファイルを `build/pymod` に置く。並列数は `JOBS` で指定できる（既定は 3）。

3. PowerShell で新しいフォルダーに梱包する。

   ```powershell
   python -I klayout-penguin\penguin\package\windows\pack.py build C:\msys64 packages
   ```

   出力は `packages\klayout-penguin-*-windows-x64.zip` とその中身。公開ソースでビルドしたときは `--commit` に公開コミットの SHA を渡せる。省略するとバイナリ・同梱ソース・依存関係から求めた識別子を記録する。
   [collect.py](../collect.py) が TR-1um を取得し、[flake.lock](../../nix/flake.lock) のハッシュと照合する。Windows で手元の写しを使う場合は、`--pdk` に同じ版の GitHub の tar.gz を展開せずに渡すのを推奨する。展開したフォルダーは実行ビットやシンボリックリンクが失われ、ハッシュが一致しないことがある。

[pack.py](pack.py) は本体、プラグイン、Python、Ruby から必要な DLL を再帰的に調べる。Windows 標準以外で出所の分からない DLL、ライセンスの本文がない部品、ビルドした人のホームへの参照があれば止まる。libgit2 と libyaml の本文は元の版から取得し、SHA-256 を照合する。部品の一覧とライセンスは ZIP 内の `klayout-penguin/LIBRARIES.md` と `klayout-penguin/LICENSES` に入る。

## ZIP を試す

```powershell
pwsh -File .\klayout-penguin\penguin\package\windows\try.ps1 packages results
```

[try.ps1](try.ps1) は日本語と空白を含む場所に ZIP を展開し、`PATH` を Windows だけにして引数なしで起動する。続いて別のホームで他の Python や PDK の設定を与え、同梱の EXE だけで RubyGems、[未保存の図とサンプルの検査](../README.md)、[子プロセスとファイル操作](../../tests/test_system.py) を試す。最後に `PASS packages` と出れば合格。`results\試験 結果` に `checks.json`、`start.json`、画像、公式デッキの結果、ログが残る。
