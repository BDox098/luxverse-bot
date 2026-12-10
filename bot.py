import os
import re
import html
from urllib.parse import quote
import httpx
from telegram import Update, ReplyKeyboardMarkup, InlineKeyboardMarkup, InlineKeyboardButton, KeyboardButton, WebAppInfo
from telegram.ext import (
    Application, CommandHandler, MessageHandler,
    CallbackQueryHandler, ContextTypes, filters
)
from database import init_db, save_user, add_favorite, get_favorites, add_movie_favorite, get_movie_favorites

WEBAPP_URL = "https://bdox098.github.io/luxverse-bot/"

keyboard = [
    [KeyboardButton("🌌 Открыть LUXVERSE", web_app=WebAppInfo(url=WEBAPP_URL))],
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


WIKIDATA_API = "https://www.wikidata.org/w/api.php"
WIKIDATA_HEADERS = {
    "User-Agent": "LUXVERSEBot/1.0 (https://github.com/BDox098/luxverse-bot)",
    "Accept": "application/json"
}


async def wikidata_request(params):
    async with httpx.AsyncClient(timeout=30, headers=WIKIDATA_HEADERS) as client:
        response = await client.get(WIKIDATA_API, params=params)
        if response.status_code != 200:
            raise RuntimeError(
                f"Wikidata вернула HTTP {response.status_code}: {response.text[:300]}"
            )
        try:
            return response.json()
        except ValueError as error:
            raise RuntimeError(f"Wikidata вернула некорректный JSON: {response.text[:300]}") from error


async def show_movies(update: Update):
    await update.message.reply_text(
        "🎬 Введи название фильма для поиска в открытой базе Wikidata:",
        reply_markup=menu
    )


async def search_movies(update: Update, search_text: str):
    try:
        data = await wikidata_request({
            "action": "wbsearchentities",
            "search": search_text,
            "language": "ru",
            "uselang": "ru",
            "type": "item",
            "limit": 10,
            "format": "json"
        })
        results = data.get("search", [])
        film_words = ("фильм", "кинофильм", "мультфильм", "короткометраж")
        films = [
            item for item in results
            if any(word in (item.get("description") or "").lower() for word in film_words)
        ]

        if not films:
            await update.message.reply_text(
                "😕 Не нашёл фильм с таким названием. Попробуй другое название или напиши его по-английски.",
                reply_markup=menu
            )
            return

        buttons = []
        for item in films[:8]:
            title = item.get("label") or item["id"]
            year = ""
            description = item.get("description") or ""
            match = re.search(r"\b(18|19|20)\d{2}\b", description)
            if match:
                year = f" ({match.group(0)})"
            buttons.append([InlineKeyboardButton(
                f"🎬 {title[:38]}{year}",
                callback_data=f"movie_{item['id']}"
            )])

        await update.message.reply_text(
            f"🔎 Результаты поиска: {search_text}\nВыбери фильм:",
            reply_markup=InlineKeyboardMarkup(buttons)
        )
    except Exception as error:
        print("Ошибка поиска Wikidata:", type(error).__name__, str(error))
        await update.message.reply_text(
            "Не удалось выполнить поиск. Попробуй позже.",
            reply_markup=menu
        )


async def get_wikidata_entity(entity_id: str):
    data = await wikidata_request({
        "action": "wbgetentities",
        "ids": entity_id,
        "languages": "ru|en",
        "props": "labels|descriptions|claims|sitelinks",
        "format": "json"
    })
    entity = data.get("entities", {}).get(entity_id, {})
    if "missing" in entity:
        raise RuntimeError("Фильм не найден в Wikidata")
    return entity


def wikidata_claim_value(entity, property_id):
    claims = entity.get("claims", {}).get(property_id, [])
    if not claims:
        return None
    value = claims[0].get("mainsnak", {}).get("datavalue", {}).get("value")
    return value


async def show_movie_card(query, movie_id: str):
    entity = await get_wikidata_entity(movie_id)
    labels = entity.get("labels", {})
    descriptions = entity.get("descriptions", {})
    title = (labels.get("ru") or labels.get("en") or {}).get("value", movie_id)
    description = (descriptions.get("ru") or descriptions.get("en") or {}).get(
        "value", "Описание пока отсутствует."
    )

    date_value = wikidata_claim_value(entity, "P577")
    year = ""
    if isinstance(date_value, dict):
        date_match = re.match(r"[+]?([0-9]{4})", date_value.get("time", ""))
        if date_match:
            year = date_match.group(1)

    # Жанры: P136 (genre) в Wikidata.
    genre_ids = []
    for claim in entity.get("claims", {}).get("P136", []):
        value = claim.get("mainsnak", {}).get("datavalue", {}).get("value", {})
        genre_id = value.get("id") if isinstance(value, dict) else None
        if genre_id and genre_id not in genre_ids:
            genre_ids.append(genre_id)

    genres = []
    if genre_ids:
        genre_data = await wikidata_request({
            "action": "wbgetentities",
            "ids": "|".join(genre_ids[:8]),
            "languages": "ru|en",
            "props": "labels",
            "format": "json"
        })
        for genre_id in genre_ids[:8]:
            genre_labels = genre_data.get("entities", {}).get(genre_id, {}).get("labels", {})
            genre_name = (genre_labels.get("ru") or genre_labels.get("en") or {}).get("value")
            if genre_name:
                genres.append(genre_name)

    # Оценка P444 показывается только тогда, когда она есть в источнике.
    rating_value = wikidata_claim_value(entity, "P444")
    rating = rating_value if isinstance(rating_value, str) else None

    # P3383 — постер фильма; P18 — дополнительное изображение, если постера нет.
    image_value = wikidata_claim_value(entity, "P3383") or wikidata_claim_value(entity, "P18")
    image_url = None
    image_page_url = None
    if isinstance(image_value, str) and image_value.strip():
        filename = image_value.replace(" ", "_")
        encoded_filename = quote(filename, safe="")
        image_url = f"https://commons.wikimedia.org/wiki/Special:FilePath/{encoded_filename}"
        image_page_url = f"https://commons.wikimedia.org/wiki/File:{encoded_filename}"

    caption = f"🎬 {title}"
    if year:
        caption += f" ({year})"
    if rating:
        caption += f"\n⭐ Оценка: {rating}"
    if genres:
        caption += f"\n🏷 Жанры: {', '.join(genres)}"
    caption += f"\n\n📖 {description}"
    caption += "\n\nℹ️ Данные о фильме: Wikidata (CC0). Изображение: Wikimedia Commons."
    buttons = [
        [InlineKeyboardButton("⭐ Добавить в избранное", callback_data=f"moviefav_{movie_id}")],
        [InlineKeyboardButton("🌐 Открыть источник", url=f"https://www.wikidata.org/wiki/{movie_id}")]
    ]
    if image_page_url:
        buttons.append([InlineKeyboardButton("🖼 Источник изображения", url=image_page_url)])
    sitelinks = entity.get("sitelinks", {})
    if "ruwiki" in sitelinks:
        buttons.append([InlineKeyboardButton(
            "📚 Статья в Википедии",
            url=f"https://ru.wikipedia.org/wiki/{sitelinks['ruwiki']['title'].replace(' ', '_')}"
        )])

    keyboard_markup = InlineKeyboardMarkup(buttons)
    if image_url:
        await query.message.reply_photo(
            photo=image_url,
            caption=caption[:1000],
            reply_markup=keyboard_markup
        )
    else:
        await query.message.reply_text(
            caption[:4000],
            reply_markup=keyboard_markup,
            disable_web_page_preview=True
        )


async def movie_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    movie_id = query.data.replace("movie_", "", 1)
    try:
        await show_movie_card(query, movie_id)
    except Exception as error:
        print("Ошибка карточки фильма:", repr(error))
        await query.message.reply_text("Не удалось открыть карточку фильма. Попробуй позже.")


async def movie_favorite_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    movie_id = query.data.replace("moviefav_", "", 1)
    try:
        entity = await get_wikidata_entity(movie_id)
        labels = entity.get("labels", {})
        title = (labels.get("ru") or labels.get("en") or {}).get("value", movie_id)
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

    menu_sections = [
        "🎌 Аниме", "🎬 Фильмы", "📺 Сериалы",
        "📚 Манга", "📖 Книги", "🔎 Поиск",
        "⭐ Моя библиотека", "👤 Профиль"
    ]
    if context.user_data.get("waiting_for_movie_search"):
        if section not in menu_sections:
            context.user_data["waiting_for_movie_search"] = False
            await search_movies(update, section)
            return
        context.user_data["waiting_for_movie_search"] = False

    if context.user_data.get("waiting_for_anime_search"):
        if section not in menu_sections:
            context.user_data["waiting_for_anime_search"] = False
            await search_anime(update, section)
            return
        context.user_data["waiting_for_anime_search"] = False

    if section == "🎌 Аниме":
        await show_anime(update)
        return

    if section == "🎬 Фильмы":
        context.user_data["waiting_for_movie_search"] = True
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
