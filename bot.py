#!/usr/bin/env python3
"""Telegram bot: выдаёт пользователям VPN-ссылку и предоставляет простую админку."""

import logging
import os
import sqlite3
from pathlib import Path
from urllib.request import Request, urlopen

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = Path(os.getenv("BOT_DB_PATH", str(BASE_DIR / "bot.sqlite3")))
DEFAULT_LINK_URL = "https://raw.githubusercontent.com/sever-xd/Vpnbut/refs/heads/main/xenowv.txt"
# Значения по умолчанию для локального запуска. Переменные окружения имеют приоритет.
DEFAULT_BOT_TOKEN = "9181176321:AAE580ZXD0bxVRzTupRDkX_NzBG-i9LU8ko"
DEFAULT_ADMIN_IDS = {7497124175}

logging.basicConfig(
    format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO
)
logger = logging.getLogger(__name__)


def connect_db():
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with connect_db() as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("""CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            username TEXT,
            first_name TEXT,
            started_at TEXT NOT NULL DEFAULT (datetime('now'))
        )""")
        db.execute("""CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )""")
        db.execute(
            "INSERT OR IGNORE INTO settings(key, value) VALUES ('vpn_url', ?)",
            (DEFAULT_LINK_URL,),
        )


def get_vpn_url() -> str:
    with connect_db() as db:
        row = db.execute("SELECT value FROM settings WHERE key='vpn_url'").fetchone()
    return row["value"] if row else DEFAULT_LINK_URL


def save_vpn_url(url: str):
    with connect_db() as db:
        db.execute(
            "INSERT INTO settings(key, value) VALUES ('vpn_url', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (url,),
        )


def is_admin(user_id: int, context: ContextTypes.DEFAULT_TYPE) -> bool:
    return user_id in context.application.bot_data["admin_ids"]


def main_keyboard():
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton("🔐 Получить VPN-ссылку", callback_data="get_vpn")]]
    )


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    with connect_db() as db:
        db.execute(
            "INSERT INTO users(user_id, username, first_name) VALUES (?, ?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET username=excluded.username, "
            "first_name=excluded.first_name",
            (user.id, user.username, user.first_name),
        )
    await update.effective_message.reply_text(
        "Привет! Нажми кнопку ниже, чтобы получить VPN-ссылку.",
        reply_markup=main_keyboard(),
    )


async def get_vpn(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    try:
        # Ссылка на указанный raw-файл содержит актуальную конфигурацию/ссылку.
        req = Request(get_vpn_url(), headers={"User-Agent": "VPNLinkBot/1.0"})
        with urlopen(req, timeout=15) as response:
            value = response.read(12000).decode("utf-8", errors="replace").strip()
        if not value:
            raise ValueError("Файл со ссылкой пуст")
        await query.message.reply_text(
            "Твоя VPN-ссылка (нажми и скопируй):\n\n" + value,
            disable_web_page_preview=True,
        )
    except (OSError, ValueError, UnicodeError) as exc:
        logger.warning("Не удалось получить VPN-ссылку: %s", exc)
        await query.message.reply_text(
            "Не получилось загрузить VPN-ссылку. Попробуй немного позже."
        )


async def admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id, context):
        await update.effective_message.reply_text("Доступ запрещён.")
        return
    keyboard = InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("📊 Статистика", callback_data="admin_stats")],
            [InlineKeyboardButton("🔗 Изменить источник ссылки", callback_data="admin_link")],
        ]
    )
    await update.effective_message.reply_text("Панель администратора:", reply_markup=keyboard)


async def admin_callbacks(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    if not is_admin(query.from_user.id, context):
        await query.message.reply_text("Доступ запрещён.")
        return

    if query.data == "admin_stats":
        with connect_db() as db:
            total = db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            today = db.execute(
                "SELECT COUNT(*) FROM users WHERE date(started_at)=date('now')"
            ).fetchone()[0]
        await query.message.reply_text(
            f"👥 Всего пользователей, запускавших бота: {total}\n"
            f"🆕 Начали сегодня (UTC): {today}"
        )
    elif query.data == "admin_link":
        context.user_data["awaiting_vpn_url"] = True
        await query.message.reply_text(
            "Пришли новую HTTPS-ссылку на текстовый файл с VPN-ссылкой. "
            "Текущий источник:\n" + get_vpn_url()
        )


async def admin_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.user_data.get("awaiting_vpn_url"):
        return
    if not is_admin(update.effective_user.id, context):
        context.user_data.pop("awaiting_vpn_url", None)
        return
    url = (update.effective_message.text or "").strip()
    if not (url.startswith("https://") and len(url) <= 2000):
        await update.effective_message.reply_text("Нужна корректная ссылка, начинающаяся с https://")
        return
    save_vpn_url(url)
    context.user_data.pop("awaiting_vpn_url", None)
    await update.effective_message.reply_text("Источник VPN-ссылки обновлён.")


def main():
    token = os.getenv("BOT_TOKEN", DEFAULT_BOT_TOKEN).strip()
    if not token or token == "<BOT_TOKEN>":
        raise SystemExit("Укажи токен бота в переменной окружения BOT_TOKEN")
    raw_admins = os.getenv("ADMIN_IDS", "").strip()
    if raw_admins:
        try:
            admin_ids = {int(item.strip()) for item in raw_admins.split(",") if item.strip()}
        except ValueError:
            raise SystemExit("ADMIN_IDS должен содержать Telegram user ID через запятую")
    else:
        admin_ids = DEFAULT_ADMIN_IDS
    if not admin_ids:
        raise SystemExit("Укажи хотя бы один Telegram user ID в ADMIN_IDS")

    init_db()
    app = Application.builder().token(token).build()
    app.bot_data["admin_ids"] = admin_ids
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("admin", admin))
    app.add_handler(CallbackQueryHandler(get_vpn, pattern="^get_vpn$"))
    app.add_handler(CallbackQueryHandler(admin_callbacks, pattern="^admin_(stats|link)$"))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, admin_text))
    logger.info("Бот запущен; база данных: %s", DB_PATH)
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
