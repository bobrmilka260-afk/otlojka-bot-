import logging
import os
import re
from datetime import datetime, timedelta

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Chat,
)
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ContextTypes,
    filters,
)

logging.basicConfig(format="%(asctime)s - %(levelname)s - %(message)s", level=logging.INFO)
logger = logging.getLogger(__name__)

BOT_TOKEN = os.environ.get("BOT_TOKEN")
if not BOT_TOKEN:
    raise ValueError("BOT_TOKEN не задан в Railway Variables!")

scheduler = AsyncIOScheduler()

# Хранилище чатов где бот является администратором
# bot_chats[user_id] = [ {id, title, type} ]
bot_chats: dict[str, list] = {}

# Состояние пользователя
# user_state[user_id] = {step, selected_chat, content_type, content, file_id}
user_state: dict[str, dict] = {}


# ─── Клавиатуры ──────────────────────────────────────────────────────────────

def main_menu_kb(uid: str) -> InlineKeyboardMarkup:
    chats = bot_chats.get(uid, [])
    rows = [
        [InlineKeyboardButton("📤 Отправить сообщение", callback_data="send_start")],
        [InlineKeyboardButton(f"💬 Мои чаты/каналы ({len(chats)})", callback_data="my_chats")],
        [InlineKeyboardButton("🔄 Обновить список чатов", callback_data="refresh_chats")],
    ]
    return InlineKeyboardMarkup(rows)


def chats_kb(uid: str, action: str = "select") -> InlineKeyboardMarkup:
    chats = bot_chats.get(uid, [])
    rows = []
    for c in chats:
        icon = "📢" if c["type"] in ("channel", "supergroup") else "💬"
        rows.append([InlineKeyboardButton(
            f"{icon} {c['title']}",
            callback_data=f"{action}_{c['id']}"
        )])
    rows.append([InlineKeyboardButton("« Назад", callback_data="menu")])
    return InlineKeyboardMarkup(rows)


def delay_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("⚡ Сейчас", callback_data="delay_now"),
            InlineKeyboardButton("5 мин", callback_data="delay_5m"),
        ],
        [
            InlineKeyboardButton("30 мин", callback_data="delay_30m"),
            InlineKeyboardButton("1 час", callback_data="delay_1h"),
        ],
        [
            InlineKeyboardButton("3 часа", callback_data="delay_3h"),
            InlineKeyboardButton("✏️ Своё время", callback_data="delay_custom"),
        ],
        [InlineKeyboardButton("❌ Отмена", callback_data="menu")],
    ])


def confirm_kb(chat_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ Подтвердить", callback_data=f"confirm_{chat_id}")],
        [InlineKeyboardButton("❌ Отмена", callback_data="menu")],
    ])


# ─── Вспомогательные ─────────────────────────────────────────────────────────

def get_chat_by_id(uid: str, chat_id: str) -> dict | None:
    for c in bot_chats.get(uid, []):
        if str(c["id"]) == str(chat_id):
            return c
    return None


def parse_custom_delay(text: str) -> timedelta | None:
    text = text.strip().lower()
    m = re.match(r"(\d+)\s*([мчдmhd])", text)
    if not m:
        return None
    n, unit = int(m.group(1)), m.group(2)
    return {"м": timedelta(minutes=n), "m": timedelta(minutes=n),
            "ч": timedelta(hours=n), "h": timedelta(hours=n),
            "д": timedelta(days=n), "d": timedelta(days=n)}.get(unit)


async def do_send(bot, chat_id, state: dict):
    """Непосредственная отправка сообщения в чат."""
    ctype = state.get("content_type")
    content = state.get("content")
    file_id = state.get("file_id")

    try:
        if ctype == "text":
            await bot.send_message(chat_id=chat_id, text=content)
        elif ctype == "photo":
            await bot.send_photo(chat_id=chat_id, photo=file_id, caption=content)
        elif ctype == "sticker":
            await bot.send_sticker(chat_id=chat_id, sticker=file_id)
        elif ctype == "video":
            await bot.send_video(chat_id=chat_id, video=file_id, caption=content)
        elif ctype == "document":
            await bot.send_document(chat_id=chat_id, document=file_id, caption=content)
        elif ctype == "voice":
            await bot.send_voice(chat_id=chat_id, voice=file_id)
        elif ctype == "animation":
            await bot.send_animation(chat_id=chat_id, animation=file_id)
        logger.info(f"Отправлено в {chat_id}")
    except Exception as e:
        logger.error(f"Ошибка отправки в {chat_id}: {e}")
        raise e


async def notify_sent(bot, user_id: str, chat_title: str, success: bool):
    text = f"✅ Сообщение отправлено в *{chat_title}*!" if success else f"❌ Ошибка отправки в *{chat_title}*"
    try:
        await bot.send_message(
            chat_id=int(user_id),
            text=text,
            parse_mode="Markdown",
            reply_markup=main_menu_kb(user_id)
        )
    except Exception:
        pass


async def scheduled_send(bot, user_id: str, chat_id, chat_title: str, state_snapshot: dict):
    try:
        await do_send(bot, chat_id, state_snapshot)
        await notify_sent(bot, user_id, chat_title, True)
    except Exception:
        await notify_sent(bot, user_id, chat_title, False)


# ─── Хендлеры команд ─────────────────────────────────────────────────────────

async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = str(update.effective_user.id)
    name = update.effective_user.first_name or "друг"
    await update.message.reply_text(
        f"👋 Привет, {name}!\n\n"
        f"Я помогу отправлять сообщения, фото и стикеры в твои чаты и каналы.\n\n"
        f"*Как начать:*\n"
        f"1. Добавь меня в нужный чат/канал как администратора\n"
        f"2. Нажми *Обновить список чатов*\n"
        f"3. Выбери чат и отправь что угодно!\n\n"
        f"Выбери действие:",
        parse_mode="Markdown",
        reply_markup=main_menu_kb(uid)
    )


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "📖 *Помощь*\n\n"
        "1. Добавь бота в чат/канал как *администратора* с правом отправки сообщений\n"
        "2. Нажми *Обновить список чатов* — бот найдёт все чаты где он админ\n"
        "3. Нажми *Отправить сообщение* → выбери чат → отправь текст/фото/стикер\n"
        "4. Выбери задержку (сейчас / через 5 мин / своё время)\n\n"
        "*Поддерживается:* текст, фото, стикеры, видео, гифки, голосовые, файлы",
        parse_mode="Markdown",
        reply_markup=main_menu_kb(str(update.effective_user.id))
    )


# ─── Обработка новых чатов (бот добавлен) ────────────────────────────────────

async def on_my_chat_member(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Срабатывает когда бота добавляют в чат или меняют его права."""
    result = update.my_chat_member
    if not result:
        return

    chat = result.chat
    new_status = result.new_chat_member.status

    # Кто добавил бота
    added_by = result.from_user
    if not added_by:
        return

    uid = str(added_by.id)

    if new_status in ("administrator", "member"):
        # Добавляем чат в список
        chat_info = {"id": chat.id, "title": chat.title or chat.username or str(chat.id), "type": chat.type}
        chats = bot_chats.setdefault(uid, [])
        # Не дублируем
        if not any(c["id"] == chat.id for c in chats):
            chats.append(chat_info)
            logger.info(f"Добавлен чат {chat.title} для пользователя {uid}")

            icon = "📢" if chat.type in ("channel", "supergroup") else "💬"
            try:
                await context.bot.send_message(
                    chat_id=int(uid),
                    text=f"✅ Чат добавлен: {icon} *{chat_info['title']}*\n\nТеперь можешь отправлять туда сообщения!",
                    parse_mode="Markdown",
                    reply_markup=main_menu_kb(uid)
                )
            except Exception:
                pass

    elif new_status in ("left", "kicked"):
        # Удаляем чат из списка
        chats = bot_chats.get(uid, [])
        bot_chats[uid] = [c for c in chats if c["id"] != chat.id]


# ─── Callback хендлер ────────────────────────────────────────────────────────

async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    uid = str(update.effective_user.id)
    data = q.data

    # Главное меню
    if data == "menu":
        user_state.pop(uid, None)
        await q.edit_message_text(
            "🏠 Главное меню",
            reply_markup=main_menu_kb(uid)
        )

    # Список чатов
    elif data == "my_chats":
        chats = bot_chats.get(uid, [])
        if not chats:
            await q.edit_message_text(
                "💬 У тебя пока нет подключённых чатов.\n\n"
                "Добавь меня в чат/канал как администратора — я автоматически появлюсь в списке.",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔄 Обновить", callback_data="refresh_chats")],
                    [InlineKeyboardButton("« Назад", callback_data="menu")],
                ])
            )
            return
        text = "💬 *Твои чаты и каналы:*\n\n"
        for c in chats:
            icon = "📢" if c["type"] in ("channel", "supergroup") else "💬"
            text += f"{icon} {c['title']}\n"
        await q.edit_message_text(
            text,
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("« Назад", callback_data="menu")]])
        )

    # Обновить список чатов
    elif data == "refresh_chats":
        await q.edit_message_text(
            "🔄 *Обновление...*\n\n"
            "Если бот уже добавлен в чаты — они появятся автоматически когда бот был добавлен.\n\n"
            "Если чат не появился — убедись что бот добавлен как *администратор*.",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("« Назад", callback_data="menu")]
            ])
        )

    # Начало отправки — выбор чата
    elif data == "send_start":
        chats = bot_chats.get(uid, [])
        if not chats:
            await q.edit_message_text(
                "❌ Нет подключённых чатов.\n\nСначала добавь меня в чат/канал как администратора.",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("« Назад", callback_data="menu")]])
            )
            return
        await q.edit_message_text(
            "📤 *Куда отправить?*\n\nВыбери чат или канал:",
            parse_mode="Markdown",
            reply_markup=chats_kb(uid, action="chat")
        )

    # Выбор чата
    elif data.startswith("chat_"):
        chat_id = data.replace("chat_", "")
        chat = get_chat_by_id(uid, chat_id)
        if not chat:
            await q.edit_message_text("❌ Чат не найден.", reply_markup=main_menu_kb(uid))
            return
        user_state[uid] = {"step": "wait_content", "selected_chat": chat_id, "chat_title": chat["title"]}
        await q.edit_message_text(
            f"💬 Выбран: *{chat['title']}*\n\n"
            f"Отправь мне что хочешь переслать:\n"
            f"• Текст\n• Фото\n• Стикер\n• Видео\n• Гифку\n• Голосовое\n• Файл",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Отмена", callback_data="menu")]])
        )

    # Выбор задержки
    elif data.startswith("delay_"):
        s = user_state.get(uid, {})
        if s.get("step") != "wait_delay":
            await q.edit_message_text("❌ Начни заново", reply_markup=main_menu_kb(uid))
            return

        delay_type = data.replace("delay_", "")

        if delay_type == "custom":
            user_state[uid]["step"] = "wait_custom_delay"
            await q.edit_message_text(
                "✏️ *Введи задержку:*\n\n"
                "Примеры: `10м`, `2ч`, `1д`",
                parse_mode="Markdown",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Отмена", callback_data="menu")]])
            )
            return

        delay_map = {
            "now": timedelta(seconds=0),
            "5m": timedelta(minutes=5),
            "30m": timedelta(minutes=30),
            "1h": timedelta(hours=1),
            "3h": timedelta(hours=3),
        }
        delay = delay_map.get(delay_type, timedelta(seconds=0))
        await _execute_send(q.edit_message_text, context.bot, uid, s, delay)

    # Подтверждение (не используется сейчас но на будущее)
    elif data.startswith("confirm_"):
        pass


async def _execute_send(reply_fn, bot, uid: str, s: dict, delay: timedelta):
    chat_id = s["selected_chat"]
    chat_title = s.get("chat_title", chat_id)
    state_snapshot = dict(s)

    if delay.total_seconds() == 0:
        # Отправляем сразу
        try:
            await do_send(bot, int(chat_id), state_snapshot)
            user_state.pop(uid, None)
            await reply_fn(
                f"✅ *Отправлено в {chat_title}!*",
                parse_mode="Markdown",
                reply_markup=main_menu_kb(uid)
            )
        except Exception as e:
            await reply_fn(
                f"❌ Ошибка отправки: {e}\n\nПроверь что бот — администратор в этом чате.",
                reply_markup=main_menu_kb(uid)
            )
    else:
        # Планируем отправку
        send_at = datetime.now() + delay
        scheduler.add_job(
            scheduled_send,
            "date",
            run_date=send_at,
            args=[bot, uid, int(chat_id), chat_title, state_snapshot],
            id=f"send_{uid}_{int(send_at.timestamp())}",
            replace_existing=True,
        )
        user_state.pop(uid, None)
        mins = int(delay.total_seconds() // 60)
        time_str = send_at.strftime("%H:%M")
        await reply_fn(
            f"⏰ *Запланировано!*\n\n"
            f"📤 Куда: {chat_title}\n"
            f"🕐 Отправка в {time_str} (через {mins} мин)",
            parse_mode="Markdown",
            reply_markup=main_menu_kb(uid)
        )


# ─── Обработка входящего контента ────────────────────────────────────────────

async def on_content(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = str(update.effective_user.id)
    msg = update.message
    s = user_state.get(uid, {})

    # Если ждём кастомную задержку
    if s.get("step") == "wait_custom_delay":
        delay = parse_custom_delay(msg.text or "")
        if not delay:
            await msg.reply_text(
                "❌ Не понял. Напиши например: `30м`, `2ч`, `1д`",
                parse_mode="Markdown"
            )
            return
        await _execute_send(msg.reply_text, context.bot, uid, s, delay)
        return

    # Если ждём контент для отправки
    if s.get("step") == "wait_content":
        if msg.text:
            s["content_type"] = "text"
            s["content"] = msg.text
        elif msg.photo:
            s["content_type"] = "photo"
            s["file_id"] = msg.photo[-1].file_id
            s["content"] = msg.caption or ""
        elif msg.sticker:
            s["content_type"] = "sticker"
            s["file_id"] = msg.sticker.file_id
            s["content"] = ""
        elif msg.video:
            s["content_type"] = "video"
            s["file_id"] = msg.video.file_id
            s["content"] = msg.caption or ""
        elif msg.document:
            s["content_type"] = "document"
            s["file_id"] = msg.document.file_id
            s["content"] = msg.caption or ""
        elif msg.voice:
            s["content_type"] = "voice"
            s["file_id"] = msg.voice.file_id
            s["content"] = ""
        elif msg.animation:
            s["content_type"] = "animation"
            s["file_id"] = msg.animation.file_id
            s["content"] = ""
        else:
            await msg.reply_text("❌ Этот тип контента не поддерживается.")
            return

        s["step"] = "wait_delay"
        user_state[uid] = s

        type_names = {
            "text": "📝 Текст",
            "photo": "🖼 Фото",
            "sticker": "🎭 Стикер",
            "video": "🎬 Видео",
            "document": "📎 Файл",
            "voice": "🎤 Голосовое",
            "animation": "🎞 Гифка",
        }
        type_name = type_names.get(s["content_type"], "Сообщение")

        await msg.reply_text(
            f"✅ {type_name} получен!\n\n⏰ *Когда отправить?*",
            parse_mode="Markdown",
            reply_markup=delay_kb()
        )
        return

    # Если нет активного диалога
    await msg.reply_text(
        "👋 Привет! Используй кнопки для управления:",
        reply_markup=main_menu_kb(uid)
    )


# ─── Запуск ───────────────────────────────────────────────────────────────────

def main():
    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_help))
    app.add_handler(CallbackQueryHandler(on_callback))
    app.add_handler(MessageHandler(
        filters.ALL & ~filters.COMMAND,
        on_content
    ))
    # Отслеживаем когда бота добавляют в чаты
    from telegram.ext import ChatMemberHandler
    app.add_handler(ChatMemberHandler(on_my_chat_member, ChatMemberHandler.MY_CHAT_MEMBER))

    scheduler.start()
    logger.info("✅ Бот-отправщик запущен!")
    app.run_polling(drop_pending_updates=True, allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
