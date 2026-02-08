import os
import asyncio
import datetime as dt
from aiogram import Bot, Dispatcher, F
from aiogram.types import Message, ChatMemberUpdated
from aiogram.filters import Command
import aiosqlite

try:
    from zoneinfo import ZoneInfo
    MSK = ZoneInfo("Europe/Moscow")
except Exception:
    MSK = None

DB_PATH = "stats.db"
BOT_TOKEN = os.getenv("BOT_TOKEN")  # задаётся в Replit Secrets

# период месяца (как ты хотел)
PERIOD_START = dt.date(2026, 2, 6)
PERIOD_END   = dt.date(2026, 3, 6)  # 6 марта не включаем

def msk_date():
    if MSK:
        return dt.datetime.now(MSK).date()
    return dt.date.today()

def mention_md(user_id: int, username: str | None, first_name: str | None):
    if username:
        return f"@{username}"
    name = (first_name or "пользователь").replace("[", "").replace("]", "")
    return f"[{name}](tg://user?id={user_id})"

async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
        CREATE TABLE IF NOT EXISTS user_stats (
            chat_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            all_time INTEGER NOT NULL DEFAULT 0,
            excluded_until TEXT,
            PRIMARY KEY (chat_id, user_id)
        );
        """)
        await db.execute("""
        CREATE TABLE IF NOT EXISTS daily_stats (
            chat_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            day TEXT NOT NULL,
            cnt INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (chat_id, user_id, day)
        );
        """)
        await db.commit()

async def ensure_user(db, chat_id, user_id):
    await db.execute("""
    INSERT OR IGNORE INTO user_stats(chat_id, user_id, all_time, excluded_until)
    VALUES(?, ?, 0, NULL)
    """, (chat_id, user_id))

async def add_msg(chat_id, user_id, day):
    async with aiosqlite.connect(DB_PATH) as db:
        await ensure_user(db, chat_id, user_id)

        await db.execute(
            "UPDATE user_stats SET all_time = all_time + 1 WHERE chat_id=? AND user_id=?",
            (chat_id, user_id)
        )

        await db.execute("""
        INSERT INTO daily_stats(chat_id, user_id, day, cnt)
        VALUES(?, ?, ?, 1)
        ON CONFLICT(chat_id, user_id, day)
        DO UPDATE SET cnt = cnt + 1
        """, (chat_id, user_id, day.isoformat()))

        await db.commit()

async def q_top_day(chat_id, day):
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("""
        SELECT user_id, cnt FROM daily_stats
        WHERE chat_id=? AND day=?
        ORDER BY cnt DESC LIMIT 10
        """, (chat_id, day.isoformat()))
        return await cur.fetchall()

async def q_top_all(chat_id):
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("""
        SELECT user_id, all_time FROM user_stats
        WHERE chat_id=?
        ORDER BY all_time DESC LIMIT 10
        """, (chat_id,))
        return await cur.fetchall()

async def q_my(chat_id, user_id, day):
    async with aiosqlite.connect(DB_PATH) as db:
        cur1 = await db.execute("""
        SELECT cnt FROM daily_stats
        WHERE chat_id=? AND user_id=? AND day=?
        """, (chat_id, user_id, day.isoformat()))
        r1 = await cur1.fetchone()

        cur2 = await db.execute("""
        SELECT all_time FROM user_stats
        WHERE chat_id=? AND user_id=?
        """, (chat_id, user_id))
        r2 = await cur2.fetchone()

        return (r1[0] if r1 else 0, r2[0] if r2 else 0)

bot = Bot(BOT_TOKEN, parse_mode="Markdown")
dp = Dispatcher()

@dp.message(F.chat.type.in_({"group", "supergroup"}))
async def on_msg(msg: Message):
    if not msg.from_user:
        return
    if msg.text and msg.text.startswith("/"):
        return
    await add_msg(msg.chat.id, msg.from_user.id, msk_date())

@dp.message(Command("topdna"))
async def topdna(msg: Message):
    d = msk_date()
    rows = await q_top_day(msg.chat.id, d)
    text = f"*Топ дня (MSK) — {d.isoformat()}*\n"
    for i,(uid,c) in enumerate(rows,1):
        text += f"{i}. [профиль](tg://user?id={uid}) — *{c}*\n"
    await msg.reply(text)

@dp.message(Command("topvsa"))
async def topvsa(msg: Message):
    rows = await q_top_all(msg.chat.id)
    text = "*Топ за всё время*\n"
    for i,(uid,c) in enumerate(rows,1):
        text += f"{i}. [профиль](tg://user?id={uid}) — *{c}*\n"
    await msg.reply(text)

@dp.message(Command("my"))
async def my(msg: Message):
    today, alltime = await q_my(msg.chat.id, msg.from_user.id, msk_date())
    await msg.reply(
        f"Твоя статистика:\n"
        f"• сегодня (MSK): *{today}*\n"
        f"• за всё время: *{alltime}*"
    )

async def main():
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN не задан (Replit → Secrets)")
    await init_db()
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
