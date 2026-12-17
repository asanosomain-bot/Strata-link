# Strata Link

Control your home [Strata](https://github.com/Niko1221/Strata) instance from your phone, from anywhere.

PC companion (Python stdlib only, no dependencies) + installable mobile web app,
connected over [Tailscale](https://tailscale.com). No port forwarding, and
Strata's own API key never leaves the PC.

**Quick start:** install Tailscale on PC and phone (same account) -> run
`pc/StrataLinkを起動.bat` on the PC -> open the printed `http://100.x.x.x:18501/`
in Chrome on Android -> enter the 6-digit pairing code -> menu -> "Install app".

Features: streaming chat with history, status/model display, load/unload,
temperature & max-tokens controls, tok/s display. MIT licensed.
See SECURITY.md before exposing anything. Japanese guide below.

---

スマホから、どこからでも家のStrataをいじるための道具。
PC側ソフト＋Android側アプリ（ホーム画面にインストールするタイプ）。

## 仕組み

```
Androidアプリ ──Tailscale（暗号化VPN）──> PCのStrata Link ──> Strata (127.0.0.1:18500)
```

- ルーターのポート開放は一切しない。外の世界にStrataを晒さない。
- Strata自体のAPIキーはPCの外に出ない。スマホはペアリングコードで認証する。

## 入れ方（これだけ）

### PC（家のWindows）
1. [Tailscale](https://tailscale.com/download/windows) を入れてログインする。
2. このフォルダの `pc` をPCの好きな場所に置く（Python 3.10以上が必要）。
3. `StrataLinkを起動.bat` をダブルクリック。
   - 黒い画面に「ペアリングコード」とURL（`http://100.x.x.x:18501/`）が出る。
   - Windowsファイアウォールに聞かれたら「許可」する。

### Android
1. Playストアで **Tailscale** アプリを入れて、PCと同じアカウントでログイン、VPNをON。
2. ChromeでPC画面に出た `http://100.x.x.x:18501/` を開く。
3. 6桁のペアリングコードを入れる。
4. Chromeのメニュー（︙）→「アプリをインストール」または「ホーム画面に追加」。
   - これで普通のアプリみたいにアイコンから全画面で開く。

## できること（v0.1）

- チャット（ストリーミング表示、履歴つき）
- 稼働状態・モデル名の表示
- モデルの読込／解放
- 温度・最大tokenの変更
- 生成速度（tok/s、全体込み）の表示

## 安全まわり

- ペアリングコードを間違えると1秒待たされる（総当たり対策）。
- 認証トークンはPC側 `strata-link-config.json` にだけある。このファイルを人に渡さない。
- コードを変えたい時はそのファイルを消して再起動（新しいコードとトークンが発行され、スマホは再ペアリングになる）。
- **ポート開放・ngrok等の公開トンネルは使わないこと。** Tailscale経由だけが正路。

## 困ったら

- 「PCに届かない」→ PCとスマホ両方でTailscaleがONか、PCがスリープしていないか確認。
- 「Strata停止中」→ PCでStrata本体が起動しているか確認。
- 「接続OK・未読込」→ アプリの「モデル読込」を押す（数十秒かかる）。

## v0.2

- **QR pairing**: starting the PC side opens a QR page; scan it with the phone
  camera and you are connected. The QR is one-time (rotates after use).
- **Strata UI as-is**: the "Strata画面そのまま" button reverse-proxies
  Strata's own web UI/API through the authenticated link.
- **Long output**: default max tokens 8192 (up to 131072), auto-continues
  when generation hits the length limit, code blocks render with a copy
  button, text/code files can be attached, history persists on the phone.
- QR generation uses the bundled [segno](https://github.com/heuer/segno)
  library (BSD license, see `pc/segno/LICENSE`).

## v0.3

- **Quiet tray app**: the exe opens no console and no browser window; it
  lives in the task tray (right-click -> QRコードを表示 / 終了).
- **Strata UI by default**: after pairing, the phone lands directly on
  Strata's own UI (desktop app host on port 8791, re-checked periodically
  so a late-starting Strata still takes over). The lightweight Link UI
  remains at `/link` as a fallback.
- **Self-update**: on startup the exe checks the latest GitHub release and,
  if newer, downloads, swaps itself and restarts. Disable with
  `STRATA_LINK_NO_UPDATE=1` or `--no-update`.
