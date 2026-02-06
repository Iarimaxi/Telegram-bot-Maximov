import logging
import sqlite3
import random
import datetime
import pytz
import os
import time
import traceback
from logging.handlers import TimedRotatingFileHandler
from telegram import Update, ReplyKeyboardMarkup, InlineKeyboardButton, InlineKeyboardMarkup, ParseMode
from telegram.ext import Updater, CommandHandler, CallbackContext, MessageHandler, Filters, ConversationHandler, \
    CallbackQueryHandler
import telegram.error
import config

# Настройки из конфига
TOKEN = config.TOKEN
DB_PATH = config.DB_PATH
TIMEZONE = config.TIMEZONE
LOG_FILE = config.LOG_FILE
IMAGE_FOLDER = config.IMAGE_FOLDER
DEFAULT_IMAGE = config.DEFAULT_IMAGE
IMAGE_EXTENSION = config.IMAGE_EXTENSION
LOG_LEVEL = config.LOG_LEVEL
LOG_DAYS = config.LOG_DAYS
ADMIN_ID = config.ADMIN_ID
SUBSCRIPTION_ENABLED = config.SUBSCRIPTION_ENABLED
CHANNELS = config.CHANNELS
BROADCAST_ENABLED = config.BROADCAST_ENABLED
FEEDBACK_ENABLED = config.FEEDBACK_ENABLED

# Настройка логирования
logger = logging.getLogger()
logger.setLevel(LOG_LEVEL)
current_date = datetime.datetime.now(pytz.UTC).strftime("%Y-%m-%d")
log_filename = f"{LOG_FILE}_{current_date}.log"
handler = TimedRotatingFileHandler(log_filename, when="midnight", interval=1, backupCount=LOG_DAYS, utc=True)
handler.setFormatter(logging.Formatter("%(asctime)s - %(levelname)s - %(message)s"))
handler.suffix = "_%Y-%m-%d.log"
logger.handlers = []
logger.addHandler(handler)
logging.info("Bot starting...")

# Подключение к базе данных
try:
    db_connection = sqlite3.connect(DB_PATH, check_same_thread=False)
    db_cursor = db_connection.cursor()
    db_cursor.execute("""
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            notify_time TEXT DEFAULT '09:00',
            last_verb_id INTEGER DEFAULT 0,
            last_sent TEXT,
            level TEXT DEFAULT 'Medium',
            nickname TEXT,
            last_20_verb_index INTEGER DEFAULT 0
        )
    """)
    db_cursor.execute("""
        CREATE TABLE IF NOT EXISTS stats (
            user_id INTEGER,
            test_type TEXT,
            date TEXT,
            correct_answers INTEGER,
            total_questions INTEGER,
            PRIMARY KEY (user_id, test_type, date)
        )
    """)
    db_cursor.execute("""
        CREATE TABLE IF NOT EXISTS interactions (
            user_id INTEGER,
            action TEXT,
            timestamp TEXT,
            PRIMARY KEY (user_id, timestamp)
        )
    """)
    db_cursor.execute("UPDATE users SET level = 'Easy' WHERE level = 'Low'")
    db_connection.commit()
    logging.info("Database tables initialized: users, stats, interactions; 'Low' updated to 'Easy'")
except Exception as e:
    logging.critical(f"Failed to connect to database: {e}")
    raise

# Инициализация бота
updater = Updater(TOKEN, use_context=True)
dispatcher = updater.dispatcher

# Состояния для ConversationHandler
SET_TIME = 1
SET_LEVEL = 2
TEST_QUESTIONS = 4
SETTINGS = 5
SET_NICKNAME = 6
TEST_VARIANTS = 7
TEST_SENTENCE = 8
TEST_MENU = 10
FEEDBACK = 11
BROADCAST_TEXT = 12
BROADCAST_DELAY = 13
SUBSCRIPTION_TOGGLE = 14
SUBSCRIPTION_CHANNEL = 15
REPLY_TO_FEEDBACK = 16


# Клавиатуры
def get_main_menu(is_admin=False):
    keyboard = [
        ["Отправить глагол", "Отправить 20 глаголов"],
        ["Тест", "Статистика"],
        ["Настройки", "Обратная связь"],
    ]
    if is_admin:
        admin_row = []
        if BROADCAST_ENABLED:
            admin_row.append("Отправить пост")
        admin_row.append("Статистика бота")
        if BROADCAST_ENABLED:
            admin_row.append("Подписка на канал")
        keyboard.append(admin_row)
    logging.info(f"Building menu: FEEDBACK_ENABLED={FEEDBACK_ENABLED}, is_admin={is_admin}")
    return ReplyKeyboardMarkup(keyboard, resize_keyboard=True)


settings_keyboard = [
    ["Настройка времени", "Выбрать уровень"],
    ["Назад"]
]
settings_menu = ReplyKeyboardMarkup(settings_keyboard, resize_keyboard=True)

test_keyboard = [
    ["Пройти тест с вопросами", "Пройти тест с вариантами"],
    ["Собери предложение", "Назад"]
]
test_menu = ReplyKeyboardMarkup(test_keyboard, resize_keyboard=True)

level_keyboard = ReplyKeyboardMarkup([["Easy", "Medium"], ["Hard"]], one_time_keyboard=True, resize_keyboard=True)


### 1️⃣ Старт и запрос псевдонима ###
def start(update: Update, context: CallbackContext):
    user_id = update.message.chat_id
    is_admin = user_id == ADMIN_ID
    logging.info(f"Start called for user_id={user_id}, is_admin={is_admin}")
    try:
        if SUBSCRIPTION_ENABLED:
            channel_name, channel_link = CHANNELS[0]
            channel_id = channel_link.split('/')[-1]
            member = context.bot.get_chat_member(chat_id=channel_id, user_id=user_id)
            if member.status not in ["member", "administrator", "creator"]:
                keyboard = [[InlineKeyboardButton("Подписаться", url=channel_link)],
                            [InlineKeyboardButton("Проверить подписку", callback_data="check_subscription")]]
                reply_markup = InlineKeyboardMarkup(keyboard)
                update.message.reply_text(
                    f"Привет! 👋 Чтобы использовать этого бота, подпишись на канал: {channel_name} ({channel_id})\n"
                    "После подписки нажми 'Проверить подписку'.",
                    reply_markup=reply_markup
                )
                return SET_NICKNAME

        db_cursor.execute("SELECT nickname FROM users WHERE user_id = ?", (user_id,))
        result = db_cursor.fetchone()
        if result and result[0]:
            welcome_message = (
                f"Привет, {result[0]}! 👋\n\n"
                "Я — бот, который поможет тебе выучить неправильные глаголы английского языка! "
                "Вот что я умею:\n"
                "📚 *Отправить глагол*: Покажу случайный глагол с формами, переводом, примерами и картинкой.\n"
                "📚 *Отправить 20 глаголов*: Пришлю 20 глаголов (Infinitive, Past Simple, перевод) в алфавитном порядке, а потом случайно.\n"
                "🧠 *Тест*: Предлагаю три разных теста для проверки знаний (подробности — в разделе 'Тест').\n"
                "📊 *Статистика*: Покажу твои результаты и топ-10 игроков.\n"
                "⚙️ *Настройки*: Можно выбрать время для ежедневных глаголов и уровень сложности.\n"
                "✍️ *Отправить свой глагол*: Напиши мне глагол (например, 'go'), и я пришлю его карточку.\n\n"
                "Чтобы всё работало как надо, зайди в *Настройки* и выбери:\n"
                "- *Время*: Когда я буду присылать тебе глагол каждый день (например, 09:00).\n"
                "- *Уровень сложности*: Easy (лёгкие), Medium (средние) или Hard (все глаголы).\n\n"
                "Готов начать? Выбирай любую кнопку ниже!"
            )
            update.message.reply_text(welcome_message, reply_markup=get_main_menu(is_admin),
                                      parse_mode=ParseMode.MARKDOWN)
        else:
            update.message.reply_text(
                "Привет! 👋 Я бот для изучения неправильных глаголов английского языка. "
                "Чтобы начать, придумай себе псевдоним — он будет виден в таблице лидеров. Введи его ниже:"
            )
            return SET_NICKNAME
    except telegram.error.BadRequest as e:
        logging.error(f"Error checking subscription for user {user_id}: {e}")
        update.message.reply_text("Ошибка проверки подписки. Убедись, что канал существует и я админ там!")
        return ConversationHandler.END
    except sqlite3.Error as e:
        logging.error(f"Database error in start: {e}")
        update.message.reply_text("Ошибка базы данных.")
        return ConversationHandler.END


def check_subscription(update: Update, context: CallbackContext):
    query = update.callback_query
    user_id = query.message.chat_id
    query.answer()
    try:
        channel_name, channel_link = CHANNELS[0]
        channel_id = channel_link.split('/')[-1]
        member = context.bot.get_chat_member(chat_id=channel_id, user_id=user_id)
        if member.status in ["member", "administrator", "creator"]:
            query.edit_message_text(
                "✅ Ты подписан! Теперь введи свой псевдоним для начала:"
            )
            return SET_NICKNAME
        else:
            query.edit_message_text(
                f"❌ Ты ещё не подписан на {channel_name} ({channel_id}). Подпишись и попробуй снова!",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("Подписаться", url=channel_link)],
                    [InlineKeyboardButton("Проверить подписку", callback_data="check_subscription")]
                ])
            )
            return SET_NICKNAME
    except telegram.error.BadRequest as e:
        logging.error(f"Error re-checking subscription for user {user_id}: {e}")
        query.edit_message_text("Ошибка проверки. Убедись, что я админ в канале!")
        return ConversationHandler.END


def save_nickname(update: Update, context: CallbackContext):
    user_id = update.message.chat_id
    nickname = update.message.text.strip()
    if not nickname:
        update.message.reply_text("Псевдоним не может быть пустым. Введи ещё раз:")
        return SET_NICKNAME
    db_cursor.execute("""
        INSERT INTO users (user_id, nickname)
        VALUES (?, ?)
        ON CONFLICT(user_id) DO UPDATE SET nickname=excluded.nickname
    """, (user_id, nickname))
    db_connection.commit()
    welcome_message = (
        f"Отлично, {nickname}! 👋\n\n"
        "Я — бот, который поможет тебе выучить неправильные глаголы английского языка! "
        "Вот что я умею:\n"
        "📚 *Отправить глагол*: Покажу случайный глагол с формами, переводом, примерами и картинкой.\n"
        "📚 *Отправить 20 глаголов*: Пришлю 20 глаголов (Infinitive, Past Simple, перевод) в алфавитном порядке, а потом случайно.\n"
        "🧠 *Тест*: Предлагаю три разных теста для проверки знаний (подробности — в разделе 'Тест').\n"
        "📊 *Статистика*: Покажу твои результаты и топ-10 игроков.\n"
        "⚙️ *Настройки*: Можно выбрать время для ежедневных глаголов и уровень сложности.\n"
        "✍️ *Отправить свой глагол*: Напиши мне глагол (например, 'go'), и я пришлю его карточку.\n\n"
        "Чтобы всё работало как надо, зайди в *Настройки* и выбери:\n"
        "- *Время*: Когда я буду присылать тебе глагол каждый день (например, 09:00).\n"
        "- *Уровень сложности*: Easy (лёгкие), Medium (средние) или Hard (все глаголы).\n\n"
        "Готов начать? Выбирай любую кнопку ниже!"
    )
    update.message.reply_text(welcome_message, reply_markup=get_main_menu(user_id == ADMIN_ID),
                              parse_mode=ParseMode.MARKDOWN)
    return ConversationHandler.END


### 2️⃣ Настройки ###
def settings(update: Update, context: CallbackContext):
    user_id = update.message.chat_id
    now = datetime.datetime.now(pytz.timezone(TIMEZONE)).strftime("%Y-%m-%d %H:%M:%S")
    db_cursor.execute("""
        INSERT OR IGNORE INTO interactions (user_id, action, timestamp)
        VALUES (?, 'button_press', ?)
    """, (user_id, now))
    db_connection.commit()
    update.message.reply_text(
        "⚙️ *Настройки*\n\n"
        "Здесь ты можешь настроить, как я буду с тобой работать:\n"
        "- *Настройка времени*: Укажи, когда я буду присылать тебе глагол каждый день (например, 09:00 по UTC+3).\n"
        "- *Выбрать уровень*: Выбери сложность глаголов:\n"
        "  • Easy — только лёгкие и частые глаголы.\n"
        "  • Medium — лёгкие и средние по сложности.\n"
        "  • Hard — все глаголы, включая редкие.\n"
        "- *Назад*: Вернуться в главное меню.\n\n"
        "Что хочешь поменять?",
        reply_markup=settings_menu,
        parse_mode=ParseMode.MARKDOWN
    )
    return SETTINGS


def settings_handler(update: Update, context: CallbackContext):
    choice = update.message.text.strip()
    if choice == "Настройка времени":
        return set_time(update, context)
    elif choice == "Выбрать уровень":
        return set_level(update, context)
    elif choice == "Назад":
        update.message.reply_text("Возвращаемся в главное меню.",
                                  reply_markup=get_main_menu(update.message.chat_id == ADMIN_ID))
        return ConversationHandler.END
    else:
        update.message.reply_text("Выбери одну из кнопок ниже:", reply_markup=settings_menu)
        return SETTINGS


def set_time(update: Update, context: CallbackContext):
    update.message.reply_text(
        "⏰ Укажи время в формате ЧЧ:ММ (по UTC+3, московское время), когда я буду присылать тебе глагол каждый день. "
        "Например, 09:00 или 18:30."
    )
    return SET_TIME


def save_time(update: Update, context: CallbackContext):
    user_id = update.message.chat_id
    new_time = update.message.text.strip()
    try:
        parsed_time = datetime.datetime.strptime(new_time, "%H:%M")
        normalized_time = parsed_time.strftime("%H:%M")
    except ValueError:
        update.message.reply_text("❌ Неверный формат! Введи время в формате ЧЧ:ММ, например, 09:00.",
                                  reply_markup=settings_menu)
        return SET_TIME
    db_cursor.execute("""
        INSERT INTO users (user_id, notify_time)
        VALUES (?, ?)
        ON CONFLICT(user_id) DO UPDATE SET notify_time=excluded.notify_time
    """, (user_id, normalized_time))
    db_connection.commit()
    logging.info(f"User {user_id} set notify_time to {normalized_time}")
    update.message.reply_text(
        f"✅ Отлично! Теперь я буду присылать тебе глагол каждый день в {normalized_time} (UTC+3).",
        reply_markup=settings_menu)
    return SETTINGS


def set_level(update: Update, context: CallbackContext):
    update.message.reply_text(
        "🎯 Выбери уровень сложности:\n"
        "- *Easy*: Только лёгкие и самые частые глаголы (для начинающих).\n"
        "- *Medium*: Лёгкие и средние по сложности глаголы (для продолжающих).\n"
        "- *Hard*: Все глаголы, включая редкие и сложные (для профи).\n\n"
        "Какой уровень тебе подходит?",
        reply_markup=level_keyboard
    )
    return SET_LEVEL


def save_level(update: Update, context: CallbackContext):
    user_id = update.message.chat_id
    new_level = update.message.text.strip()
    if new_level not in ["Easy", "Medium", "Hard"]:
        update.message.reply_text("❌ Выбери один из уровней: Easy, Medium или Hard.", reply_markup=level_keyboard)
        return SET_LEVEL
    db_cursor.execute("""
        INSERT INTO users (user_id, level)
        VALUES (?, ?)
        ON CONFLICT(user_id) DO UPDATE SET level=excluded.level
    """, (user_id, new_level))
    db_connection.commit()
    update.message.reply_text(
        f"✅ Уровень сложности установлен: {new_level}. Теперь глаголы и тесты будут соответствовать этому уровню!",
        reply_markup=settings_menu)
    return SETTINGS


### 3️⃣ Отправка глагола ###
def send_verb(update: Update, context: CallbackContext):
    user_id = update.message.chat_id
    now = datetime.datetime.now(pytz.timezone(TIMEZONE)).strftime("%Y-%m-%d %H:%M:%S")
    db_cursor.execute("""
        INSERT OR IGNORE INTO interactions (user_id, action, timestamp)
        VALUES (?, 'button_press', ?)
    """, (user_id, now))
    db_connection.commit()
    logging.info(f"Sending verb to user {user_id}")
    db_cursor.execute("SELECT level FROM users WHERE user_id = ?", (user_id,))
    result = db_cursor.fetchone()
    user_level = result[0] if result else "Medium"

    frequency_filter = {"Easy": "'Easy'", "Medium": "'Easy', 'Medium'", "Hard": "'Easy', 'Medium', 'Hard'"}
    query = f"""
        SELECT "Infinitive", "Past Simple Active", "Past Participle", 
               "Transcription", "Transcription.1", "Transcription.2", 
               "Translation", "Pronunciation Hint", "Description", 
               "Infinitive Example", "Past Simple Example", "Past Participle Example", "Image URL"
        FROM verbs WHERE "Frequency" IN ({frequency_filter[user_level]}) ORDER BY RANDOM() LIMIT 1
    """
    db_cursor.execute(query)
    verb = db_cursor.fetchone()

    if not verb:
        update.message.reply_text("❌ Ошибка: Глаголы не найдены.", reply_markup=get_main_menu(user_id == ADMIN_ID))
        logging.warning(f"No verbs found for user {user_id}")
        return

    infinitive, past_simple, past_participle, transcription_infinitive, transcription_past_simple, transcription_past_participle, translation, pronunciation_hint, description, infinitive_example, past_simple_example, past_participle_example, image_url = verb
    message = (
        f"📖 *Глагол (Уровень: {user_level})*\n\n"
        f"🔹 *Infinitive:* *{infinitive}* [{transcription_infinitive}]\n"
        f"🔹 *Past Simple:* *{past_simple}* [{transcription_past_simple}]\n"
        f"🔹 *Past Participle:* *{past_participle}* [{transcription_past_participle}]\n"
        f"🔹 *Перевод:* {translation}\n"
        f"🔹 *Произношение:* {pronunciation_hint}\n"
        f"🔹 *Описание:* {description}\n"
        f"🔹 *Примеры:*\n{infinitive_example}\n{past_simple_example}\n{past_participle_example}"
    )

    image_filename = image_url if image_url else ""
    if image_url and not image_filename.endswith(IMAGE_EXTENSION):
        image_filename += IMAGE_EXTENSION
    image_path = os.path.join(IMAGE_FOLDER, image_filename)
    if not os.path.exists(image_path):
        image_path = os.path.join(IMAGE_FOLDER, DEFAULT_IMAGE)

    if os.path.exists(image_path):
        with open(image_path, 'rb') as photo:
            context.bot.send_photo(chat_id=user_id, photo=photo, caption=message, parse_mode=ParseMode.MARKDOWN,
                                   reply_markup=get_main_menu(user_id == ADMIN_ID))
    else:
        context.bot.send_message(chat_id=user_id, text=message, parse_mode=ParseMode.MARKDOWN,
                                 reply_markup=get_main_menu(user_id == ADMIN_ID))


### 4️⃣ Обработка пользовательского глагола ###
def handle_user_verb(update: Update, context: CallbackContext):
    user_id = update.message.chat_id
    user_input = update.message.text.strip().lower()

    db_cursor.execute("""
        SELECT "Infinitive", "Past Simple Active", "Past Participle", 
               "Transcription", "Transcription.1", "Transcription.2", 
               "Translation", "Pronunciation Hint", "Description", 
               "Infinitive Example", "Past Simple Example", "Past Participle Example", "Image URL"
        FROM verbs WHERE LOWER("Infinitive") = ?
    """, (user_input,))
    verb = db_cursor.fetchone()

    if verb:
        infinitive, past_simple, past_participle, transcription_infinitive, transcription_past_simple, transcription_past_participle, translation, pronunciation_hint, description, infinitive_example, past_simple_example, past_participle_example, image_url = verb
        message = (
            f"📖 *Глагол: {infinitive}*\n\n"
            f"🔹 *Infinitive:* *{infinitive}* [{transcription_infinitive}]\n"
            f"🔹 *Past Simple:* *{past_simple}* [{transcription_past_simple}]\n"
            f"🔹 *Past Participle:* *{past_participle}* [{transcription_past_participle}]\n"
            f"🔹 *Перевод:* {translation}\n"
            f"🔹 *Произношение:* {pronunciation_hint}\n"
            f"🔹 *Описание:* {description}\n"
            f"🔹 *Примеры:*\n{infinitive_example}\n{past_simple_example}\n{past_participle_example}"
        )

        image_filename = image_url if image_url else ""
        if image_url and not image_filename.endswith(IMAGE_EXTENSION):
            image_filename += IMAGE_EXTENSION
        image_path = os.path.join(IMAGE_FOLDER, image_filename)
        if not os.path.exists(image_path):
            image_path = os.path.join(IMAGE_FOLDER, DEFAULT_IMAGE)

        if os.path.exists(image_path):
            with open(image_path, 'rb') as photo:
                context.bot.send_photo(chat_id=user_id, photo=photo, caption=message, parse_mode=ParseMode.MARKDOWN,
                                       reply_markup=get_main_menu(user_id == ADMIN_ID))
        else:
            context.bot.send_message(chat_id=user_id, text=message, parse_mode=ParseMode.MARKDOWN,
                                     reply_markup=get_main_menu(user_id == ADMIN_ID))
    else:
        update.message.reply_text(
            "❌ Такого глагола в моей базе нет. Попробуй другой или нажми 'Отправить глагол', чтобы я выбрал случайный!",
            reply_markup=get_main_menu(user_id == ADMIN_ID)
        )


### 5️⃣ Отправка 20 глаголов ###
def send_20_verbs(update: Update, context: CallbackContext):
    user_id = update.message.chat_id
    now = datetime.datetime.now(pytz.timezone(TIMEZONE)).strftime("%Y-%m-%d %H:%M:%S")
    db_cursor.execute("""
        INSERT OR IGNORE INTO interactions (user_id, action, timestamp)
        VALUES (?, 'button_press', ?)
    """, (user_id, now))
    db_connection.commit()
    logging.info(f"Sending 20 verbs to user {user_id}")
    db_cursor.execute("SELECT level, last_20_verb_index FROM users WHERE user_id = ?", (user_id,))
    result = db_cursor.fetchone()
    user_level = result[0] if result else "Medium"
    last_index = result[1] if result and result[1] is not None else 0

    frequency_filter = {"Easy": "'Easy'", "Medium": "'Easy', 'Medium'", "Hard": "'Easy', 'Medium', 'Hard'"}
    query = f"""
        SELECT "Infinitive", "Past Simple Active", "Past Participle", "Translation"
        FROM verbs WHERE "Frequency" IN ({frequency_filter[user_level]})
        ORDER BY "Infinitive"
    """
    db_cursor.execute(query)
    all_verbs = db_cursor.fetchall()

    if not all_verbs:
        update.message.reply_text("❌ Ошибка: Глаголы не найдены.", reply_markup=get_main_menu(user_id == ADMIN_ID))
        logging.warning(f"No verbs found for 20 verbs request by user {user_id}")
        return

    total_verbs = len(all_verbs)
    if last_index < total_verbs:
        verbs_to_send = all_verbs[last_index:last_index + 20]
        new_index = min(last_index + 20, total_verbs)
    else:
        verbs_to_send = random.sample(all_verbs, min(20, total_verbs))
        new_index = last_index

    message = "📚 *20 глаголов*:\n\n"
    for infinitive, past_simple, past_participle, translation in verbs_to_send:
        message += f"🔹 *{infinitive}* — *{past_simple}* — *{past_participle}* — {translation}\n"

    update.message.reply_text(message, parse_mode=ParseMode.MARKDOWN, reply_markup=get_main_menu(user_id == ADMIN_ID))

    db_cursor.execute("""
        INSERT INTO users (user_id, last_20_verb_index)
        VALUES (?, ?)
        ON CONFLICT(user_id) DO UPDATE SET last_20_verb_index=excluded.last_20_verb_index
    """, (user_id, new_index))
    db_connection.commit()
    logging.info(f"Sent 20 verbs to user {user_id}, new index: {new_index}")


### 6️⃣ Тесты ###
def test(update: Update, context: CallbackContext):
    user_id = update.message.chat_id
    now = datetime.datetime.now(pytz.timezone(TIMEZONE)).strftime("%Y-%m-%d %H:%M:%S")
    db_cursor.execute("""
        INSERT OR IGNORE INTO interactions (user_id, action, timestamp)
        VALUES (?, 'button_press', ?)
    """, (user_id, now))
    db_connection.commit()
    logging.info(f"User {user_id} requested test menu")
    try:
        message = (
            "🧠 Тесты\n\n"
            "Проверь свои знания глаголов! Есть три теста по 5 вопросов:\n\n"
            "Тест с вопросами\n"
            "Пример: 'Какая форма у go в Past Simple?' — пиши ответ.\n"
            "Тест с вариантами\n"
            "Пример: 'write' — выбери из 'wrote', 'writed', 'written'.\n"
            "Собери предложение\n"
            "Пример: 'He ___ (write) a letter' — вставь форму.\n\n"
            "Выбери тест или нажми 'Назад':"
        )
        update.message.reply_text(
            message,
            reply_markup=test_menu
        )
        return TEST_MENU
    except telegram.error.BadRequest as e:
        logging.error(f"BadRequest in test for user {user_id}: {e}")
        update.message.reply_text(
            "Ошибка при загрузке тестов. Попробуй позже!",
            reply_markup=get_main_menu(user_id == ADMIN_ID)
        )
        return ConversationHandler.END


def test_handler(update: Update, context: CallbackContext):
    choice = update.message.text.strip()
    if choice == "Пройти тест с вопросами":
        return start_test_questions(update, context)
    elif choice == "Пройти тест с вариантами":
        return start_test_variants(update, context)
    elif choice == "Собери предложение":
        return start_test_sentence(update, context)
    elif choice == "Назад":
        context.user_data.clear()
        update.message.reply_text("Возвращаемся в главное меню.",
                                  reply_markup=get_main_menu(update.message.chat_id == ADMIN_ID))
        return ConversationHandler.END
    else:
        update.message.reply_text("Выбери один из тестов или 'Назад':", reply_markup=test_menu)
        return TEST_MENU


def start_test_questions(update: Update, context: CallbackContext):
    user_id = update.message.chat_id
    db_cursor.execute("SELECT level FROM users WHERE user_id = ?", (user_id,))
    result = db_cursor.fetchone()
    user_level = result[0] if result else "Medium"

    frequency_filter = {"Easy": "'Easy'", "Medium": "'Easy', 'Medium'", "Hard": "'Easy', 'Medium', 'Hard'"}
    query = f"""
        SELECT "Test Question", "Answer"
        FROM verbs WHERE "Frequency" IN ({frequency_filter[user_level]}) ORDER BY RANDOM() LIMIT 5
    """
    db_cursor.execute(query)
    test_questions = db_cursor.fetchall()

    if not test_questions:
        update.message.reply_text("❌ Ошибка: Вопросы не найдены.", reply_markup=get_main_menu(user_id == ADMIN_ID))
        return ConversationHandler.END

    context.user_data["test_questions"] = test_questions
    context.user_data["current_question"] = 0
    context.user_data["correct_answers"] = 0
    update.message.reply_text(
        f"🧠 *Тест с вопросами* (Уровень: {user_level})\n\n"
        "Я буду задавать вопросы о глаголах, например: 'Какая форма у go в Past Simple?' "
        "Твоя задача — написать правильный ответ (1-2 слова). Всего 5 вопросов. "
        "После каждого ответа я скажу, правильно или нет, а в конце покажу результат. "
        "Если захочешь выйти раньше, просто нажми 'Назад'. Готов? Вот первый вопрос:"
    )
    return ask_question_questions(update, context)


def ask_question_questions(update: Update, context: CallbackContext):
    if update.message and update.message.text == "Назад":
        context.user_data.clear()
        update.message.reply_text("Тест завершён. Возвращаемся в главное меню.",
                                  reply_markup=get_main_menu(update.message.chat_id == ADMIN_ID))
        return ConversationHandler.END

    test_questions = context.user_data["test_questions"]
    current_question = context.user_data["current_question"]

    if current_question >= len(test_questions):
        correct = context.user_data["correct_answers"]
        user_id = update.message.chat_id
        date = datetime.datetime.now(pytz.timezone(TIMEZONE)).strftime("%Y-%m-%d %H:%M:%S")
        db_cursor.execute("""
            INSERT INTO stats (user_id, test_type, date, correct_answers, total_questions)
            VALUES (?, 'questions', ?, ?, ?)
        """, (user_id, date, correct, len(test_questions)))
        db_connection.commit()
        update.message.reply_text(
            f"🎉 *Тест с вопросами завершен!*\n"
            f"Правильных ответов: {correct} из {len(test_questions)}.\n"
            "Результат записан в статистику. Хочешь попробовать ещё раз или выбрать другой тест?",
            reply_markup=get_main_menu(user_id == ADMIN_ID),
            parse_mode=ParseMode.MARKDOWN
        )
        context.user_data.clear()
        return ConversationHandler.END

    question = test_questions[current_question][0]
    update.message.reply_text(f"Вопрос: *{question}*", parse_mode=ParseMode.MARKDOWN)
    return TEST_QUESTIONS


def check_answer_questions(update: Update, context: CallbackContext):
    user_answer = update.message.text.strip().lower()
    if user_answer == "назад":
        context.user_data.clear()
        update.message.reply_text("Тест завершён. Возвращаемся в главное меню.",
                                  reply_markup=get_main_menu(update.message.chat_id == ADMIN_ID))
        return ConversationHandler.END

    test_questions = context.user_data["test_questions"]
    current_question = context.user_data["current_question"]

    correct_answer = test_questions[current_question][1].lower()
    correct_answers = correct_answer.split("/")

    if user_answer in correct_answers:
        context.user_data["correct_answers"] += 1
        update.message.reply_text("✅ *Правильно!* Идём дальше:", parse_mode=ParseMode.MARKDOWN)
    else:
        update.message.reply_text(f"❌ *Неправильно!* Верный ответ: *{correct_answer}*. Следующий вопрос:",
                                  parse_mode=ParseMode.MARKDOWN)

    context.user_data["current_question"] += 1
    return ask_question_questions(update, context)


def start_test_variants(update: Update, context: CallbackContext):
    user_id = update.message.chat_id
    db_cursor.execute("SELECT level FROM users WHERE user_id = ?", (user_id,))
    result = db_cursor.fetchone()
    user_level = result[0] if result else "Medium"

    frequency_filter = {"Easy": "'Easy'", "Medium": "'Easy', 'Medium'", "Hard": "'Easy', 'Medium', 'Hard'"}
    query = f"""
        SELECT "Infinitive", "Past Simple Active"
        FROM verbs WHERE "Frequency" IN ({frequency_filter[user_level]}) ORDER BY RANDOM() LIMIT 5
    """
    db_cursor.execute(query)
    test_verbs = db_cursor.fetchall()

    if not test_verbs or len(test_verbs) < 5:
        update.message.reply_text("❌ Ошибка: Недостаточно глаголов.", reply_markup=get_main_menu(user_id == ADMIN_ID))
        return ConversationHandler.END

    all_past_query = f"SELECT \"Past Simple Active\" FROM verbs WHERE \"Frequency\" IN ({frequency_filter[user_level]})"
    db_cursor.execute(all_past_query)
    all_past_simples = [row[0] for row in db_cursor.fetchall() if row and row[0]]

    questions = []
    for infinitive, past_simple in test_verbs:
        options = [past_simple]
        similar = [ps for ps in all_past_simples if ps != past_simple and ps[0] == past_simple[0]]
        if len(similar) >= 2:
            options.extend(random.sample(similar, 2))
        else:
            sorted_past = sorted(all_past_simples)
            idx = sorted_past.index(past_simple)
            nearby = []
            if idx > 0:
                nearby.append(sorted_past[idx - 1])
            if idx < len(sorted_past) - 1:
                nearby.append(sorted_past[idx + 1])
            options.extend(nearby[:2 - len(similar)])
            if len(options) < 3:
                remaining = [ps for ps in all_past_simples if ps not in options]
                options.extend(random.sample(remaining, 3 - len(options)))

        random.shuffle(options)
        questions.append((infinitive, past_simple, options))

    context.user_data["test_variants"] = questions
    context.user_data["current_question"] = 0
    context.user_data["correct_answers"] = 0
    update.message.reply_text(
        f"🧠 *Тест с вариантами* (Уровень: {user_level})\n\n"
        "Я буду показывать глагол в Infinitive (например, 'write') и три варианта ответа для Past Simple. "
        "Твоя задача — выбрать правильный вариант кнопкой (например, 'wrote'). Всего 5 вопросов. "
        "После каждого ответа я покажу, правильно ли ты выбрал, а в конце — общий результат. "
        "Если захочешь выйти раньше, нажми 'Назад'. Начинаем!"
    )
    return ask_question_variants(update, context)


def ask_question_variants(update: Update, context: CallbackContext):
    if update.message and update.message.text == "Назад":
        context.user_data.clear()
        update.message.reply_text("Тест завершён. Возвращаемся в главное меню.",
                                  reply_markup=get_main_menu(update.message.chat_id == ADMIN_ID))
        return ConversationHandler.END

    if update.callback_query:
        query = update.callback_query
        user_id = query.message.chat_id
        message = query.message
    else:
        user_id = update.message.chat_id
        message = update.message

    questions = context.user_data["test_variants"]
    current_question = context.user_data["current_question"]

    if current_question >= len(questions):
        correct = context.user_data["correct_answers"]
        date = datetime.datetime.now(pytz.timezone(TIMEZONE)).strftime("%Y-%m-%d %H:%M:%S")
        db_cursor.execute("""
            INSERT INTO stats (user_id, test_type, date, correct_answers, total_questions)
            VALUES (?, 'variants', ?, ?, ?)
        """, (user_id, date, correct, len(questions)))
        db_connection.commit()
        message.reply_text(
            f"🎉 *Тест с вариантами завершен!*\n"
            f"Правильных ответов: {correct} из {len(questions)}.\n"
            "Результат записан в статистику. Хочешь пройти ещё раз или выбрать другой тест?",
            reply_markup=get_main_menu(user_id == ADMIN_ID),
            parse_mode=ParseMode.MARKDOWN
        )
        context.user_data.clear()
        return ConversationHandler.END

    infinitive, past_simple, options = questions[current_question]
    keyboard = [
        [InlineKeyboardButton(opt, callback_data=f"var_{current_question}_{i}") for i, opt in enumerate(options)]]
    reply_markup = InlineKeyboardMarkup(keyboard)
    message.reply_text(f"Выбери Past Simple для *{infinitive}*:", reply_markup=reply_markup,
                       parse_mode=ParseMode.MARKDOWN)
    return TEST_VARIANTS


def check_answer_variants(update: Update, context: CallbackContext):
    query = update.callback_query
    user_id = query.message.chat_id
    query.answer()

    data = query.data.split("_")
    current_question = int(data[1])
    selected_option_idx = int(data[2])

    questions = context.user_data["test_variants"]
    infinitive, past_simple, options = questions[current_question]
    selected_answer = options[selected_option_idx]

    if selected_answer == past_simple:
        context.user_data["correct_answers"] += 1
        response = "✅ *Правильно!* Идём дальше:"
    else:
        response = f"❌ *Неправильно!* Правильный ответ: *{past_simple}*. Следующий вопрос:"

    query.edit_message_text(response, parse_mode=ParseMode.MARKDOWN)
    context.user_data["current_question"] += 1
    return ask_question_variants(update, context)


def start_test_sentence(update: Update, context: CallbackContext) -> int:
    user_id = update.message.chat_id
    db_cursor.execute("SELECT level FROM users WHERE user_id = ?", (user_id,))
    result = db_cursor.fetchone()
    user_level = result[0] if result else "Medium"

    frequency_filter = {"Easy": "'Easy'", "Medium": "'Easy', 'Medium'", "Hard": "'Easy', 'Medium', 'Hard'"}
    query = f"""
        SELECT "Infinitive", "Past Simple Active", "Past Participle",
               "Infinitive Example", "Past Simple Example", "Past Participle Example"
        FROM verbs WHERE "Frequency" IN ({frequency_filter[user_level]}) ORDER BY RANDOM() LIMIT 5
    """
    db_cursor.execute(query)
    test_sentences = db_cursor.fetchall()

    if not test_sentences:
        update.message.reply_text("❌ Ошибка: Предложения не найдены.", reply_markup=get_main_menu(user_id == ADMIN_ID))
        return ConversationHandler.END

    questions = []
    for verb in test_sentences:
        infinitive, past_simple, past_participle, inf_ex, ps_ex, pp_ex = verb
        forms = [infinitive, past_simple, past_participle]
        examples = [inf_ex, ps_ex, pp_ex]
        correct_idx = random.randint(0, 2)
        correct_form = forms[correct_idx]
        example = examples[correct_idx]
        question = example.replace(correct_form, "___ (" + infinitive + ")")
        questions.append((question, correct_form))

    context.user_data["test_sentences"] = questions
    context.user_data["current_question"] = 0
    context.user_data["correct_answers"] = 0

    message = (
        f"🧠 *Собери предложение* (Уровень: {user_level})\n\n"
        "Я покажу предложение с пропущенной формой глагола и укажу Infinitive в скобках. "
        "Твоя задача — вставить правильную форму (Infinitive, Past Simple или Past Participle). "
        "Пример: 'He ___ (write) a letter' — ответ 'wrote'. Всего 5 вопросов. "
        "Если захочешь выйти, напиши 'Назад'. Начинаем!"
    )
    logging.info(f"Sending test start message to user {user_id}: {message}")
    update.message.reply_text(message, parse_mode=ParseMode.MARKDOWN)
    return ask_question_sentence(update, context)


def ask_question_sentence(update: Update, context: CallbackContext) -> int:
    user_id = update.message.chat_id
    questions = context.user_data.get("test_sentences")
    current_question = context.user_data.get("current_question", 0)

    if not questions or current_question >= len(questions):
        correct = context.user_data.get("correct_answers", 0)
        date = datetime.datetime.now(pytz.timezone(TIMEZONE)).strftime("%Y-%m-%d %H:%M:%S")
        db_cursor.execute("""
            INSERT INTO stats (user_id, test_type, date, correct_answers, total_questions)
            VALUES (?, 'sentence', ?, ?, ?)
        """, (user_id, date, correct, len(questions)))
        db_connection.commit()
        update.message.reply_text(
            f"🎉 *Тест 'Собери предложение' завершен!*\n"
            f"Правильных ответов: {correct} из {len(questions)}.\n"
            "Результат записан в статистику. Хочешь попробовать ещё раз?",
            reply_markup=get_main_menu(user_id == ADMIN_ID),
            parse_mode=ParseMode.MARKDOWN
        )
        context.user_data.clear()
        return ConversationHandler.END

    question = questions[current_question][0]
    update.message.reply_text(
        f"📝 Вставь правильную форму: *{question}*",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=ReplyKeyboardMarkup([["Назад"]], resize_keyboard=True)
    )
    return TEST_SENTENCE


def check_answer_sentence(update: Update, context: CallbackContext) -> int:
    user_id = update.message.chat_id
    user_answer = update.message.text.strip().lower()
    if user_answer == "назад":
        context.user_data.clear()
        update.message.reply_text("Тест завершён. Возвращаемся в главное меню.",
                                  reply_markup=get_main_menu(user_id == ADMIN_ID))
        return ConversationHandler.END

    questions = context.user_data.get("test_sentences")
    current_question = context.user_data.get("current_question", 0)
    if not questions or current_question >= len(questions):
        update.message.reply_text("Ошибка: тест не найден. Начни заново.",
                                  reply_markup=get_main_menu(user_id == ADMIN_ID))
        return ConversationHandler.END

    correct_answer = questions[current_question][1].lower()
    if user_answer == correct_answer:
        context.user_data["correct_answers"] = context.user_data.get("correct_answers", 0) + 1
        update.message.reply_text("✅ *Правильно!* Идём дальше:", parse_mode=ParseMode.MARKDOWN)
        logging.info(f"User {user_id} answered correctly: {user_answer} for {correct_answer}")
    else:
        update.message.reply_text(f"❌ *Неправильно!* Верный ответ: *{correct_answer}*. Следующий вопрос:",
                                  parse_mode=ParseMode.MARKDOWN)
        logging.info(f"User {user_id} answered incorrectly: {user_answer}, correct was {correct_answer}")

    context.user_data["current_question"] += 1
    return ask_question_sentence(update, context)


### 7️⃣ Статистика ###
def stats(update: Update, context: CallbackContext):
    user_id = update.message.chat_id
    now = datetime.datetime.now(pytz.timezone(TIMEZONE)).strftime("%Y-%m-%d %H:%M:%S")
    db_cursor.execute("""
        INSERT OR IGNORE INTO interactions (user_id, action, timestamp)
        VALUES (?, 'button_press', ?)
    """, (user_id, now))
    db_connection.commit()
    today = datetime.datetime.now(pytz.timezone(TIMEZONE)).strftime("%Y-%m-%d")

    db_cursor.execute("""
        SELECT test_type, correct_answers, total_questions
        FROM stats WHERE user_id = ? AND date LIKE ?
    """, (user_id, f"{today}%"))
    today_stats = db_cursor.fetchall()

    message = "📊 *Статистика*\n\n"
    if today_stats:
        message += f"Твои результаты за сегодня ({today}):\n"
        for test_type, correct, total in today_stats:
            test_name = \
            {"questions": "Тест с вопросами", "variants": "Тест с вариантами", "sentence": "Собери предложение"}[
                test_type]
            message += f"- *{test_name}*: {correct}/{total} правильных\n"
    else:
        message += "За сегодня ты ещё не проходил тесты.\n"

    db_cursor.execute("""
        SELECT SUM(correct_answers), SUM(total_questions)
        FROM stats WHERE user_id = ?
    """, (user_id,))
    total_stats = db_cursor.fetchone()
    if total_stats and total_stats[1]:
        total_correct, total_questions = total_stats
        message += f"\nОбщая статистика: {total_correct}/{total_questions} правильных ответов.\n"
    else:
        message += "\nОбщая статистика пока пуста.\n"

    db_cursor.execute("""
        SELECT u.nickname, SUM(s.correct_answers), SUM(s.total_questions)
        FROM stats s
        JOIN users u ON s.user_id = u.user_id
        GROUP BY s.user_id, u.nickname
        ORDER BY SUM(s.correct_answers) DESC LIMIT 10
    """)
    leaderboard = db_cursor.fetchall()
    if leaderboard:
        message += "\n🏆 *Топ-10 игроков (всего правильных ответов):*\n"
        for i, (nickname, correct, total) in enumerate(leaderboard, 1):
            message += f"{i}. *{nickname}*: {correct}/{total}\n"

    update.message.reply_text(message, parse_mode=ParseMode.MARKDOWN, reply_markup=get_main_menu(user_id == ADMIN_ID))


### 8️⃣ Статистика бота ###
def bot_stats(update: Update, context: CallbackContext):
    user_id = update.message.chat_id
    if user_id != ADMIN_ID:
        update.message.reply_text("Эта функция доступна только администратору.")
        return

    now = datetime.datetime.now(pytz.timezone(TIMEZONE))
    yesterday = (now - datetime.timedelta(days=1)).strftime("%Y-%m-%d")
    last_week = (now - datetime.timedelta(weeks=1)).strftime("%Y-%m-%d")
    last_month = (now - datetime.timedelta(days=30)).strftime("%Y-%m-%d")

    db_cursor.execute("SELECT COUNT(*) FROM users")
    total_users = db_cursor.fetchone()[0]

    db_cursor.execute("SELECT COUNT(DISTINCT user_id) FROM interactions")
    active_users = db_cursor.fetchone()[0]

    db_cursor.execute("""
        SELECT COUNT(*) FROM interactions 
        WHERE action = 'button_press' AND timestamp LIKE ?
    """, (f"{yesterday}%",))
    interactions_yesterday = db_cursor.fetchone()[0]

    db_cursor.execute("""
        SELECT COUNT(*) FROM interactions 
        WHERE action = 'button_press' AND timestamp >= ?
    """, (last_week,))
    interactions_week = db_cursor.fetchone()[0]

    db_cursor.execute("""
        SELECT COUNT(*) FROM interactions 
        WHERE action = 'button_press' AND timestamp >= ?
    """, (last_month,))
    interactions_month = db_cursor.fetchone()[0]

    message = (
        f"📊 *Статистика бота*\n\n"
        f"Всего подписчиков: {total_users}\n"
        f"Активных пользователей: {active_users}\n"
        f"Взаимодействий за вчера ({yesterday}): {interactions_yesterday}\n"
        f"Взаимодействий за последнюю неделю (с {last_week}): {interactions_week}\n"
        f"Взаимодействий за последний месяц (с {last_month}): {interactions_month}"
    )
    update.message.reply_text(
        message,
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=get_main_menu(is_admin=True)
    )
    logging.info(f"Admin {user_id} requested bot stats: total={total_users}, active={active_users}, "
                 f"yesterday={interactions_yesterday}, week={interactions_week}, month={interactions_month}")


### 9️⃣ Автоматическая отправка глаголов ###
def check_and_send_verbs(context: CallbackContext):
    now = datetime.datetime.now(pytz.timezone(TIMEZONE))
    current_time = now.strftime("%H:%M")
    current_date = now.strftime("%Y-%m-%d")
    logging.info(f"New version of check_and_send_verbs running at {current_time} (UTC+3, timezone: {TIMEZONE})")

    db_cursor.execute("SELECT user_id, notify_time, level, last_sent FROM users")
    all_users = db_cursor.fetchall()
    logging.info(f"All users in DB: {[(row[0], row[1], row[2], row[3]) for row in all_users]}")

    db_cursor.execute("SELECT user_id, notify_time, level, last_sent FROM users WHERE notify_time = ?", (current_time,))
    users_to_notify = db_cursor.fetchall()
    logging.info(
        f"Found {len(users_to_notify)} users to notify at {current_time}: {[(u[0], u[1], u[2], u[3]) for u in users_to_notify]}")

    if not users_to_notify:
        logging.info(f"No users to notify at {current_time}")
        return

    for user_id, notify_time, user_level, last_sent in users_to_notify:
        if last_sent and last_sent.startswith(current_date):
            logging.info(f"User {user_id} already received verb today at {last_sent}, skipping")
            continue

        logging.info(f"Preparing daily verb for user {user_id} at {notify_time}, level {user_level}")
        frequency_filter = {"Easy": "'Easy'", "Medium": "'Easy', 'Medium'", "Hard": "'Easy', 'Medium', 'Hard'"}
        query = f"""
            SELECT "Infinitive", "Past Simple Active", "Past Participle", 
                   "Transcription", "Transcription.1", "Transcription.2", 
                   "Translation", "Pronunciation Hint", "Description", 
                   "Infinitive Example", "Past Simple Example", "Past Participle Example", "Image URL"
            FROM verbs WHERE "Frequency" IN ({frequency_filter[user_level]}) ORDER BY RANDOM() LIMIT 1
        """
        db_cursor.execute(query)
        verb = db_cursor.fetchone()

        if not verb:
            logging.warning(f"No verbs found for user {user_id} at {notify_time}")
            continue

        infinitive, past_simple, past_participle, transcription_infinitive, transcription_past_simple, transcription_past_participle, translation, pronunciation_hint, description, infinitive_example, past_simple_example, past_participle_example, image_url = verb
        message = (
            f"⏰ *Ежедневный глагол* ({notify_time}, Уровень: {user_level})\n\n"
            f"🔹 *Infinitive:* *{infinitive}* [{transcription_infinitive}]\n"
            f"🔹 *Past Simple:* *{past_simple}* [{transcription_past_simple}]\n"
            f"🔹 *Past Participle:* *{past_participle}* [{transcription_past_participle}]\n"
            f"🔹 *Перевод:* {translation}\n"
            f"🔹 *Произношение:* {pronunciation_hint}\n"
            f"🔹 *Описание:* {description}\n"
            f"🔹 *Примеры:*\n{infinitive_example}\n{past_simple_example}\n{past_participle_example}"
        )

        image_filename = image_url if image_url else ""
        if image_url and not image_filename.endswith(IMAGE_EXTENSION):
            image_filename += IMAGE_EXTENSION
        image_path = os.path.join(IMAGE_FOLDER, image_filename)
        if not os.path.exists(image_path):
            image_path = os.path.join(IMAGE_FOLDER, DEFAULT_IMAGE)

        max_retries = 2
        for attempt in range(max_retries):
            try:
                if os.path.exists(image_path):
                    with open(image_path, 'rb') as photo:
                        context.bot.send_photo(
                            chat_id=user_id,
                            photo=photo,
                            caption=message,
                            parse_mode=ParseMode.MARKDOWN,
                            reply_markup=get_main_menu(user_id == ADMIN_ID),
                            timeout=30
                        )
                    logging.info(f"Sent photo with caption to user {user_id}: {image_path}")
                else:
                    context.bot.send_message(
                        chat_id=user_id,
                        text=message,
                        parse_mode=ParseMode.MARKDOWN,
                        reply_markup=get_main_menu(user_id == ADMIN_ID),
                        timeout=30
                    )
                    logging.info(f"No image found, sent text only to user {user_id}")

                db_cursor.execute(
                    "UPDATE users SET last_sent = ? WHERE user_id = ?",
                    (f"{current_date} {current_time}", user_id)
                )
                db_connection.commit()
                logging.info(f"Successfully sent daily verb to user {user_id} at {notify_time}")
                break
            except telegram.error.TimedOut as e:
                logging.error(f"Timeout error sending to user {user_id} (attempt {attempt + 1}/{max_retries}): {e}")
                if attempt < max_retries - 1:
                    time.sleep(5)
                    continue
                logging.error(f"Failed to send daily verb to user {user_id} after {max_retries} attempts: {e}")
            except telegram.error.BadRequest as e:
                logging.error(f"BadRequest error sending to user {user_id}: {e}")
                break
            except Exception as e:
                logging.error(f"Unexpected error sending to user {user_id}: {e}")
                break


### 10️⃣ Обратная связь ###
def feedback_start(update: Update, context: CallbackContext):
    user_id = update.message.chat_id
    now = datetime.datetime.now(pytz.timezone(TIMEZONE)).strftime("%Y-%m-%d %H:%M:%S")
    db_cursor.execute("""
        INSERT OR IGNORE INTO interactions (user_id, action, timestamp)
        VALUES (?, 'button_press', ?)
    """, (user_id, now))
    db_connection.commit()
    if not FEEDBACK_ENABLED:
        update.message.reply_text("Обратная связь отключена.", reply_markup=get_main_menu(user_id == ADMIN_ID))
        return ConversationHandler.END
    update.message.reply_text(
        "📝 *Обратная связь*\n\n"
        "Если вы нашли проблемы, опишите её подробно — мы попробуем её воспроизвести и устранить. "
        "Также пришлите ваш ник в Telegram для обратной связи.\n"
        "Вы также можете предложить доработку или изменение функционала — мы обязательно рассмотрим это и вернёмся к вам с ответом.\n\n"
        "Напиши сообщение в формате:\n"
        "Проблема/предложение: [твой текст]\n"
        "Ник: @твой_ник"
    )
    return FEEDBACK


def feedback_receive(update: Update, context: CallbackContext):
    user_id = update.message.chat_id
    text = update.message.text
    logging.info(f"Feedback received from user {user_id}: {text}")
    update.message.reply_text(
        "✅ Спасибо за обратную связь! Мы рассмотрим твое сообщение и свяжемся с тобой, если потребуется.")
    if user_id != ADMIN_ID:
        context.bot.send_message(ADMIN_ID, f"📩 Обратная связь от {user_id}:\n\n{text}")
    return ConversationHandler.END


def reply_to_feedback(update: Update, context: CallbackContext):
    query = update.callback_query
    user_id = query.message.chat_id
    if user_id != ADMIN_ID:
        query.answer("Эта функция доступна только администратору.")
        return ConversationHandler.END

    target_user_id = int(query.data.split("_")[1])
    query.answer()
    query.edit_message_text(
        f"📤 Ответ пользователю {target_user_id}\n\n"
        "Введи текст ответа ниже:"
    )
    context.user_data["feedback_target"] = target_user_id
    return REPLY_TO_FEEDBACK


def send_reply_to_feedback(update: Update, context: CallbackContext):
    user_id = update.message.chat_id
    if user_id != ADMIN_ID:
        update.message.reply_text("Ты не администратор!")
        return ConversationHandler.END

    target_user_id = context.user_data.get("feedback_target")
    if not target_user_id:
        update.message.reply_text("Ошибка: не выбран пользователь для ответа.")
        return ConversationHandler.END

    reply_text = update.message.text.strip()
    try:
        context.bot.send_message(
            chat_id=target_user_id,
            text=f"📬 *Ответ от администратора:*\n\n{reply_text}",
            parse_mode=ParseMode.MARKDOWN
        )
        update.message.reply_text(
            f"✅ Ответ успешно отправлен пользователю {target_user_id}.",
            reply_markup=get_main_menu(True)
        )
        logging.info(f"Admin {user_id} sent reply to user {target_user_id}: {reply_text}")
    except telegram.error.BadRequest as e:
        update.message.reply_text(f"❌ Не удалось отправить ответ: {e}")
        logging.error(f"Failed to send reply to {target_user_id}: {e}")
    finally:
        context.user_data.pop("feedback_target", None)
    return ConversationHandler.END


### 11️⃣ Рассылка ###
def broadcast_start(update: Update, context: CallbackContext):
    user_id = update.message.chat_id
    now = datetime.datetime.now(pytz.timezone(TIMEZONE)).strftime("%Y-%m-%d %H:%M:%S")
    db_cursor.execute("""
        INSERT OR IGNORE INTO interactions (user_id, action, timestamp)
        VALUES (?, 'button_press', ?)
    """, (user_id, now))
    db_connection.commit()
    if user_id != ADMIN_ID or not BROADCAST_ENABLED:
        update.message.reply_text("Эта функция доступна только администратору и только при включённой рассылке.")
        return ConversationHandler.END

    update.message.reply_text(
        "📢 *Создание рассылки*\n\n"
        "Отправь текст сообщения для рассылки всем пользователям. "
        "Поддерживается Markdown. Если нужно добавить картинку, прикрепи её к сообщению."
    )
    return BROADCAST_TEXT


def broadcast_text_receive(update: Update, context: CallbackContext):
    user_id = update.message.chat_id
    if user_id != ADMIN_ID:
        update.message.reply_text("Ты не администратор!")
        return ConversationHandler.END

    context.user_data["broadcast_text"] = update.message.text
    context.user_data["broadcast_photo"] = update.message.photo[-1].file_id if update.message.photo else None

    update.message.reply_text(
        "⏰ Укажи задержку отправки в минутах (например, '0' для немедленной отправки, '10' для отправки через 10 минут):"
    )
    return BROADCAST_DELAY


def broadcast_delay_receive(update: Update, context: CallbackContext):
    user_id = update.message.chat_id
    if user_id != ADMIN_ID:
        update.message.reply_text("Ты не администратор!")
        return ConversationHandler.END

    try:
        delay_minutes = int(update.message.text.strip())
        if delay_minutes < 0:
            raise ValueError("Задержка не может быть отрицательной.")
    except ValueError:
        update.message.reply_text("❌ Введи число минут (например, 0, 5, 10):")
        return BROADCAST_DELAY

    broadcast_text = context.user_data.get("broadcast_text")
    broadcast_photo = context.user_data.get("broadcast_photo")

    db_cursor.execute("SELECT user_id FROM users")
    users = db_cursor.fetchall()
    total_users = len(users)

    if delay_minutes == 0:
        sent_count = 0
        for (target_user_id,) in users:
            try:
                if broadcast_photo:
                    context.bot.send_photo(chat_id=target_user_id, photo=broadcast_photo, caption=broadcast_text,
                                           parse_mode=ParseMode.MARKDOWN)
                else:
                    context.bot.send_message(chat_id=target_user_id, text=broadcast_text, parse_mode=ParseMode.MARKDOWN)
                sent_count += 1
            except telegram.error.BadRequest as e:
                logging.error(f"Failed to send broadcast to {target_user_id}: {e}")
        update.message.reply_text(f"✅ Рассылка завершена! Отправлено: {sent_count}/{total_users}.",
                                  reply_markup=get_main_menu(True))
    else:
        context.job_queue.run_once(
            send_broadcast,
            delay_minutes * 60,
            context=(broadcast_text, broadcast_photo, users, user_id)
        )
        update.message.reply_text(
            f"✅ Рассылка запланирована через {delay_minutes} мин для {total_users} пользователей.",
            reply_markup=get_main_menu(True))

    context.user_data.clear()
    return ConversationHandler.END


def send_broadcast(context: CallbackContext):
    broadcast_text, broadcast_photo, users, admin_id = context.job.context
    sent_count = 0
    for (target_user_id,) in users:
        try:
            if broadcast_photo:
                context.bot.send_photo(chat_id=target_user_id, photo=broadcast_photo, caption=broadcast_text,
                                       parse_mode=ParseMode.MARKDOWN)
            else:
                context.bot.send_message(chat_id=target_user_id, text=broadcast_text, parse_mode=ParseMode.MARKDOWN)
            sent_count += 1
        except telegram.error.BadRequest as e:
            logging.error(f"Failed to send delayed broadcast to {target_user_id}: {e}")
    context.bot.send_message(
        chat_id=admin_id,
        text=f"✅ Рассылка завершена! Отправлено: {sent_count}/{len(users)}.",
        reply_markup=get_main_menu(True)
    )
    logging.info(f"Broadcast sent to {sent_count}/{len(users)} users")


### 12️⃣ Управление подпиской ###
def subscription_start(update: Update, context: CallbackContext):
    user_id = update.message.chat_id
    now = datetime.datetime.now(pytz.timezone(TIMEZONE)).strftime("%Y-%m-%d %H:%M:%S")
    db_cursor.execute("""
        INSERT OR IGNORE INTO interactions (user_id, action, timestamp)
        VALUES (?, 'button_press', ?)
    """, (user_id, now))
    db_connection.commit()
    if user_id != ADMIN_ID:
        update.message.reply_text("Эта функция доступна только администратору.")
        return ConversationHandler.END

    channel_name, channel_link = CHANNELS[0]
    status = "включена" if SUBSCRIPTION_ENABLED else "выключена"
    update.message.reply_text(
        f"⚙️ *Управление подпиской*\n\n"
        f"Текущий статус: {status}\n"
        f"Канал: {channel_name} ({channel_link})\n\n"
        "Выбери действие:\n"
        "1. Включить/выключить подписку\n"
        "2. Изменить канал",
        reply_markup=ReplyKeyboardMarkup([["Включить/выключить", "Изменить канал"], ["Назад"]], resize_keyboard=True)
    )
    return SUBSCRIPTION_TOGGLE


def subscription_handler(update: Update, context: CallbackContext):
    choice = update.message.text.strip()
    if choice == "Включить/выключить":
        global SUBSCRIPTION_ENABLED
        SUBSCRIPTION_ENABLED = not SUBSCRIPTION_ENABLED
        status = "включена" if SUBSCRIPTION_ENABLED else "выключена"
        update.message.reply_text(f"✅ Подписка теперь {status}.", reply_markup=get_main_menu(True))
        return ConversationHandler.END
    elif choice == "Изменить канал":
        update.message.reply_text(
            "Введи новое название канала и ссылку в формате:\nНазвание: [название]\nСсылка: [ссылка]")
        return SUBSCRIPTION_CHANNEL
    elif choice == "Назад":
        update.message.reply_text("Возвращаемся в главное меню.", reply_markup=get_main_menu(True))
        return ConversationHandler.END
    else:
        update.message.reply_text("Выбери одну из кнопок:", reply_markup=ReplyKeyboardMarkup(
            [["Включить/выключить", "Изменить канал"], ["Назад"]], resize_keyboard=True))
        return SUBSCRIPTION_TOGGLE


def subscription_channel_update(update: Update, context: CallbackContext):
    user_id = update.message.chat_id
    if user_id != ADMIN_ID:
        update.message.reply_text("Ты не администратор!")
        return ConversationHandler.END

    text = update.message.text.strip()
    if "Название:" not in text or "Ссылка:" not in text:
        update.message.reply_text("Следуй формату:\nНазвание: [название]\nСсылка: [ссылка]")
        return SUBSCRIPTION_CHANNEL

    try:
        name = text.split("Название:")[1].split("Ссылка:")[0].strip()
        link = text.split("Ссылка:")[1].strip()
        global CHANNELS
        CHANNELS = [(name, link)]
        update.message.reply_text(f"✅ Канал обновлён:\nНазвание: {name}\nСсылка: {link}",
                                  reply_markup=get_main_menu(True))
        logging.info(f"Subscription channel updated to {name} ({link}) by admin {user_id}")
    except IndexError:
        update.message.reply_text("❌ Ошибка формата. Используй:\nНазвание: [название]\nСсылка: [ссылка]")
        return SUBSCRIPTION_CHANNEL

    return ConversationHandler.END


### Регистрация обработчиков ###
start_handler = ConversationHandler(
    entry_points=[CommandHandler("start", start)],
    states={
        SET_NICKNAME: [MessageHandler(Filters.text & ~Filters.command, save_nickname)],
    },
    fallbacks=[CommandHandler("start", start)]
)

settings_handler_conv = ConversationHandler(
    entry_points=[MessageHandler(Filters.regex("Настройки"), settings)],
    states={
        SETTINGS: [MessageHandler(Filters.text & ~Filters.command, settings_handler)],
        SET_TIME: [MessageHandler(Filters.text & ~Filters.command, save_time)],
        SET_LEVEL: [MessageHandler(Filters.text & ~Filters.command, save_level)],
    },
    fallbacks=[CommandHandler("start", start)]
)

test_handler_conv = ConversationHandler(
    entry_points=[MessageHandler(Filters.regex("Тест"), test)],
    states={
        TEST_MENU: [MessageHandler(Filters.text & ~Filters.command, test_handler)],
        TEST_QUESTIONS: [MessageHandler(Filters.text & ~Filters.command, check_answer_questions)],
        TEST_VARIANTS: [CallbackQueryHandler(check_answer_variants)],
        TEST_SENTENCE: [MessageHandler(Filters.text & ~Filters.command, check_answer_sentence)],
    },
    fallbacks=[CommandHandler("start", start)]
)

feedback_handler = ConversationHandler(
    entry_points=[MessageHandler(Filters.regex("Обратная связь"), feedback_start)],
    states={
        FEEDBACK: [MessageHandler(Filters.text & ~Filters.command, feedback_receive)],
        REPLY_TO_FEEDBACK: [MessageHandler(Filters.text & ~Filters.command, send_reply_to_feedback)],
    },
    fallbacks=[CommandHandler("start", start)]
)

broadcast_handler = ConversationHandler(
    entry_points=[MessageHandler(Filters.regex("Отправить пост"), broadcast_start)],
    states={
        BROADCAST_TEXT: [MessageHandler(Filters.text | Filters.photo, broadcast_text_receive)],
        BROADCAST_DELAY: [MessageHandler(Filters.text & ~Filters.command, broadcast_delay_receive)],
    },
    fallbacks=[CommandHandler("start", start)]
)

subscription_handler = ConversationHandler(
    entry_points=[MessageHandler(Filters.regex("Подписка на канал"), subscription_start)],
    states={
        SUBSCRIPTION_TOGGLE: [MessageHandler(Filters.text & ~Filters.command, subscription_handler)],
        SUBSCRIPTION_CHANNEL: [MessageHandler(Filters.text & ~Filters.command, subscription_channel_update)],
    },
    fallbacks=[CommandHandler("start", start)]
)

# Исправленные обработчики для статистики
dispatcher.add_handler(start_handler)
dispatcher.add_handler(settings_handler_conv)
dispatcher.add_handler(MessageHandler(Filters.regex("Отправить глагол"), send_verb))
dispatcher.add_handler(MessageHandler(Filters.regex("Отправить 20 глаголов"), send_20_verbs))
dispatcher.add_handler(test_handler_conv)
dispatcher.add_handler(MessageHandler(Filters.regex(r"^Статистика$"), stats))  # Точное совпадение "Статистика"
dispatcher.add_handler(
    MessageHandler(Filters.regex("Статистика бота"), bot_stats))  # Точное совпадение "Статистика бота"
dispatcher.add_handler(feedback_handler)
dispatcher.add_handler(broadcast_handler)
dispatcher.add_handler(subscription_handler)
dispatcher.add_handler(CallbackQueryHandler(check_subscription, pattern="check_subscription"))
dispatcher.add_handler(CallbackQueryHandler(reply_to_feedback, pattern="reply_.*"))
dispatcher.add_handler(MessageHandler(Filters.text & ~Filters.command, handle_user_verb))

### Запуск бота ###
if __name__ == "__main__":
    logging.basicConfig(
        format="%(asctime)s - %(levelname)s - %(message)s",
        level=logging.INFO,
        handlers=[
            logging.FileHandler("/root/telegaBadVerbs/logs/telegaBadVerbs_2025-03-11.log"),
            logging.StreamHandler()
        ]
    )

    logging.info("Bot starting...")

    try:
        updater.job_queue.run_repeating(check_and_send_verbs, interval=60, first=0)
        logging.info("Scheduled check_and_send_verbs job every 60 seconds")

        updater.start_polling(timeout=30, drop_pending_updates=True)
        logging.info("Bot started polling")

        updater.idle()
        logging.info("Bot stopped polling (idle complete)")

    except Exception as e:
        logging.error(f"Bot crashed during startup: {str(e)}", exc_info=True)
        traceback.print_exc()
        raise

    finally:
        logging.info("Bot shutdown complete")