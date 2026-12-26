# smarthome

家のエアコンと Meross の照明を操作する Flask API と、その操作画面、Siri 用の Homebridge です。
自宅サーバー `omarchy`（192.168.0.50）で、ユーザー `ruu` の rootless Podman 6 が動かします。

| サービス | 中身 | 待ち受け | 保存データ（volume） |
| --- | --- | --- | --- |
| `smarthome-api` | Flask API と予約 | `127.0.0.1:4567` | `smarthome-data`（予約） |
| `smarthome-homebridge` | HomeKit への橋渡し | 家の LAN の TCP 51826 | `homebridge-data`（ペアリング情報） |
| `smarthome-web` | Caddy。操作画面と API への中継 | `127.0.0.1:8080` | なし |

- サービスの設定（Quadlet）は `deploy/podman/`、操作画面と Caddy の設定は `web/` にあります。
- 外から使えるのは操作画面だけです。Tailscale に入っている端末にだけ見せます。
- `cloudflare/`、`cloudflared/`、`lambda/`、`scripts/deploy-lambda.sh` は停止済み。片付け予定。

## サーバーの準備（最初の1回）

リポジトリは `~/Projects/smarthome` に置きます。Quadlet がこの場所の `web/` を読みます。

1. ログアウト中もサービスが動くようにします。

   ```bash
   sudo loginctl enable-linger ruu
   ```

2. 鍵のファイルを作ります。どちらも値を引用符で囲みません。

   ```bash
   mkdir -p ~/.config/smarthome && chmod 700 ~/.config/smarthome
   touch ~/.config/smarthome/env ~/.config/smarthome/web.env
   chmod 600 ~/.config/smarthome/env ~/.config/smarthome/web.env
   ```

   `~/.config/smarthome/env`（API 用）:

   ```
   MEROSS_EMAIL=...
   MEROSS_PASSWORD=...
   SMARTHOME_TOKEN=...
   ```

   `~/.config/smarthome/web.env`（操作画面用。`http://` やポートは付けない）:

   ```
   SITE_HOST=<Tailscale でのこのサーバーの名前>
   ```

   名前は `tailscale status --json | jq -r '.Self.DNSName | rtrimstr(".")'` で分かります。
   このリポジトリは公開なので、名前をコミットしないでください。

3. Homebridge と Caddy に合言葉だけを渡す podman secret を作ります。

   ```bash
   sed -n 's/^SMARTHOME_TOKEN=//p' ~/.config/smarthome/env | tr -d '\n' \
     | podman secret create smarthome-token -
   ```

   合言葉を変えたときは、`podman secret create --replace smarthome-token -` で作り直してから反映します。

4. 操作画面を Tailscale に出します。

   ```bash
   tailscale serve --bg --http=8080 http://127.0.0.1:8080
   ```

## 反映

変更を `origin/master` に入れてから、手元のこのリポジトリで動かします。

```bash
./scripts/deploy.sh
```

サーバーに SSH で入り、次の順に進みます。

1. 変更や未追跡のファイルが残っていないか、鍵のファイル、`web.env`、podman secret があるかを見る。足りなければ理由を出して止まる
2. `origin/master` を fast-forward だけで取り込む
3. イメージを作り、Caddyfile を検査する。失敗したら、動いているサービスは再起動しない
4. `deploy/podman/` の設定を `~/.config/containers/systemd/` に写し、`daemon-reload` して再起動する
5. `/health` と、操作画面から API につながることを確かめる

`web/` はサーバーのリポジトリを直接見せているので、画面のファイルは手順 2 の時点で新しくなります。

接続先とブランチは `DEPLOY_HOST=user@host DEPLOY_BRANCH=master ./scripts/deploy.sh` のように変えられます。

## よく使うコマンド（サーバーで）

```bash
systemctl --user status 'smarthome-*'
systemctl --user restart smarthome-api
journalctl --user -u smarthome-api -n 100 -f
podman ps
curl http://127.0.0.1:4567/health
```

起動と停止には `podman stop` ではなく `systemctl --user` を使います。

## 操作画面（`web/`）

`http://<SITE_HOST>:8080` で開きます。Caddy が `/api/*` を API に中継し、合言葉を付けます。
ブラウザ側に合言葉はありません。代わりに、次のものを断ります。

- `SITE_HOST` と `localhost` 以外の名前で来たアクセス（404）
- ほかのサイトの画面からの API の操作。`Origin` で見分ける（403）

`web.env` がなければ `smarthome-web` は起動しません。`SITE_HOST` が空なら `localhost` だけで使えます。
`web/public/htmx.min.js` は htmx 2.0.4 です。

## API の認証

`/health` 以外は、`X-Secret-Token` ヘッダーが `SMARTHOME_TOKEN` と同じでなければ `401` を返します。
サーバーに合言葉が設定されていなければ `503` を返します。

## 予約

時刻は日本時間です。予約は `smarthome-data` に残るので、再起動やイメージの作り直しでは消えません。
使える操作は `light_on`、`light_off`、`light_brightness`、`light_temperature`、
`aircon_on`（冷房 26℃）、`aircon_heat24`（暖房 24℃）、`aircon_off` です。

平日の朝 7 時に明るさを 40 にする:

```bash
curl -X POST http://localhost:4567/schedules \
  -H "X-Secret-Token: $SMARTHOME_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"id":"morning-light","action":"light_brightness","value":40,"cron":"0 7 * * mon-fri"}'
```

**曜日は数字ではなく `mon-fri` や `sat,sun` のように名前で書きます。** ここでの数字は 0 が月曜で、
一般的な cron（0 が日曜）と1日ずれます。`1-5` と書くと火曜から土曜になります。

1回だけの予約（時差を書かなければ日本時間）:

```bash
curl -X POST http://localhost:4567/schedules \
  -H "X-Secret-Token: $SMARTHOME_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"action":"aircon_on","run_at":"2027-08-27T18:30:00+09:00"}'
```

一覧と削除:

```bash
curl -H "X-Secret-Token: $SMARTHOME_TOKEN" http://localhost:4567/schedules
curl -X DELETE -H "X-Secret-Token: $SMARTHOME_TOKEN" http://localhost:4567/schedules/morning-light
```

## Siri / HomeKit（Homebridge）

照明（オン・オフ、明るさ）とエアコン（冷房 26℃、暖房 24℃、オフ）を HomeKit に出します。

- プラグインは `homebridge/plugins/homebridge-smarthome-api` です。操作は1件ずつ送り、エアコンのオフは2回送ります。
- 初回の起動で、ブリッジの ID とペアリング番号を `homebridge-data` に作ります。この volume を消すとペアリングのやり直しになります。
- ペアリング番号は `journalctl --user -u smarthome-homebridge` に出ます。ログを人に見せるときは気を付けてください。
- iPhone はサーバーと同じネットワーク（`192.168.0.0/24`）に置き、ファイアウォールで TCP 51826 を通します。
- `HOMEBRIDGE_BIND`（既定は `wlp2s0`）が使われるのは、初回の起動で設定を作るときだけです。
- 表示される状態は HomeKit から最後に送ったものです。ほかから操作した結果は反映されません。

## バックアップ

書き込みの途中を写さないように、止めてから取り出します。ペアリング情報も入るので、人に渡さないでください。

```bash
mkdir -p ~/backup/smarthome && chmod 700 ~/backup/smarthome
systemctl --user stop smarthome-homebridge smarthome-api
podman volume export smarthome-data -o ~/backup/smarthome/smarthome-data-$(date +%F).tar
podman volume export homebridge-data -o ~/backup/smarthome/homebridge-data-$(date +%F).tar
systemctl --user start smarthome-api smarthome-homebridge
```

戻すときは、同じように止めてから `podman volume import smarthome-data <ファイル>` を使います（`homebridge-data` も同じ）。
`podman volume rm` と `podman volume prune --all` は、予約とペアリング情報を消すので使わないでください。

## 開発

```bash
mise run install
mise run test
cd homebridge && npm ci && npm test
```

### API の部品の版を上げる

`requirements.txt` は直接使うものの一覧、`requirements.lock` は間接的に入るものも含めて版を固定した一覧です。
イメージは `requirements.lock` から作ります。このファイルは手で直しません。

```bash
mise run lock              # requirements.txt を変えたとき。ほかの版はなるべく変えない
mise run lock --upgrade    # 全部を新しい版に上げるとき
git diff requirements.lock
podman build -t localhost/smarthome-api:next .
```

手元の Python の版や OS は結果に影響しません。イメージと同じ Python 3.11 以上を対象に、
環境ごとの違いも条件として書き出します。`Dockerfile` の Python を変えるときは、`mise.toml` の `--python-version` も合わせます。
