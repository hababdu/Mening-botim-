"""Ma'lumotlar bazasi: DATABASE_URL bo'lsa Postgres (Neon), bo'lmasa lokal SQLite."""
import os
import re

SCHEMA = [
    "CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS facts (id {pk}, text TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS samples (id {pk}, text TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS history (id {pk}, chat TEXT NOT NULL, role TEXT NOT NULL, text TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS pending (id {pk}, chat_id BIGINT NOT NULL, conn TEXT, reply_to BIGINT, question TEXT, draft TEXT, status TEXT NOT NULL DEFAULT 'new')",
    "CREATE TABLE IF NOT EXISTS posts (id {pk}, publish_at TEXT NOT NULL, text TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'draft')",
]


class DB:
    def __init__(self):
        self.url = os.getenv("DATABASE_URL")
        self.pg = self.lite = None

    async def open(self):
        if self.url:
            import asyncpg
            # Neon bo'sh ulanishlarni yopadi, shuning uchun min_size=0
            self.pg = await asyncpg.create_pool(self.url, min_size=0, max_size=5, statement_cache_size=0)
            pk = "BIGSERIAL PRIMARY KEY"
        else:
            import aiosqlite
            self.lite = await aiosqlite.connect(os.getenv("SQLITE_PATH", "bot.db"))
            self.lite.row_factory = aiosqlite.Row
            pk = "INTEGER PRIMARY KEY AUTOINCREMENT"
        for sql in SCHEMA:
            await self.run(sql.format(pk=pk))

    async def all(self, sql, *args):
        if self.pg:
            return [dict(r) for r in await self.pg.fetch(sql, *args)]
        cur = await self.lite.execute(re.sub(r"\$(\d+)", r"?\1", sql), args)
        rows = [dict(r) for r in await cur.fetchall()]
        await self.lite.commit()
        return rows

    run = all

    async def one(self, sql, *args):
        rows = await self.all(sql, *args)
        return rows[0] if rows else None

    async def get(self, k, default=""):
        row = await self.one("SELECT v FROM kv WHERE k=$1", k)
        return row["v"] if row else default

    async def set(self, k, v):
        await self.run("INSERT INTO kv (k, v) VALUES ($1, $2) ON CONFLICT (k) DO UPDATE SET v=$2", k, str(v))

    async def close(self):
        if self.pg:
            await self.pg.close()
        if self.lite:
            await self.lite.close()
