import aiosqlite

DB_NAME = "luxverse.db"


async def init_db():
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER UNIQUE NOT NULL,
                username TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS favorites (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER NOT NULL,
                anime_id INTEGER NOT NULL,
                title TEXT,
                UNIQUE(telegram_id, anime_id)
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS watch_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER NOT NULL,
                anime_id INTEGER NOT NULL,
                title TEXT,
                watched_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS movie_favorites (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER NOT NULL,
                movie_id INTEGER NOT NULL,
                title TEXT,
                UNIQUE(telegram_id, movie_id)
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS ratings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER NOT NULL,
                anime_id INTEGER NOT NULL,
                rating INTEGER NOT NULL,
                UNIQUE(telegram_id, anime_id)
            )
        """)
        await db.commit()


async def save_user(telegram_id: int, username: str | None):
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute(
            """
            INSERT INTO users (telegram_id, username)
            VALUES (?, ?)
            ON CONFLICT(telegram_id)
            DO UPDATE SET username = excluded.username
            """,
            (telegram_id, username)
        )
        await db.commit()


async def add_favorite(telegram_id: int, anime_id: int, title: str):
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute(
            """
            INSERT OR IGNORE INTO favorites (telegram_id, anime_id, title)
            VALUES (?, ?, ?)
            """,
            (telegram_id, anime_id, title)
        )
        await db.commit()


async def get_favorites(telegram_id: int):
    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute(
            """
            SELECT anime_id, title FROM favorites
            WHERE telegram_id = ?
            ORDER BY id DESC
            """,
            (telegram_id,)
        )
        return await cursor.fetchall()


async def add_movie_favorite(telegram_id: int, movie_id: int, title: str):
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute(
            """
            INSERT OR IGNORE INTO movie_favorites (telegram_id, movie_id, title)
            VALUES (?, ?, ?)
            """,
            (telegram_id, movie_id, title)
        )
        await db.commit()


async def get_movie_favorites(telegram_id: int):
    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute(
            """
            SELECT movie_id, title FROM movie_favorites
            WHERE telegram_id = ?
            ORDER BY id DESC
            """,
            (telegram_id,)
        )
        return await cursor.fetchall()
