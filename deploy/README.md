# VPS に置く手順（Ubuntu・Python 3.12 以上）

コマンドは、特に書いていなければ VPS で実行します。

## 1. bot 用のユーザーを作る

```bash
sudo useradd --system --no-create-home --shell /usr/sbin/nologin calbot
```

## 2. GitHub から取ってくる

```bash
sudo git clone https://github.com/Hydran63a/misskey-calendar-bot.git /opt/misskey-calendar-bot
cd /opt/misskey-calendar-bot
sudo mkdir -p logs database cache
sudo python3 -m venv .venv
sudo .venv/bin/pip install -r requirements.txt
sudo chown calbot:calbot logs database cache
```

## 3. `.env` を作る

`.env` は GitHub に無いので、VPS で作ります。

```bash
sudo install -o calbot -g calbot -m 600 .env.example .env
sudo nano .env
```

サーバー名、カレンダーの URL、トークンを書いて保存します。`ENABLE_POSTING` は、まだ `false` のままにします。

## 4. 投稿せずに確認する

```bash
sudo -u calbot .venv/bin/python main.py check
sudo -u calbot .venv/bin/python main.py run --dry-run
```

## 5. 動かし始める

`.env` の `ENABLE_POSTING` を `true` にしてから：

```bash
sudo cp deploy/calendar-bot.service deploy/calendar-bot.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now calendar-bot.timer
```

## 更新する

```bash
cd /opt/misskey-calendar-bot
sudo git pull
sudo .venv/bin/pip install -r requirements.txt
```

`.env` と送信の記録は、更新しても消えません。`deploy/` の `.service` か `.timer` が変わったときは、手順5のコマンドをもう一度実行します。

## 確認と停止

```bash
systemctl list-timers calendar-bot.timer
sudo journalctl -u calendar-bot.service -n 50
sudo systemctl disable --now calendar-bot.timer
```
