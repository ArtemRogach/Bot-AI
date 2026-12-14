# Разворачивание Bot-AI на VPS (Docker)

## 1. Подготовка VPS (Ubuntu 22.04/24.04)
```bash
sudo apt update && sudo apt install -y git ca-certificates curl
curl -fsSL https://get.docker.com | sh
sudo usermod -aG docker $USER   # перелогиниться
```

## 2. Код и секреты
```bash
sudo mkdir -p /opt/Bot-AI && sudo chown $USER /opt/Bot-AI
git clone https://github.com/ArtemRogach/Bot-AI.git /opt/Bot-AI
cd /opt/Bot-AI
cp .env.example .env && chmod 600 .env
nano .env   # DISCORD_BOT_TOKEN, DASHSCOPE_API_KEY, DISCORD_WEBHOOK_URL, API_TOKEN=<strong>
```
Секреты только в `.env` (не в образе). `ENABLE_VESTING=false` (браузер в контейнере не нужен).

## 3. Сборка и первый запуск
```bash
docker compose build
docker compose run --rm bot python -m bot.data_sync.sync_mapping   # первичный маппинг
docker compose up -d
docker compose ps
docker compose logs -f --tail=100
```

## 4. Cron (хост) — синк/гигиена/бэкап
```cron
0 3 * * *  cd /opt/Bot-AI && docker compose run --rm bot python -m bot.data_sync.sync_mapping >> /opt/Bot-AI/cron_sync.log 2>&1
30 3 * * * cd /opt/Bot-AI && docker compose run --rm bot python scripts/prune_data.py        >> /opt/Bot-AI/cron_prune.log 2>&1
0 4 * * *  cd /opt/Bot-AI && docker compose run --rm bot python scripts/backup_db.py        >> /opt/Bot-AI/cron_backup.log 2>&1
```
(установить: `crontab -e`)

## 5. Безопасность и доступ
- API слушает **127.0.0.1:8000** внутри VPS (compose ports `127.0.0.1:8000:8000`) — наружу не торчит.
  Доступ с вашей машины: `ssh -L 8000:127.0.0.1:8000 user@vps`, затем http://127.0.0.1:8000.
- Firewall: `sudo ufw allow OpenSSH && sudo ufw enable` (80/443 откроете позже под reverse-proxy+TLS для Android).
- Контейнеры под non-root (`user app`), логи с лимитом (10m x3), restart=unless-stopped.
- Для Android позже: reverse-proxy (Caddy/nginx) + TLS + bearer API_TOKEN.

## 6. Бэкапы и обновление
- `scripts/backup_db.py` делает онлайн-бэкап SQLite в volume `bot-data/backups` (keep 7).
  Offsite-копия по желанию: `docker run --rm -v bot-ai_bot-data:/d alpine tar czf - /d/backups > backup.tgz`.
- Обновление: `git pull && docker compose build && docker compose up -d` (volumes сохраняются).

## 7. Мониторинг
- `docker compose ps` / `logs -f`; `prune_data.py` печатает % диска (warning >80%).
- Ресурсы (опционально для малого VPS): в compose `mem_limit: 512m` (scanner/bot), `256m` (api).