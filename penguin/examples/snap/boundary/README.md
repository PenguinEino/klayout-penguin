# TR-1um の境界を公式 DRC と照合する

[Penguin のビルド](../../../README.md)後、リポジトリ直下で実行する。

```sh
bash penguin/examples/snap/boundary/run.sh
```

画面を開かず、毎回新しい `build-penguin/snap-boundary.*` に保存する。各 GDS を再読込して寸法と物理入力を確認し、局所検査と Nix 版 KLayout の無改変 DRC を照合する。Qt 操作、LVS、実機性能は対象外。

- 新旧の WN 2 個で WN.S1（4 µm）と WN.S7（12 µm）を検査する。AR・AC を含まないため両方が適用される。旧配置の初期間隔 10 µm は既に WN.S7 違反で、変更なしでは差分が空になる。新配置の初期間隔は 18 µm。旧配置で WN.W1（幅 8 µm）も確認する。
- WN 内の AP.WN（余白 7 µm）と AN.WN（5 µm）、幅 2 µm の M1 初区間の M1.S1（間隔 1.4 µm）も含め、各境界とその前後 50 nm、計 26 条件を試す。M1 の間隔不足では公式側の ER0045 も別件として照合する。

`summary.tsv` は寸法を nm で示す。`initial` は変更前、`local_full` は再読込後、`local_delta` は差分、`path_preview` は M1 の追加候補、`stock_drc` は公式マーカー全件。規則名と件数が期待と異なる場合は終了コードが 0 以外になる。各条件の `input.gds`、`drc.lyrdb`、`drc.log`、`result.json` を確認できる。保存済みの結果は `python3 penguin/examples/snap/boundary/summary.py <出力ディレクトリ>` で再照合できる。
