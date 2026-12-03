# CloverDesk

hakchi で改造したファミコンミニ（NES Classic Mini）を Mac から管理するためのアプリ。
Windows 専用の hakchi2 CE の代わりに、Mac のブラウザで使う。http://localhost:8790

## できること（v0.1）

- **ゲーム**（hakchi の USB メモリを Mac に差して使う）
  - 一覧（フォルダ別・機種別）、タイトル・人数・発売日・メーカーの編集、フォルダ移動、画像変更
  - ROM のドラッグ＆ドロップ追加（.nes .sfc .smc .gb .gbc .gba、.7z 圧縮も可）。メニュー用 .desktop と画像を自動生成
  - 削除（先に Mac の `~/CloverDesk-backup/removed_from_usb` へ退避してから消す）
- **本体**（FEL モードで Mac につなぐ）
  - hakchi を RAM だけで起動して接続（内蔵メモリは書き換えない）
  - ファームウェア、カーネル（純正判定つき）、hakchi バージョン、空き容量、RetroArch コア、改造パック、セーブ数
  - 本体内のゲーム一覧、通常起動に戻す
- **バックアップ**（読み取りのみ）: カーネル、セーブデータ（tar）、保存領域 nandc まるごと

本体への書き込み（hakchi のインストール・更新・アンインストール、カーネル書き換え）はまだ入れていない。

## 起動

`起動.command` をダブルクリック（停止は `停止.command`）。

依存: macOS 付属の `/usr/bin/python3` に `pip3 install --user pyusb libusb-package`。

### bin/ の用意（リポジトリには入っていません）

本体を RAM 起動する機能には次の 5 つが必要です。ライセンスと出どころをはっきりさせるため、このリポジトリには同梱していません。

| ファイル | 入手先 |
|---|---|
| `sunxi-fel`, `libusb-1.0.0.dylib` | [linux-sunxi/sunxi-tools](https://github.com/linux-sunxi/sunxi-tools) を Mac でビルド（GPL-2.0） |
| `fes1.bin`, `uboot.bin` | TeamShinkansen の hakchi 配布物から（hakchi2 CE が本体の RAM 起動に使うものと同じ） |
| `kernel.img` | hakchi v1.0.4 の `boot.img` を下の「しくみ」のとおり改変したもの |

ゲーム管理（USB メモリ）とバックアップの閲覧だけなら bin/ は不要です。ROM は同梱しません。自分で吸い出した・正規に入手したものだけを使ってください。

## しくみ

- FEL: `bin/sunxi-fel`（linux-sunxi/sunxi-tools をビルド）。`fes1.bin` で DRAM 初期化 → `kernel.img` を 0x47400000、`uboot.bin` を 0x47000000 に置いて実行
- `kernel.img` は hakchi v1.0.4 の boot.img を Mac 用に改変したもの: ramdisk の clovershell 無効化行を外し、cmdline を `hakchi-clovershell` に（macOS は RNDIS 非対応のため）
- 通信は clovershell プロトコル（pyusb）。`device.py`
- 依存: `/usr/bin/python3` + `pyusb` + `libusb_package`

hakchi / hakchi2 CE（TeamShinkansen, GPL-3.0）と sunxi-tools（GPL-2.0）を利用しています。純正カーネルの判定表は hakchi2 CE の `Shared.cs` から取っているため、このリポジトリは GPL-3.0 です（`LICENSE`）。
