# Deploying Imposter

Target: a small Linux VPS (Hetzner CX11 €5/mo, Oracle Cloud ARM free tier, or similar).

## One-time setup

```bash
# On the VPS
sudo useradd -r -s /bin/false imposter
sudo mkdir -p /opt/imposter /var/lib/imposter /etc/imposter
sudo chown imposter:imposter /var/lib/imposter
```

Clone the repo into `/opt/imposter` and set up the venv:

```bash
sudo -u imposter git clone https://github.com/YOUR/imposter.git /opt/imposter
cd /opt/imposter
sudo -u imposter python3.12 -m venv .venv
sudo -u imposter .venv/bin/pip install -r requirements.txt
sudo -u imposter .venv/bin/pip install -e .
```

Create `/etc/imposter/env`:

```
TELEGRAM_TOKEN=123456:ABC...
ANTHROPIC_API_KEY=sk-ant-...
BOT_USERNAME=your_imposter_bot
DB_PATH=/var/lib/imposter/imposter.db
```

Install and start the service:

```bash
sudo cp deploy/imposter.service /etc/systemd/system/imposter.service
sudo systemctl daemon-reload
sudo systemctl enable --now imposter
sudo journalctl -u imposter -f
```

## Updates

```bash
cd /opt/imposter
sudo -u imposter git pull
sudo systemctl restart imposter
```

## Backups

Add to root's crontab:

```
0 3 * * * sqlite3 /var/lib/imposter/imposter.db ".backup /var/lib/imposter/imposter.db.bak"
```
