# KLayout Penguin

[English](README.md) | 日本語

> [!NOTE]
> いま対応している PDK は OpenSUSI の TR-1um だけです。
>
> OpenSUSI TR-1um is the only supported PDK for now.

KLayout 0.30.13 をもとにした、IC のレイアウトを描くための非公式の改変版です。設計規則を調べながらの作図、Xschem の回路図からの素子配置、PDK 公式の DRC / LVS 実行ができます。

![回路図からの配置、作図中の DRC、吸着とビア、DRC / LVS の結果表示](penguin/docs/images/readme/hero.gif)

記事: [KLayoutの不満点を全部なくしてみた](https://qiita.com/Penguin-Buritin/items/6cd4a4203050ac6507d6)

## 機能

### 最小間隔で止まる
違反になる場所には描けません。

![描いている線が別の配線の手前、最小間隔の位置で止まる様子](penguin/docs/images/readme/stop.gif)

### 最小間隔やそろう位置に吸い付く
![大ざっぱに動かしても最小間隔や周りの図形にそろう位置に吸い付く様子](penguin/docs/images/readme/snap.gif)

### 規則に沿って斜め45°に曲がる
![規則で決まる角に沿って斜め45°に曲がる様子](penguin/docs/images/readme/corner.gif)

### V キーでビアを置いて上の層へ移る
![描いている途中に V キーでビアを置き、上の層へ移る様子](penguin/docs/images/readme/via.gif)

### 違反した場所を赤い枠で示す
動かす・消すなどの編集は止めず、「…」を押すと何が違反か分かります。

![近すぎる位置へ動かした後に赤い枠が出て、「…」で違反内容を見る様子](penguin/docs/images/readme/mark.gif)

### 回路図から素子を置く
![回路図を開いて素子を順に置き、つなぐ相手への線がついてくる様子](penguin/docs/images/readme/place.gif)

### 隣り合う MOS の拡散を共有する
![隣り合う MOS の拡散を重ねて共有する様子](penguin/docs/images/readme/share.gif)

### 回路図の変更を Update で反映する
![回路図を変えて Update を押し、違いを一覧から選んで反映する様子](penguin/docs/images/readme/update.gif)

### 公式の DRC / LVS を実行する
![公式の DRC / LVS を実行し、一覧から違反の場所へ飛ぶ様子](penguin/docs/images/readme/check.gif)

## 入れ方

### Windows 10 / 11 x64（試験版）

1. [ビルド手順](penguin/package/windows/README.md)に沿って ZIP を作り、全体を展開します。試験版は未署名です。
2. 展開したフォルダーの **KLayout Penguin.exe** をダブルクリックします。Python、Ruby、TR-1um の PDK は同梱しています。
3. **File → New Layout** で新しい図を作ると、保存する前から吸着と DRC が使えます。`.sch` の回路図を読むときだけ、別途 Xschem が必要です。

### macOS と Linux

1. 最初の 1 回だけ、[PenguinEino/eda](https://github.com/PenguinEino/eda) の「インストール」のとおりに Nix を入れます。キャッシュの設定を飛ばすと KLayout のビルドが始まり、長くかかります。
2. 次のコマンドで起動します。

```sh
nix run github:PenguinEino/eda#klayout-penguin
```

- Xschem なども使うときは `nix develop github:PenguinEino/eda` に入り、`klayout-penguin` を打ちます。
- その中で `klayout-penguin-examples 新しいフォルダ` を実行すると、練習用の回路図を用意できます。
- 初めて起動すると、追加した機能を試せる案内が出ます。後から開くときは Assist ▾ の「機能案内を開く」を選びます。

## 対応

- PDK: いまは OpenSUSI の TR-1um だけです。
- OS: macOS 14 以降（Apple Silicon）、Linux（x86_64）。Windows 10 / 11 x64 は試験版です。Intel の Mac、ARM の Linux には対応していません。

## 今の状態

開発の途中で、試験の多くは合成したマウス操作で行っています。不具合はこのリポジトリの Issues に報告してください。KLayout の作者には送らないでください。

## ビルド

ビルドの仕方は [CONTRIBUTING.md](CONTRIBUTING.md) を参照してください。

## 作った人

- [PenguinEino](https://github.com/PenguinEino)
- [teacat1005](https://github.com/teacat1005)

## ライセンスと元のプロジェクト

ライセンスは GPL-3.0-or-later（[LICENSE](LICENSE)）で、保証はありません。PDK は Apache-2.0 です。あわせて [THIRD_PARTY.md](THIRD_PARTY.md) も参照してください。

KLayout 0.30.13 をもとにした非公式の改変版で、[KLayout](https://www.klayout.org) の公式の版ではありません。
