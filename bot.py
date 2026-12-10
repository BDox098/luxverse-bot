import os
import re
import html
import httpx
from telegram import Update, ReplyKeyboardMarkup, InlineKeyboardMarkup, InlineKeyboardButton
from telegram.ext import (
    Application, CommandHandler, MessageHandler,
    CallbackQueryHandler, ContextTypes, filters
)
from database import init_db, save_user, add_favorite, get_favorites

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
    if not favorites:
        await update.message.reply_text(
            "⭐ Пока в избранном ничего нет. Открой карточку аниме и нажми «Добавить в избранное».",
            reply_markup=menu
        )
        return

    lines = ["⭐ ТВОЁ ИЗБРАННОЕ:\n"]
    for index, (anime_id, title) in enumerate(favorites, start=1):
        lines.append(f"{index}. {title} (ID: {anime_id})")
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
        "🎬 Фильмы": "🎬 Раздел фильмов скоро появится!",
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
    app.add_handler(CallbackQueryHandler(favorite_callback, pattern=r"^favorite_"))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_menu))

    print("LUXVERSE запущен!")
    app.run_polling()


if __name__ == "__main__":
    main()
