import os
import re
import html
import httpx
from telegram import Update, ReplyKeyboardMarkup, InlineKeyboardMarkup, InlineKeyboardButton
from telegram.ext import (
    Application, CommandHandler, MessageHandler,
    CallbackQueryHandler, ContextTypes, filters
)
from database import init_db, save_user, add_favorite, get_favorites, add_movie_favorite, get_movie_favorites

keyboard = [
    ["🎌 Аниме", "🎬 Фильмы"],
    ["📺 Сериалы", "📚 Манга"],
    ["📖 Книги", "🔎 Поиск"],
    ["⭐ Моя библиотека", "👤 Профиль"],
]
menu = ReplyKeyboardMarkup(keyboard, resize_keyboard=True)

QUERY = """
query ($page: Int) {
  Page(page: $page, perPage: 5) {
    media(type: ANIME, sort: POPULARITY_DESC) {
      id
      title { romaji english }
      episodes
      averageScore
      genres
      description(asHtml: false)
      siteUrl
      coverImage { large }
    }
  }
}
"""

DETAIL_QUERY = """
query ($id: Int) {
  Media(id: $id, type: ANIME) {
    id
    title { romaji english }
    episodes
    averageScore
    genres
    description(asHtml: false)
    siteUrl
    coverImage { large }
  }
}
"""


async def api_request(query, variables=None):
    async with httpx.AsyncClient(timeout=25) as client:
        response = await client.post(
            "https://graphql.anilist.co",
            json={"query": query, "variables": variables or {}}
        )
        response.raise_for_status()
        result = response.json()
        if "errors" in result:
            raise RuntimeError(str(result["errors"]))
        return result["data"]


async def translate_to_russian(text):
    text = html.unescape(re.sub(r"<[^>]+>", " ", text or ""))
    text = re.sub(r"\\s+", " ", text).strip()
    if not text:
        return "Описание пока отсутствует."

    translated_parts = []
    async with httpx.AsyncClient(timeout=30) as client:
        for start in range(0, len(text), 4000):
            chunk = text[start:start + 4000]
            response = await client.get(
                "https://translate.googleapis.com/translate_a/single",
                params={"client": "gtx", "sl": "auto", "tl": "ru", "dt": "t", "q": chunk}
            )
            response.raise_for_status()
            result = response.json()
            translated_parts.append("".join(part[0] for part in result[0] if part[0]))
    return "".join(translated_parts)


TMDB_IMAGE = "https://image.tmdb.org/t/p/w500"
TMDB_GENRES = {
    28: "Боевик", 12: "Приключения", 16: "Мультфильм", 35: "Комедия",
    80: "Криминал", 99: "Документальный", 18: "Драма", 10751: "Семейный",
    14: "Фэнтези", 36: "История", 27: "Ужасы", 10402: "Музыка",
    9648: "Детектив", 10749: "Мелодрама", 878: "Фантастика",
    10770: "Телефильм", 53: "Триллер", 10752: "Военный", 37: "Вестерн"
}


async def tmdb_request(path, params=None):
    api_key = os.getenv("TMDB_API_KEY")
    if not api_key:
        raise RuntimeError("Не задан TMDB_API_KEY")
    request_params = {"api_key": api_key, "language": "ru-RU"}
    request_params.update(params or {})
    async with httpx.AsyncClient(timeout=25) as client:
        response = await client.get(
            f"https://api.themoviedb.org/3/{path.lstrip('/')}",
            params=request_params
        )
        response.raise_for_status()
        return response.json()


async def show_movies(update: Update):
    await update.message.reply_text("🎬 Загружаю популярные фильмы...")
    try:
        data = await tmdb_request("movie/popular", {"page": 1})
        movies = data.get("results", [])
        buttons = []
        for movie in movies[:8]:
            title = movie.get("title") or movie.get("original_title") or "Без названия"
            buttons.append([InlineKeyboardButton(
                f"🎬 {title[:45]}",
                callback_data=f"movie_{movie['id']}"
            )])
        if not buttons:
            await update.message.reply_text("Пока не удалось найти фильмы.", reply_markup=menu)
            return
        await update.message.reply_text(
            "🎬 ПОПУЛЯРНЫЕ ФИЛЬМЫ\n\nВыбери фильм, чтобы открыть карточку:",
            reply_markup=InlineKeyboardMarkup(buttons)
        )
    except Exception as error:
        print("Ошибка TMDB:", repr(error))
        message = "Для каталога фильмов ещё не подключён API-ключ TMDB." if "TMDB_API_KEY" in str(error) else "Не удалось загрузить фильмы. Попробуй позже."
        await update.message.reply_text(message, reply_markup=menu)


async def show_movie_card(query, movie_id):
    movie = await tmdb_request(f"movie/{movie_id}")
    title = movie.get("title") or movie.get("original_title") or "Без названия"
    score = movie.get("vote_average")
    runtime = movie.get("runtime")
    genres = ", ".join(
        TMDB_GENRES.get(item.get("id"), item.get("name", ""))
        for item in movie.get("genres", [])
    ) or "Не указаны"
    description = movie.get("overview") or "Описание пока отсутствует."
    try:
        description = await translate_to_russian(description)
    except Exception as error:
        print("Ошибка перевода описания фильма:", repr(error))
    description = description[:650] + ("…" if len(description) > 650 else "")
    caption = f"🎬 {title}\n\n"
    caption += f"⭐ Рейтинг: {score:.1f}/10" if score is not None else "⭐ Рейтинг: нет оценки"
    caption += f"\n⏱ Длительность: {runtime} мин." if runtime else "\n⏱ Длительность: неизвестна"
    caption += f"\n🏷 Жанры: {genres}\n\n📖 Описание:\n{description}"
    buttons = [
        [InlineKeyboardButton("⭐ Добавить в избранное", callback_data=f"moviefav_{movie_id}")],
        [InlineKeyboardButton("🌐 Страница фильма", url=f"https://www.themoviedb.org/movie/{movie_id}")]
    ]
    poster = movie.get("poster_path")
    if poster:
        await query.message.reply_photo(
            photo=f"{TMDB_IMAGE}{poster}",
            caption=caption[:1024],
            reply_markup=InlineKeyboardMarkup(buttons)
        )
    else:
        await query.message.reply_text(caption[:4000], reply_markup=InlineKeyboardMarkup(buttons))


async def movie_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    movie_id = int(query.data.replace("movie_", ""))
    try:
        await show_movie_card(query, movie_id)
    except Exception as error:
        print("Ошибка карточки фильма:", repr(error))
        await query.message.reply_text("Не удалось открыть карточку фильма. Попробуй позже.")


async def movie_favorite_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    movie_id = int(query.data.replace("moviefav_", ""))
    try:
        movie = await tmdb_request(f"movie/{movie_id}")
        title = movie.get("title") or movie.get("original_title") or "Без названия"
        await add_movie_favorite(query.from_user.id, movie_id, title)
        await query.message.reply_text(f"⭐ Фильм «{title}» добавлен в избранное!")
    except Exception as error:
        print("Ошибка добавления фильма:", repr(error))
        await query.message.reply_text("Не удалось добавить фильм. Попробуй позже.")


async def post_init(application: Application):
    await init_db()
    print("База данных SQLite готова!")


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if user:
        await save_user(user.id, user.username)

    await update.message.reply_text(
        "🌌 Добро пожаловать в LUXVERSE!\n\nТвоя вселенная историй.\nВыбирай раздел:",
        reply_markup=menu
    )


async def show_anime(update: Update):
    await update.message.reply_text("🔎 Загружаю популярные аниме...")
    try:
        data = await api_request(QUERY, {"page": 1})
        anime_list = data["Page"]["media"]
        context_buttons = []

        for anime in anime_list:
            title = anime["title"]["english"] or anime["title"]["romaji"]
            context_buttons.append([
                InlineKeyboardButton(
                    f"📖 {title[:45]}",
                    callback_data=f"anime_{anime['id']}"
                )
            ])

        await update.message.reply_text(
            "🎌 ПОПУЛЯРНЫЕ АНИМЕ\n\nВыбери тайтл, чтобы открыть карточку:",
            reply_markup=InlineKeyboardMarkup(context_buttons)
        )
    except Exception as error:
        print("Ошибка AniList:", repr(error))
        await update.message.reply_text(
            "Не удалось загрузить каталог. Попробуй позже.",
            reply_markup=menu
        )


async def show_anime_card(query, anime_id):
    data = await api_request(DETAIL_QUERY, {"id": anime_id})
    anime = data["Media"]

    title = anime["title"]["english"] or anime["title"]["romaji"]
    score = anime["averageScore"]
    episodes = anime["episodes"] or "Неизвестно"
    genres = ", ".join(anime["genres"])
    description = anime["description"] or "Описание пока отсутствует."
    try:
        description = await translate_to_russian(description)
    except Exception as error:
        print("Ошибка перевода описания:", repr(error))

    caption = (
        f"🌌 {title}\n\n"
        f"⭐ Рейтинг: {score / 10 if score else 'Нет оценки'}/10\n"
        f"🎞 Эпизодов: {episodes}\n"
        f"🏷 Жанры: {genres}\n\n"
        f"📖 Описание:\n{description}"
    )

    buttons = [
        [InlineKeyboardButton("⭐ Добавить в избранное", callback_data=f"favorite_{anime_id}")],
        [InlineKeyboardButton("🌐 Страница тайтла", url=anime["siteUrl"])]
    ]
    await query.message.reply_photo(
        photo=anime["coverImage"]["large"],
        caption=caption,
        reply_markup=InlineKeyboardMarkup(buttons)
    )


async def anime_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    anime_id = int(query.data.replace("anime_", ""))
    try:
        await show_anime_card(query, anime_id)
    except Exception as error:
        print("Ошибка карточки:", repr(error))
        await query.message.reply_text("Не удалось открыть карточку. Попробуй позже.")


async def favorite_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    anime_id = int(query.data.replace("favorite_", ""))
    try:
        data = await api_request(DETAIL_QUERY, {"id": anime_id})
        anime = data["Media"]
        title = anime["title"]["english"] or anime["title"]["romaji"]
        await add_favorite(query.from_user.id, anime_id, title)
        await query.message.reply_text(f"⭐ «{title}» добавлено в твоё избранное!")
    except Exception as error:
        print("Ошибка добавления в избранное:", repr(error))
        await query.message.reply_text("Не удалось добавить тайтл. Попробуй позже.")


async def show_favorites(update: Update):
    user = update.effective_user
    favorites = await get_favorites(user.id) if user else []
    movie_favorites = await get_movie_favorites(user.id) if user else []
    if not favorites and not movie_favorites:
        await update.message.reply_text(
            "⭐ Пока в избранном ничего нет. Открой карточку аниме и нажми «Добавить в избранное».",
            reply_markup=menu
        )
        return

    lines = ["⭐ ТВОЁ ИЗБРАННОЕ:\n"]
    for index, (anime_id, title) in enumerate(favorites, start=1):
        lines.append(f"{index}. 🎌 {title}")
    for index, (movie_id, title) in enumerate(movie_favorites, start=len(favorites) + 1):
        lines.append(f"{index}. 🎬 {title}")
    await update.message.reply_text("\n".join(lines), reply_markup=menu)


async def search_anime(update: Update, search_text: str):
    query = """
    query ($search: String) {
      Page(page: 1, perPage: 8) {
        media(
          search: $search,
          type: ANIME,
          sort: SEARCH_MATCH,
          isAdult: false
        ) {
          id
          title { romaji english }
        }
      }
    }
    """

    try:
        data = await api_request(query, {"search": search_text})
        results = data["Page"]["media"]

        if not results:
            await update.message.reply_text(
                "😕 Ничего не найдено. Попробуй другое название.",
                reply_markup=menu
            )
            return

        buttons = []
        for anime in results:
            title = anime["title"]["english"] or anime["title"]["romaji"]
            buttons.append([
                InlineKeyboardButton(
                    title[:45],
                    callback_data=f"anime_{anime['id']}"
                )
            ])

        await update.message.reply_text(
            f"🔎 Результаты поиска: {search_text}",
            reply_markup=InlineKeyboardMarkup(buttons)
        )
    except Exception as error:
        print("Ошибка поиска:", repr(error))
        await update.message.reply_text(
            "Не удалось выполнить поиск. Попробуй позже.",
            reply_markup=menu
        )


async def handle_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    section = update.message.text

    if context.user_data.get("waiting_for_anime_search"):
        if section not in [
            "🎌 Аниме", "🎬 Фильмы", "📺 Сериалы",
            "📚 Манга", "📖 Книги", "🔎 Поиск",
            "⭐ Моя библиотека", "👤 Профиль"
        ]:
            context.user_data["waiting_for_anime_search"] = False
            await search_anime(update, section)
            return
        context.user_data["waiting_for_anime_search"] = False

    if section == "🎌 Аниме":
        await show_anime(update)
        return

    if section == "🎬 Фильмы":
        await show_movies(update)
        return

    if section == "🔎 Поиск":
        context.user_data["waiting_for_anime_search"] = True
        await update.message.reply_text(
            "🔎 Введи название аниме, которое хочешь найти:",
            reply_markup=menu
        )
        return

    if section == "⭐ Моя библиотека":
        await show_favorites(update)
        return

    messages = {
        "📺 Сериалы": "📺 Раздел сериалов скоро появится!",
        "📚 Манга": "📚 Раздел манги скоро появится!",
        "📖 Книги": "📖 Раздел книг скоро появится!",
        "👤 Профиль": "👤 Здесь будет твой профиль!",
    }
    await update.message.reply_text(
        messages.get(section, "Выбери раздел с помощью кнопок меню."),
        reply_markup=menu
    )


def main():
    token = os.getenv("BOT_TOKEN")
    if not token:
        print("Ошибка: не найден BOT_TOKEN")
        return

    app = Application.builder().token(token).post_init(post_init).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CallbackQueryHandler(anime_callback, pattern=r"^anime_"))
    app.add_handler(CallbackQueryHandler(movie_callback, pattern=r"^movie_"))
    app.add_handler(CallbackQueryHandler(movie_favorite_callback, pattern=r"^moviefav_"))
    app.add_handler(CallbackQueryHandler(favorite_callback, pattern=r"^favorite_"))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_menu))

    print("LUXVERSE запущен!")
    app.run_polling()


if __name__ == "__main__":
    main()
