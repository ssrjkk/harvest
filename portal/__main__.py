"""Запуск портала: python -m portal

Поднимает aiohttp-сервер (веб + API) и, при наличии токена, Telegram-бота.
Доступ: Google-логин или пароль = мастер-ключ (FARMER_MASTER_KEY).
"""

from __future__ import annotations

import asyncio
import functools
import logging
import os
import signal

from aiohttp import web

from portal.api import create_app
from portal.auth import valid_password_hash
from portal.config import PortalConfig, validate_master_key
from portal.farm import FarmDaemon

logger = logging.getLogger("portal")


async def _acute_alert(cfg: PortalConfig, text: str) -> None:
    """Пуш-алерт владельцу через Telegram-бота (колбэк демона фермы)."""
    from portal.bot_telegram import notify_owner

    await notify_owner(cfg, text)


def _is_loopback_address(host: str) -> bool:
    """127.0.0.0/8, ::1, localhost — петлевые адреса."""
    try:
        import ipaddress

        return ipaddress.ip_address(host.strip()).is_loopback
    except ValueError:
        return host.strip().lower() in {"localhost", "::1", "[::1]"}


def _log_bot_crash(bot_task: asyncio.Task, cfg: PortalConfig | None = None) -> None:
    """Телеграм-бот упал — пишем крупно в журнал, но портал НЕ роняем.

    Тихий выход бота оставил бы владельца без живого экрана при работающем сервере.
    Владельцу дополнительно шлётся пуш-алерт (если бот/токен настроены).
    """
    if not bot_task.done():
        return
    try:
        bot_task.result()
    except asyncio.CancelledError:
        pass
    except Exception as exc:  # noqa: BLE001
        logger.exception("Telegram-бот остановился с ошибкой — веб/API продолжают работать")
        if cfg is not None and cfg.telegram_token:
            try:
                from portal.bot_telegram import notify_owner

                asyncio.create_task(
                    notify_owner(
                        cfg,
                        f"⚠️ Telegram-бот упал: {type(exc).__name__}: {str(exc)[:200]}\n"
                        "Веб/API продолжают работать. /doctor — диагностика",
                    )
                )
            except Exception:  # noqa: BLE001
                logger.warning("Не удалось сформировать алерт о сбое бота", exc_info=True)


async def _graceful_shutdown(
    runner: web.AppRunner,
    daemon: FarmDaemon,
    bot_task: asyncio.Task | None,
    guard_task: asyncio.Task | None = None,
    monitor_task: asyncio.Task | None = None,
) -> None:
    logger.info("Останавливаю портал…")
    tasks = [t for t in (bot_task, guard_task, monitor_task) if t is not None]
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    await runner.cleanup()
    await daemon.close()
    logger.info("Портал остановлен")


def _setup_logging() -> None:
    """basicConfig + опциональный файл с ротацией (PORTAL_LOG_FILE).

    По умолчанию — только stderr (как раньше): редирект в файл делает
    вызывающая сторона. Если задан PORTAL_LOG_FILE — пишем и туда, срез
    5 × 1 МБ, чтобы portal.err.log не рос бесконечно на долгоживущем
    процессе (спам 409 и т.п.).
    """
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    log_file = os.environ.get("PORTAL_LOG_FILE", "").strip()
    if log_file:
        try:
            from logging.handlers import RotatingFileHandler

            handlers.append(RotatingFileHandler(
                log_file, maxBytes=1_000_000, backupCount=5, encoding="utf-8"))
        except OSError:
            pass  # файл недоступен — остаёмся на stderr, портал стартует
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=handlers,
        force=True,
    )


async def main() -> None:
    # basicConfig ДО первых logger-вызовов: предупреждения о конфигурации
    # (public_base_url, open_access, HTTP-пароль...) обязаны попасть в журнал.
    _setup_logging()
    cfg = PortalConfig()
    if not cfg.ready:
        raise SystemExit("PORTAL_SECRET не задан — без него портал не стартует.")
    if len(cfg.secret) < 16:
        raise SystemExit("PORTAL_SECRET слишком короткий (минимум 16 символов).")
    if cfg.password_hash and not valid_password_hash(cfg.password_hash):
        raise SystemExit("Invalid PORTAL_PASSWORD_HASH; generate a scrypt-v1 verifier")
    has_password = cfg.password_login and bool(cfg.password_hash or cfg.master_key)
    if not _is_loopback_address(cfg.host) and not (cfg.google_enabled() or has_password or cfg.telegram_token):
        # Fail-closed: портал, открытый в сеть, обязан иметь хоть один способ
        # входа (Google/пароль/Telegram). Иначе это «открытый» инстанс с
        # доступными default-deny-страницами, но без единого метода логина.
        raise SystemExit(
            f"PORTAL_HOST={cfg.host!r}: портал открывается в сеть, но не настроен ни один "
            "способ входа. Задайте GOOGLE_CLIENT_ID/GOOGLE_CLIENT_SECRET, "
            "PORTAL_PASSWORD_HASH / FARMER_MASTER_KEY или TELEGRAM_BOT_TOKEN — либо bind на 127.0.0.1."
        )
    if (cfg.google_enabled() or has_password) and not cfg.public_base_url:
        logger.warning("public_base_url не задан: вход/Google-re-direct и Mini App будут работать не полностью")
    if cfg.open_access:
        logger.warning("PORTAL_OPEN_ACCESS включён: любой Google/TG-аккаунт получит доступ к ферме!")
    if cfg.allow_insecure_password:
        logger.warning("PORTAL_ALLOW_PASSWORD_HTTP включён: мастер-ключ принимается поверх HTTP!")
    if cfg.password_login and cfg.master_key:
        _mkey = validate_master_key(cfg.master_key)
        if not _mkey.ok:
            raise SystemExit(_mkey.reason)
        if _mkey.reason:
            logger.warning("Мастер-ключ: %s", _mkey.reason)
    if os.name == "nt" and os.environ.get("PORTAL_SECRET") is None:  # pragma: no cover - только Windows
        logger.warning(
            "portal_secret.key создан на Windows: права 0600 здесь не работают — "
            "убедитесь, что рабочий каталог не в синхронизируемой папке"
        )

    # bind может прийти из portal_config.yaml (host:) — всегда логируем факт,
    # чтобы молчаливое открытие портала в сеть (0.0.0.0) не прошло незамеченным.
    logger.info(
        "Портал: bind %s:%s, куки только-HTTPS=%s, trust_proxy=%s, вход=%s",
        cfg.host,
        cfg.port,
        cfg.cookie_secure,
        cfg.trust_proxy,
        "google" if cfg.google_enabled() else ("password" if has_password else "none"),
    )

    if cfg.google_enabled():
        redirect = cfg.google_redirect_uri or f"{cfg.public_base_url}/auth/google/callback"
        logger.info("Google OAuth: redirect_uri=%s, allow=%s", redirect, cfg.google_allow_emails or "any")
    elif has_password:
        logger.info("Логин: пароль портала")
    else:
        logger.warning("Нет ни Google, ни пароля — вход в веб не настроен")

    daemon = FarmDaemon(
        cfg.farm_config,
        cfg.db_path,
        cfg.master_key or None,
        alert=functools.partial(_acute_alert, cfg),
    )
    try:
        await daemon.connect()
    except Exception as exc:  # noqa: BLE001
        raise SystemExit(f"Не удалось подключить ядро фермы: {exc}") from None
    logger.info("Ядро фермы подключено: %s", cfg.farm_config)

    app = create_app(cfg, daemon)
    runner = web.AppRunner(app)
    try:
        await runner.setup()
        site = web.TCPSite(runner, cfg.host, cfg.port)
        await site.start()
        logger.info("Веб/API: http://%s:%s", cfg.host, cfg.port)
    except OSError as exc:
        logger.exception("Не удалось занять порт %s:%s", cfg.host, cfg.port)
        raise SystemExit(
            f"Порт {cfg.host}:{cfg.port} занят. "
            "Возможно запущен другой экземпляр портала или core/web_gui.py (оба используют 8080). "
            f"Проверь процессы. Ошибка: {exc}"
        ) from None

    bot_task: asyncio.Task | None = None
    monitor_task: asyncio.Task | None = None
    guard_task: asyncio.Task | None = None
    if cfg.telegram_enabled():
        from portal import bot_health
        from portal.bot_telegram import run_bot
        from portal.guard import Watchdog

        # aiogram ретраит только свой внутренний цикл: отказ на старте (bot.me())
        # выносит задачу наружу, и портал живёт с глухим ботом. Супервизор перепускает
        # бота с backoff, монитор будит владельца, когда поллинг замолчал.
        bot_task = asyncio.create_task(bot_health.supervise(cfg, daemon, run=run_bot))
        bot_task.add_done_callback(lambda t: _log_bot_crash(t, cfg))
        monitor_task = asyncio.create_task(bot_health.monitor(functools.partial(_acute_alert, cfg)))
        guard_interval = float(os.environ.get("PORTAL_WATCH_INTERVAL_S", "300"))
        guard_heartbeat = float(os.environ.get("PORTAL_HEARTBEAT_HOURS", "0"))
        guard_task = asyncio.create_task(
            Watchdog(
                daemon,
                functools.partial(_acute_alert, cfg),
                interval_s=guard_interval,
                heartbeat_hours=guard_heartbeat,
            ).run()
        )
    else:
        logger.warning("TELEGRAM_BOT_TOKEN не задан — бот выключен")

    keep_alive = asyncio.Event()

    def _on_signal(_signum=None, _frame=None) -> None:
        keep_alive.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            asyncio.get_running_loop().add_signal_handler(sig, _on_signal)
        except (NotImplementedError, RuntimeError):
            pass

    await keep_alive.wait()
    await _graceful_shutdown(runner, daemon, bot_task, guard_task, monitor_task)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
