# harvest v2.4.1

> **Языки:** [English](README.md) · [Русский](README.ru.md)

**Автор:** [ssrjkk](https://t.me/ssrjkk_bot) · © 2026 ssrjkk

harvest — QA-стенд для чужих EVM-тестнетов: поднимает флот кошельков
с поведенческими персонами, гоняет чейн транзакциями по сценариям
(smoke/load/soak/chaos) и показывает здоровье сети и отчёт прогона.
Есть веб-портал и Telegram-бот, чтобы не держать всё в консоли.

Только тестовые сети. Проект не обещает дроп, поинты или прибыль: тестнет
может закрыться, правила могут поменяться, активность могут не засчитать.
Это песочница для практики, а не способ заработать.

Python 3.12 · Windows/PowerShell (первичная цель — exe-дистрибутив через
PyInstaller) · [полная документация](DOCUMENTATION.md)

## Сайт

Сайт проекта: **[ssrjkk.github.io/harvest](https://ssrjkk.github.io/harvest/)** —
четыре страницы: «Главная» (зачем всё это, сети, спокойный быстрый старт),
«Поле» (метрики из `state.json`, PnL последнего прогона, кран, бот),
«Демо» (режимы «Новичок» — мастер за три шага, и «Про» — конструктор
конфига и команд, генератор кошельков, симулятор фарма, проверка конфига,
справочник параметров), «Доки» (архитектура, портал, безопасность, проверки,
лицензия). Темы Paper/Ink/Moss, языки RU/EN.

## Screenshots

| Хиро | Поле |
|---|---|
| ![harvest — главная](docs/screenshots/shot-hero.png) | ![harvest — поле фермы](docs/screenshots/shot-live.png) |

| Мастер новичка | Про-справочник |
|---|---|
| ![harvest — мастер за 3 шага](docs/screenshots/shot-wizard.png) | ![harvest — справочник параметров](docs/screenshots/shot-pro.png) |

Метрики поля публикует `python publish_dash.py` с машины фермы в
каталог `docs/` ветки `main`. При конфликте публикация останавливается до следующего запуска. Вместе со `state.json` публикуется шифрованный
`wallets.enc.json` (AES-256-GCM, ключ `WALLETS_KEY` только в env) —
облачный BotForge-бот читает кошельки оттуда без нового провайдера.
В `state.json` попадают и **агрегаты PnL последнего прогона** (успешных
действий, Δ баланса по фарму и крану, причины отказов) — только счётчики,
без адресов кошельков; детальный отчёт с разбивкой по кошелькам и ссылками
на эксплорер ферма пишет локально в `pnl_report.html`.
Проверка сайта одной командой: `python tools/verify_site.py`,
скриншоты: `python tools/shoot_site.py`, матрица адаптивности (375/768/1440 ×
3 темы × 2 языка, горизонтальный скролл, бургер, ошибки JS):
`python tools/shoot_site.py --matrix` — тот же прогон гоняет CI.

## Быстрый старт

```powershell
pip install -r requirements.txt
python main.py                 # интерактивное меню (сеть → фарм)
python auto.py --wallets 3     # авто-режим: 3 кошелька, бесконечно (--cycles 5 — 5 циклов)
python auto.py --doctor        # самодиагностика
```

### Сети (тестнеты)

| Сеть | Конфиг | chain_id | Валюта |
|---|---|---|---|
| Robinhood Chain | [config_robinhood.yaml](config_robinhood.yaml) | 46630 | ETH |
| Flop Labs | [config_flop.yaml](config_flop.yaml) | 99999 (заглушка) | FLOP |
| Arc (Minara.Fun) | [config_arc.yaml](config_arc.yaml) | 5042002 | ARC |
| vibe/vibe (Robinhood testnet) | [config_vibevibe.yaml](config_vibevibe.yaml) | 46630 | ETH |

Пресет «только трансферы» для пачного фарма без контрактных адресов —
[config.simple.yaml](config.simple.yaml) (одна сеть Robinhood, отдельная БД
`farming_simple.db`, `gas_limit: 21000`):

```powershell
python auto.py --config config.simple.yaml --wallets 200 --cycles 2
```

vibe/vibe — permissionless token launchpad на Robinhood Chain testnet.
Контракты верифицированы в Blockscout, ABI — в `abi/vibevibe.json`
(VibePassMarket, VibeLoungeRegistry, VibeShop, VibeItems, VibeFuelStaking,
VibeFuelRewards). Реализован EIP-712 флоу `buy`/`sell` на VibePassMarket
(подпись TradeIntent ключом `tradeSigner` из `vibevibe.signer_key` / env
`FARMER_VIBE_SIGNER_KEY`) и `registerLounge` (только `REGISTRAR_ROLE`
платформы). Без ключа подписи buy/sell пропускаются; всегда работают
`transfer` / `claimRewards` / `stake`:

```powershell
python auto.py --config config_vibevibe.yaml --wallets 50 --cycles 5
```

Базовый шаблон для своего конфига — [config.example.yaml](config.example.yaml).

### Авто-режим (CLI)

```powershell
python auto.py                                # 50 кошельков, циклы бесконечно
python auto.py --wallets 200 --cycles 5
python auto.py --skip-faucet --skip-farm
python auto.py --schedule 6                   # пайплайн каждые 6 часов
python auto.py --history 20 / --doctor / --version
```

Полная таблица флагов, фазы пайплайна и поведение крана — в
[§2.2 DOCUMENTATION.md](DOCUMENTATION.md).

### Портал (веб + Telegram)

```powershell
pip install -r requirements-portal.txt
python -m portal                # aiohttp + API + Telegram-бот (env-конфигурация ниже)
```

Веб-дашборд и Telegram-бот: мониторинг метрик (циклы, действия, ошибки,
health, количество кошельков), старт/стоп/пауза фермы, история циклов,
топ кошельков. Экспорт секретов (CSV/JSON) **по умолчанию выключен**.
Веб-экспорт требует `PORTAL_ALLOW_SECRET_EXPORT=1`, HTTPS и `PORTAL_PASSWORD_HASH`.
Каждое скачивание требует повторного ввода отдельного пароля портала;
legacy-ключ БД не принимается. Telegram/Mini App требуют
отдельного `PORTAL_ALLOW_TELEGRAM_SECRET_EXPORT=1` и владельца в allowlist.
Не включайте экспорт на общедоступном стенде.
Бот также умеет `/cmd` (готовая команда), `/cfg` (готовый YAML файлом),
`/check` (проверка YAML) и `/ref` (справочник) — в стиле сайта.

Локальная веб-панель (FastAPI + WebSocket-лог, без Telegram): пункт `G`
в меню `main.py` → http://127.0.0.1:8080 (`core/web_gui.py`).
Основной портал (aiohttp + Telegram-бот + Mini App) — тот же `127.0.0.1:8080`
(`portal/`): запускайте только одну панель за раз.

Секреты — только через env (`PORTAL_SECRET`, `GOOGLE_CLIENT_ID/SECRET`,
`TELEGRAM_BOT_TOKEN`, `HARVEST_DB_MASTER_KEY`, `PORTAL_PASSWORD_HASH`, `WALLETS_KEY` и др.) — та же таблица env в
[§4.1 devdocs/portal.md](devdocs/portal.md). При миграции сохраняйте прежний
ключ БД; не генерируйте новый ключ для зашифрованной БД. Хеш отдельного пароля
портала создаётся локально (см. [README](README.md#separate-web-authentication-from-database-encryption)).

### Сборка exe

```powershell
pip install -r requirements.txt
pyinstaller harvest.spec --noconfirm --clean   # либо build.bat
Unblock-File dist\harvest\harvest.exe
```

## Структура

```
auto.py        — CLI-автомат (4 фазы пайплайна)
main.py        — интерактивное меню (Rich)
config_*.yaml  — конфиги сетей (robinhood/flop/arc/vibevibe) + config.simple.yaml,
                 config.example.yaml — шаблон
core/          — ядро: config, network (мульти-RPC/EMA/1559-фоллбэк),
                 pool/farmer/workpool, vibevibe (ABI), crypto, database,
                 web_gui (локальная FastAPI-панель)
portal/        — aiohttp-портал + API + Telegram-бот + Mini App (+networks.py)
tests/         — pytest-набор (test_load_opt.py — нагрузка, opt-in)
docs/          — сайт: index.html (Главная), field.html (Поле), demo.html (Демо),
                 docs.html (Доки) + assets/ (CSS и common/field/demo JS),
                 sw.js, screenshots/ → ssrjkk.github.io/harvest
tools/         — verify_site.py (проверка сайта), shoot_site.py (скриншоты)
abi/           — ABI-контракты (vibevibe.json, flop.json, arc.json)
harvest.spec   — спецификация PyInstaller (сборка: build.bat)
publish_dash.py — публикация state.json + шифрованного wallets.enc.json поля в main/docs
```

Архитектура каждого модуля — [§3 devdocs/core.md](devdocs/core.md).

## Безопасность

Секреты шифруются (AES-256-GCM), запись seed-данных без master-ключа
запрещена (fail-closed), краснение RPC-URL, license-hub гейт,
portal default-deny + fail-closed. Подробно — [§6–§10 devdocs/ops.md](devdocs/ops.md).

## Тесты

```powershell
python -m pytest tests -q
```

Полный прогон, включая контуры `wait_for_receipt`: EMA-бюджет поллинга,
RPC-failover при серии ошибок, деградация частоты опроса, `None` по истечении
бюджета без отката nonce, кросс-чек статуса на вторичной ноде. В CI также
идут ruff, bandit и покрытие portal/core на 100%.

Нагрузка — opt-in, в обычном CI пропускается:

```powershell
$env:HARVEST_LOAD=1; python -m pytest tests/test_load_opt.py -q
```

## Развёртывание (VPS / Docker)

Готовый deploy-кит для Linux-сервера (Docker + compose, Telegram-бот на long-polling
без публичного URL, Caddy для домена+HTTPS позже) — в каталоге [`deploy/`](deploy/README.md):
`.env`-шаблон секретов, healthcheck, volume для данных, инструкция по добавлению бота
и переходу на публичный HTTPS.

## Автор и поддержка

Проект создан и поддерживается **ssrjkk**.

- Telegram-бот автора: [@ssrjkk_bot](https://t.me/ssrjkk_bot)
- Telegram-бот фермы: [@harvest_testnet_bot](https://t.me/harvest_testnet_bot)
- Репозиторий: [github.com/ssrjkk/harvest](https://github.com/ssrjkk/harvest)

Лицензия — [MIT](LICENSE), Copyright © 2026 ssrjkk.

## Документация

- [Changelog](CHANGELOG.md)
- [Demo](https://ssrjkk.github.io/harvest/demo.html)
- [Docs](https://ssrjkk.github.io/harvest/docs.html)

## RPC smoke: сценарий только для чтения

```bash
python tools/run_rpc_scenario.py --config config_arc.yaml
```

Проверяет chain ID, высоту и получение конкретного блока. JSON содержит ID
прогона, время, результаты шагов и наблюдаемые значения. Код выхода: 0 —
pass, 1 — fail, 2 — blocked/inconclusive. Кошельки и транзакции не используются;
заглушки и неизвестные chain ID блокируются. Это не проверка контрактов,
нагрузки или длительной стабильности сети.

Локальный архив QA (отдельная SQLite БД, не база кошельков):

```bash
python tools/run_rpc_scenario.py --config config_arc.yaml --store qa-runs.db
python tools/run_rpc_scenario.py --history --store qa-runs.db --limit 20
```

Архив создаётся только по запросу, хранит завершённые результаты без перезаписи
ID, не публикуется. Существующая база кошельков или посторонняя SQLite БД
не принимается в качестве архива. История ограничена 100 записями за запрос. Код выхода 3 —
ошибка архива; сформированный отчёт остаётся в stdout. Автоочистки пока нет. Для просмотра в закрытом портале задайте
`PORTAL_QA_ARCHIVE` — путь к тому же доверенному локальному архиву QA.
Панель доступна только для чтения, отключена по умолчанию и при open-access.

### Короткое наблюдение RPC

```bash
python tools/run_rpc_scenario.py --config config_arc.yaml --scenario soak --samples 3 --interval 10 --store qa-runs.db
```

2–12 последовательных smoke-проб с интервалом 5–60 секунд. PASS требует
успешных проб и хотя бы одного роста высоты блока. Регресс высоты означает
FAIL строгой политики наблюдения, в том числе при легитимной реорганизации.
Нет роста или ошибки транспорта — INCONCLUSIVE. Это короткое наблюдение,
не стресс-тест и не длительный нагрузочный прогон. Транзакций нет.

### Локальная инъекция отказов

```bash
python tools/run_rpc_scenario.py --chaos-offline --store qa-runs.db
```

Шесть синтетических проверок smoke runner: штатный ответ, неверная сеть,
сбой RPC, таймаут, некорректный блок и восстановление. PASS означает корректную
классификацию и блокировку зависимых шагов; это не проверка реального RPC
или failover. Отчёт маркируется как synthetic. Сетевых запросов нет.

### Проверка Google OAuth

При обмене кода входа проверяются claims и RS256-подпись ID Token по ключам
фиксированного HTTPS JWKS Google. Если ключ отсутствует или endpoint недоступен,
вход отклоняется; обхода проверки подписи нет.

### Локальная проверка конкурентности

```bash
python tools/run_rpc_scenario.py --load-offline --runs 12 --concurrency 3 --store qa-runs.db
```

До 24 синтетических smoke-прогонов, до четырёх одновременных вызовов fixture.
Проверяются изоляция результатов, порядок методов, уникальность ID и лимит
конкурентности. p50/p95 измеряют локальное исполнение, а не задержку RPC.
Никаких внешних запросов и транзакций. Отчёт маркируется synthetic.

### Безопасная разведка сетей

`python -m core.netdiscovery --scan --hunt --max-blocks 10 --out config_auto.yaml`
формирует шаблон только для разрешённого тестнета. Наблюдаемые адреса и
селекторы остаются неподтверждёнными метаданными, не исполняемыми вызовами.
Автоматический конфиг содержит только transfer, кран выключен. ABI и аргументы
нужно проверить отдельно. Сканирование ограничено 30 блоками.

В закрытом портале можно выбрать последние 20/50/100 QA-отчётов, отфильтровать
их и скачать отдельный JSON. Ограничение отчёта — 128 КиБ; повреждённая запись
или несовпадение ID вызывает ошибку архива, а не ложную пустую историю.

Разведка и QA используют общий транспорт только для чтения: HTTPS без
userinfo и перенаправлений, строгий JSON-RPC ID, ограничение тела ответа
8 МиБ для разведки и 1 МиБ для QA. Текст ошибок удалённого RPC не выводится.

Контрактные действия с неверным или нулевым адресом отклоняются, а не заменяются автоматически переводом. Для переводов используйте явно настроенное действие `transfer`.
