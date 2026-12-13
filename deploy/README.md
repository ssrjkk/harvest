# Deploy harvest Portal (Linux VPS / Docker)

Портал = веб-дашборд + API + Telegram-бот (aiogram, long-polling) + Mini App.

## 0. Подготовка сервера (с чистого VPS)

```bash
# 1. Обновить систему
apt update && apt upgrade -y

# 2. Docker Engine (официальный репозиторий)
curl -fsSL https://get.docker.com | sh
systemctl enable --now docker

# 3. Docker Compose (plugin идёт вместе с get.docker; проверить)
docker compose version

# 4. Файрвол: SSH + ничего лишнего. Порт 8080 НЕ открываем наружу —
#    доступ к дашборду через SSH-tunnel или Caddy позже.
ufw allow OpenSSH
ufw enable
ufw status            # 22 разрешён, всё остальное закрыто

# 5. Swap (рекомендую для VPS до 4GB RAM): 2GB
fallocate -l 2G /swapfile && chmod 600 /swapfile
mkswap /swapfile && swapon /swapfile
echo '/swapfile none swap sw 0 0' >> /etc/fstab

# 6. Резервный каталог для бэкапов
mkdir -p /root/backups
```

Деплой кода: репозиторий приватный — проще не `git clone`, а rsync с твоей машины:

```bash
# локально (Windows: убедись, что rsync есть или используй WinSCP для папки deploy)
rsync -avz --exclude='.git' deploy/ user@server:/opt/harvest/deploy/
rsync -avz --exclude='.git' core/ portal/ abi/ requirements.txt \
  requirements-portal.txt config_*.yaml config.example.yaml user@server:/opt/harvest/
# либо один каталог: rsync -avz --exclude='.git' --exclude='tests' ./ user@server:/opt/harvest/
```

Дальше — раздел 1 (секреты и запуск), но с абсолютным путём:

```bash
cd /opt/harvest/deploy
cp .env.example .env   # заполнить, см. ниже
docker compose up -d --build
```

## 1. Быстрый старт (на сервере)

```bash
# 1. Скопировать проект на сервер (rsync, см. раздел 0; или git clone)
# 2. Создайте deploy/.env из .env.example (не заменяйте существующий файл).
#    Для существующей БД сохраните прежний ключ шифрования в HARVEST_DB_MASTER_KEY.
#    Для НОВОЙ БД допустима генерация нового ключа:
#        python3 -c "import secrets; print(secrets.token_hex(32))"
#    PORTAL_PASSWORD_HASH — verifier отдельного пароля; см. инструкции ниже.
#    PORTAL_ALLOW_SECRET_EXPORT=0 и PORTAL_ALLOW_TELEGRAM_SECRET_EXPORT=0.
#    Веб-экспорт требует PORTAL_PASSWORD_HASH и повторного ввода пароля.

# 3. Локальный запуск (только SSH-tunnel; публичный HTTPS — см. раздел 4)
cd /opt/harvest/deploy
docker compose up -d --build
docker compose ps            # статус
docker compose logs -f       # логи
```

Пароль портала не должен совпадать с ключом БД. Создайте verifier на машине
с установленными зависимостями портала:

```bash
python -c "from getpass import getpass; from portal.auth import make_password_hash; print(make_password_hash(getpass('Portal password: ')))"
```

Сохраните результат целиком в `PORTAL_PASSWORD_HASH` (в Compose .env — в
одинарных кавычках). Для локального HTTP через SSH-туннель парольный вход
требует явного `PORTAL_ALLOW_PASSWORD_HTTP=1`; на публичном стенде оставьте 0
и используйте HTTPS. Старый `FARMER_MASTER_KEY` оставляйте только до миграции.

Проверка:
```bash
curl http://127.0.0.1:8080/healthz   # -> {"status": "ok", "ready": true}
```
Доступ к дашборду с локальной машины — SSH-tunnel:
```bash
ssh -L 8080:127.0.0.1:8080 user@host   # затем открой http://localhost:8080
```

Для **публичного доступа** перейдите сразу к разделу 4 (домен + Caddy + HTTPS).

## 2. Telegram-бот

Токен и ваш user_id — в `deploy/.env` (заполните своими значениями, не коммитьте!):
```bash
# deploy/.env
TELEGRAM_BOT_TOKEN=<свой токен от @BotFather>
TELEGRAM_ALLOW_IDS=<ваш числовой user_id>   # default-deny: бот отвечает только вам
```
После `docker compose up -d --build` бот поднимется автоматически.

Бот работает на long-polling и НЕ требует публичного URL. Команды: `/start`, `/help`,
`/doctor`, `/history`, `/status` (развёрнутый статус), `/monitor` (живой мониторинг
с алертами). `/export` отключён по умолчанию и доступен только владельцу
из allowlist при явном разрешении. Остальные действия (`/stats`, `/stop`, `/pause`,
`/resume`, `/links`, сеть, страница, мониторинг, экспорт) — inline-кнопки под
сообщениями бота.

Сторожевой монитор шлёт push при проблемах: «сеть деградировала», «ферма стоит»,
«всплеск ошибок», «ферма остановилась» (+ восстановление). Настройки:
`PORTAL_WATCH_INTERVAL_S` (по умолчанию 300 c) и `PORTAL_HEARTBEAT_HOURS`
(периодический «пульс», 0 = выкл) в `deploy/.env`.

## 3. Переключение сети фермера

Сменить `FARM_CONFIG` в `deploy/.env` (docker-compose.yml читает его через `PORTAL_FARM_CONFIG`):
- `config_vibevibe.yaml` — vibe/vibe (Robinhood testnet), **по умолчанию**
- `config_robinhood.yaml` — Robinhood Testnet (46630)
- `config_flop.yaml` — Flop Labs
- `config_arc.yaml` — Arc
- `config.simple.yaml` — только трансферы, отдельная БД

```bash
# deploy/.env
FARM_CONFIG=/app/config_robinhood.yaml
docker compose up -d --build
```

> Не удаляйте volume при переключении сети: в нём могут находиться БД,
> ключи и сессии. Сделайте проверенную резервную копию данных и ключей;
> переключайте сеть через портал или используйте отдельную БД для новой сети.
> Изменение FARM_CONFIG само по себе не гарантирует смену PORTAL_DB.

## 4. Публичный веб + HTTPS (Caddy)

Сначала заполните собственный `deploy/.env` по разделу 1. Не используйте
общий пароль и ключ БД. Затем настройте **домен**:

1. На DNS создайте A-запись `ваш-домен` → IP сервера (порты 80/443 открыты в firewall).
2. В `deploy/caddy/Caddyfile` замените `your-domain.com` на реальный домен.
3. В `deploy/.env` замените `PORTAL_BASE_URL=https://harvest.example.com` на ваш домен.
4. Запуск с Caddy:

```bash
cd /opt/harvest/deploy
docker compose -f docker-compose.yml -f docker-compose.caddy.yml up -d --build
```

Caddy автоматически выпустит LetsEncrypt-сертификат и проксирует HTTPS на портал.
В `.env` установите `PORTAL_ALLOW_PASSWORD_HTTP=0` и `PORTAL_TRUST_PROXY=1`
(пароль только по HTTPS, cookies secure, корректное определение HTTPS за прокси).

Проверка:
```bash
curl https://ваш-домен/healthz          # {"status":"ok","ready":true}
# открыть https://ваш-домен  → вход отдельным паролем портала
```

Mini App (дашборд в Telegram) открывается по `PORTAL_BASE_URL` — после деплоя
кнопка «Открыть Mini App» в боте заработает сразу.

## 4.5. Бесплатно без карты — Hugging Face Spaces (Docker)

Портал слушает **8080**. HF Space даёт публичный HTTPS без карты. Файлы для HF —
в [`huggingface/`](huggingface/): `README.md` (карточка Space) и `deploy.ps1`.

1. huggingface.co → **New Space** → SDK **Docker (Blank)**, CPU basic (free), Public.
2. Клонировать Space и залить код:
   ```powershell
   git clone https://huggingface.co/spaces/ВАШ_НИК/harvest C:\hf-harvest
   powershell -ExecutionPolicy Bypass -File deploy\huggingface\deploy.ps1 -SpaceDir C:\hf-harvest
   ```
   (пароль при push — write-токен: Settings → Access Tokens → Write)
3. **Settings → Variables and secrets** (имена читает код):
   - `HARVEST_DB_MASTER_KEY` — существующий 64-hex ключ БД;
   - `PORTAL_PASSWORD_HASH` — verifier отдельного пароля (если нужен веб-вход);
   - `PORTAL_SECRET` — ≥16 символов;
   - `PORTAL_DB` — DSN внешней PostgreSQL (`postgres://user:pass@host:5432/db`),
     т.к. диск Space **эфемерный** — SQLite не сохранится;
   - `TELEGRAM_BOT_TOKEN` + `TELEGRAM_ALLOW_IDS` — чтобы включить бота;
   - `PORTAL_BASE_URL` — `https://ВАШ_НИК-harvest.hf.space` (для Mini App).
4. Открыть `https://ВАШ_НИК-harvest.hf.space` (HTTPS уже есть).

**Держать активным:** Space засыпает после ~48 ч без запросов. Штатного
keepalive-воркфлоу в репозитории нет — для пинга `/healthz` раз в несколько
часов используйте внешний cron/UptimeRobot. Первый запрос после сна — 30–60 с.

> Кошельки: HF-контейнер их не генерирует. Создайте их локально в ту же
> PostgreSQL (запустите портал с тем же `PORTAL_DB`) или через `auto.py`.

## 4.6. Игровой хостинг — Waifly/Pterodactyl (Python egg)

Точка входа — [`waifly_main.py`](../waifly_main.py): читает порт из `PORT` /
`SERVER_PORT`, поднимает портал (веб + бот) на `0.0.0.0`, `.env` рядом со
скриптом подхватывается автоматически (панель env-файлы не экспортирует).

1. В даше Waifly: **Create Server** → имя `harvest`, Egg **Python 3.12**,
   слоты по вкусу (хватает 1: 300 MB / 30% / 1 GB), локация любая.
2. В панели сервера (**Startup**): `STARTUP_CMD` = `pip install -r requirements.txt -r requirements-portal.txt`,
   `SECOND_CMD` = `python -u waifly_main.py >boot.log 2>&1` (лог — в `boot.log`,
   читается через Files; без редиректа причину падения не видно).
3. Залейте файлы: `core/`, `portal/`, `abi/`, `cli/`, `*.py` в корне,
   `config_*.yaml`, `requirements*.txt`, `waifly_main.py` + `.env`:
   `HARVEST_DB_MASTER_KEY` (сохраните прежний ключ БД), `PORTAL_PASSWORD_HASH`
   (если нужен парольный вход), `PORTAL_SECRET`, `TELEGRAM_BOT_TOKEN`,
   `TELEGRAM_ALLOW_IDS`. Остальное (`PORTAL_DB`, `PORTAL_FARM_CONFIG`)
   уже забито по умолчанию (`farming_state.db`, `config_vibevibe.yaml`).
4. **Power → Start.** Проверка: сервер `running`, в корне появляются
   `farming_state.db` и `portal_secret.key`, бот отвечает на `/doctor`.
5. Ограничения панели: внешнего HTTP-порта нет (портал слушает игровой
   порт; Mini App без HTTPS-домена не взлетит), расписаний с экшенами
   через API нет, SFTP — по паролю панели. Бэкап БД: скачать
   `farming_state.db` через Files, хранить резервную копию ключа `HARVEST_DB_MASTER_KEY` отдельно.

## 5. Обновление

```bash
cd harvest && git pull
cd deploy && docker compose up -d --build
```

Для приватного репозитория (без токена на сервере) — rsync:

```bash
rsync -avz --delete --exclude='.git' --exclude='data' ./ user@server:/opt/harvest/
ssh user@server 'cd /opt/harvest/deploy && docker compose up -d --build'
```

Данные в volume `harvest_portal-data` не трогаются (в образе `/app/data` пустой,
volume подмонтирован поверх) — обновление безопасно.

## Операционные заметки

- `restart: unless-stopped` + healthcheck (`/healthz`) — контейнер самовосстанавливается.
- Данные (БД, `state.json`, `master.key`, логи, secret-файлы) — в volume `harvest_portal-data`.
- Бэкап: `docker run --rm -v harvest_portal-data:/data -v $PWD:/backup alpine tar czf /backup/portal-data-$(date +%F).tgz -C /data .`
- Логи в контейнере: `/app/data/logs/`.
- Кран `fake-useragent` один раз качает базу UA из интернета; для офлайн-серверов
  возможна задержка первого HTTP-ответа крана — это норм, крадущийся ретраит.