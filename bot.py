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
BOT_TOKEN = os.getenv("BOT_TOKEN")  # задаётся на хостинге

# Период "месяца" как ты хотел
PERIOD_START = dt.date(2026, 2, 6)
PERIOD_END   = dt.date(2026, 3, 6)  # end-exclusive

def msk_date() -> dt.date:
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
          PRIMARY KEY(chat_id, user_id)
        );
        """)
        await db.execute("""
        CREATE TABLE IF NOT EXISTS daily_stats (
          chat_id INTEGER NOT NULL,
          user_id INTEGER NOT NULL,
          day TEXT NOT NULL,
          cnt INTEGER NOT NULL DEFAULT 0,
          PRIMARY KEY(chat_id, user_id, day)
        );
        """)
        await db.commit()

async def ensure_user(db, chat_id: int, user_id: int):
    await db.execute("""
    INSERT OR IGNORE INTO user_stats(chat_id, user_id, all_time, excluded_until)
    VALUES(?, ?, 0, NULL)
    """, (chat_id, user_id))

async def is_excluded(db, chat_id: int, user_id: int, day: dt.date) -> bool:
    cur = await db.execute(
        "SELECT excluded_until FROM user_stats WHERE chat_id=? AND user_id=?",
        (chat_id, user_id)
    )
    row = await cur.fetchone()
    if not row or not row[0]:
        return False
    return day < dt.date.fromisoformat(row[0])

async def add_msg(chat_id: int, user_id: int, day: dt.date):
    async with aiosqlite.connect(DB_PATH) as db:
        await ensure_user(db, chat_id, user_id)
        if await is_excluded(db, chat_id, user_id, day):
            await db.commit()
            return

        await db.execute("UPDATE user_stats SET all_time=all_time+1 WHERE chat_id=? AND user_id=?",
                         (chat_id, user_id))
        await db.execute("""
        INSERT INTO daily_stats(chat_id, user_id, day, cnt)
        VALUES(?, ?, ?, 1)
        ON CONFLICT(chat_id, user_id, day) DO UPDATE SET cnt=cnt+1
        """, (chat_id, user_id, day.isoformat()))
        await db.commit()

async def reset_and_exclude(chat_id: int, user_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        await ensure_user(db, chat_id, user_id)
        await db.execute("UPDATE user_stats SET excluded_until=? WHERE chat_id=? AND user_id=?",
                         (PERIOD_END.isoformat(), chat_id, user_id))
        await db.execute("""
        DELETE FROM daily_stats
        WHERE chat_id=? AND user_id=? AND day>=? AND day<?
        """, (chat_id, user_id, PERIOD_START.isoformat(), PERIOD_END.isoformat()))
        await db.commit()

async def q_top_day(chat_id: int, day: dt.date, limit=10):
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("""
        SELECT user_id, cnt FROM daily_stats
        WHERE chat_id=? AND day=?
        ORDER BY cnt DESC LIMIT ?
        """, (chat_id, day.isoformat(), limit))
        return await cur.fetchall()

async def q_top_month(chat_id: int, limit=10):
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("""
        SELECT user_id, SUM(cnt) AS total FROM daily_stats
        WHERE chat_id=? AND day>=? AND day<?
        GROUP BY user_id
        ORDER BY total DESC LIMIT ?
        """, (chat_id, PERIOD_START.isoformat(), PERIOD_END.isoformat(), limit))
        return await cur.fetchall()

async def q_top_all(chat_id: int, limit=10):
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("""
        SELECT user_id, all_time FROM user_stats
        WHERE chat_id=?
        ORDER BY all_time DESC LIMIT ?
        """, (chat_id, limit))
        return await cur.fetchall()

async def q_my_all(chat_id: int, user_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("SELECT all_time FROM user_stats WHERE chat_id=? AND user_id=?",
                               (chat_id, user_id))
        row = await cur.fetchone()
        return row[0] if row else 0

async def q_my_today(chat_id: int, user_id: int, day: dt.date):
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("SELECT cnt FROM daily_stats WHERE chat_id=? AND user_id=? AND day=?",
                               (chat_id, user_id, day.isoformat()))
        row = await cur.fetchone()
        return row[0] if row else 0

async def format_top(bot: Bot, chat_id: int, rows, title: str):
    if not rows:
        return f"*{title}*\nПока пусто."
    out = [f"*{title}*"]
    for i, (uid, val) in enumerate(rows, 1):
        try:
            m = await bot.get_chat_member(chat_id, uid)
            u = m.user
            name = mention_md(u.id, u.username, u.first_name)
        except Exception:
            name = mention_md(uid, None, "пользователь")
        out.append(f"{i}. {name} — *{val}*")
    return "\n".join(out)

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
    await msg.reply(await format_top(bot, msg.chat.id, rows, f"Топ дня (MSK) — {d.isoformat()}"))

@dp.message(Command("topmesas"))
async def topmesas(msg: Message):
    rows = await q_top_month(msg.chat.id)
    await msg.reply(await format_top(bot, msg.chat.id, rows,
        f"Топ месяца — {PERIOD_START.isoformat()} → {PERIOD_END.isoformat()}"))

@dp.message(Command("topvsa"))
async def topvsa(msg: Message):
    rows = await q_top_all(msg.chat.id)
    await msg.reply(await format_top(bot, msg.chat.id, rows, "Топ за всё время"))

@dp.message(Command("my"))
async def my(msg: Message):
    d = msk_date()
    uid = msg.from_user.id
    today = await q_my_today(msg.chat.id, uid, d)
    alltime = await q_my_all(msg.chat.id, uid)
    await msg.reply(f"Твои сообщения:\n• сегодня (MSK): *{today}*\n• за всё время: *{alltime}*")

@dp.chat_member()
async def on_member(event: ChatMemberUpdated):
    new = event.new_chat_member
    old = event.old_chat_member
    if (new.status == "restricted") and (old.status != "restricted"):
        u = new.user
        await reset_and_exclude(event.chat.id, u.id)
        await bot.send_message(event.chat.id,
            f"{mention_md(u.id, u.username, u.first_name)} ограничен(а) — выбывает. "
            f"Статистика за период сброшена и до конца периода не считается."
        )

async def main():
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN не задан в env")
    await init_db()
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
