---
title: Harvest
emoji: 🌾
colorFrom: green
colorTo: blue
sdk: docker
app_port: 8080
pinned: false
---

# harvest — QA-стенд для чужих EVM-тестнетов (веб-панель + Telegram-бот)

Веб-панель + Telegram-бот для управления фермером тестнет-сетей (EVM).
Автор: [@ssrjkk_bot](https://t.me/ssrjkk_bot).

## Secrets (Settings → Variables and secrets)

Задайте в Space (значения — ваши, не коммитьте):

| Name | Обязательно | Значение |
|---|---|---|
| `HARVEST_DB_MASTER_KEY` | да | Существующий ключ БД, 64 hex; не пароль веб-входа |
| `PORTAL_PASSWORD_HASH` | опц. | Verifier отдельного пароля; см. README проекта |
| `PORTAL_SECRET` | да | произвольная строка ≥16 символов (подпись сессий) |
| `PORTAL_DB` | да | DSN PostgreSQL: `postgres://user:pass@host:5432/db` (диск HF эфемерный — SQLite не сохранится) |
| `TELEGRAM_BOT_TOKEN` | опц. | токен от @BotFather (включает бота) |
| `TELEGRAM_ALLOW_IDS` | опц. | ваш Telegram user_id (default-deny) |
| `PORTAL_FARM_CONFIG` | опц. | `/app/config_vibevibe.yaml` (по умолчанию) |

`PORTAL_HOST=0.0.0.0`, `PORTAL_PORT=8080` уже заданы в Dockerfile.

Для публичного Space оставляйте секретный экспорт отключённым и не включайте
`PORTAL_OPEN_ACCESS`. При миграции не меняйте ключ существующей БД.

## Заметки

- Бесплатный CPU Space засыпает после ~48 ч без запросов; штатного
  keepalive-воркфлоу в репозитории нет — пингуйте `/healthz` внешним
  кроном/UptimeRobot, чтобы держать его активным.
- Диск эфемерный: при перезапуске контейнера всё, кроме git, теряется — поэтому БД внешняя (PostgreSQL).
- Первый запрос после простоя может занять 30–60 с (пробуждение).
