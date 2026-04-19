import asyncio
import logging
import os
import random
import sqlite3
from dataclasses import dataclass
from typing import Any, Optional

from aiogram import Bot, Dispatcher, F, Router
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    BotCommand,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)
from dotenv import load_dotenv

logger = logging.getLogger(__name__)

LANG_UZ = "uz"
LANG_RU = "ru"
SUPPORTED_LANGUAGES = {LANG_UZ, LANG_RU}

STATUS_NEW = "new"
STATUS_READY = "ready"
STATUS_SEARCHING = "searching"
STATUS_IN_CHAT = "in_chat"

GENDERS = {"male", "female"}
AGE_GROUPS = {"18-25", "25-35", "35+"}

TEXTS = {
    LANG_UZ: {
        "choose_language": "Tilni tanlang / Выберите язык",
        "language_saved": "Til saqlandi.",
        "choose_gender": "Jinsingizni tanlang",
        "choose_age": "Yoshingizni tanlang",
        "profile_done": "Profil saqlandi. Endi /chat buyrug‘i bilan suhbatni boshlang.",
        "need_profile": "Avval profilingizni to‘ldiring: /start",
        "searching": "Suhbatdosh qidirilmoqda...",
        "matched": "Suhbatdosh topildi. Suhbat boshlandi.",
        "partner_left": "Suhbatdosh chatni tark etdi.",
        "you_left": "Joriy chat yopildi. Yangi suhbatdosh qidirilmoqda...",
        "already_searching": "Siz allaqachon navbatdasiz.",
        "already_in_chat": "Siz hozir chatdasiz. Yangi suhbat uchun /next bosing.",
        "not_in_chat": "Siz hozir chatda emassiz. Qidirish uchun /chat bosing.",
        "unknown_command": "Noma’lum buyruq.",
        "error": "Xatolik yuz berdi. Iltimos, keyinroq qayta urinib ko‘ring.",
    },
    LANG_RU: {
        "choose_language": "Tilni tanlang / Выберите язык",
        "language_saved": "Язык сохранен.",
        "choose_gender": "Выберите пол",
        "choose_age": "Выберите возраст",
        "profile_done": "Профиль сохранен. Теперь начните поиск командой /chat.",
        "need_profile": "Сначала заполните профиль: /start",
        "searching": "Ищем собеседника...",
        "matched": "Собеседник найден. Чат начался.",
        "partner_left": "Собеседник вышел из чата.",
        "you_left": "Текущий чат завершен. Ищем нового собеседника...",
        "already_searching": "Вы уже в очереди.",
        "already_in_chat": "Вы уже в чате. Для нового собеседника нажмите /next.",
        "not_in_chat": "Сейчас вы не в чате. Нажмите /chat, чтобы начать поиск.",
        "unknown_command": "Неизвестная команда.",
        "error": "Произошла ошибка. Попробуйте снова чуть позже.",
    },
}


@dataclass
class Config:
    bot_token: str
    sqlite_db_path: str

    @classmethod
    def from_env(cls) -> "Config":
        bot_token = os.getenv(
            "BOT_TOKEN",
            "8721114888:AAHjmWeARREy9auqH3irnlrf7NxTAw32mx4",
        ).strip()
        sqlite_db_path = os.getenv(
            "SQLITE_DB_PATH",
            os.path.join(os.getcwd(), "randomchat.db"),
        ).strip()

        missing = []
        if not bot_token:
            missing.append("BOT_TOKEN")
        if not sqlite_db_path:
            missing.append("SQLITE_DB_PATH")

        if missing:
            raise RuntimeError(f"Missing environment variables: {', '.join(missing)}")

        return cls(bot_token=bot_token, sqlite_db_path=sqlite_db_path)


def normalize_lang(language: Optional[str]) -> str:
    if language in SUPPORTED_LANGUAGES:
        return language
    return LANG_UZ


def tr(language: Optional[str], key: str) -> str:
    lang = normalize_lang(language)
    return TEXTS[lang][key]


def opposite_gender(gender: str) -> Optional[str]:
    if gender == "male":
        return "female"
    if gender == "female":
        return "male"
    return None


def normalize_pair(user_a: int, user_b: int) -> tuple[int, int]:
    return (user_a, user_b) if user_a < user_b else (user_b, user_a)


def has_complete_profile(user: Optional[dict[str, Any]]) -> bool:
    if not user:
        return False
    return (
        user.get("language") in SUPPORTED_LANGUAGES
        and user.get("gender") in GENDERS
        and user.get("age_group") in AGE_GROUPS
    )


def language_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🇺🇿 O‘zbek", callback_data="lang:uz"),
                InlineKeyboardButton(text="🇷🇺 Русский", callback_data="lang:ru"),
            ]
        ]
    )


def gender_keyboard(language: str) -> InlineKeyboardMarkup:
    labels = {
        LANG_UZ: {"male": "Erkak", "female": "Ayol"},
        LANG_RU: {"male": "Мужчина", "female": "Женщина"},
    }
    lang = normalize_lang(language)
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=labels[lang]["male"], callback_data="gender:male"),
                InlineKeyboardButton(text=labels[lang]["female"], callback_data="gender:female"),
            ]
        ]
    )


def age_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="18-25", callback_data="age:18-25")],
            [InlineKeyboardButton(text="25-35", callback_data="age:25-35")],
            [InlineKeyboardButton(text="35+", callback_data="age:35+")],
        ]
    )


class SQLiteStorage:
    def __init__(self, db_path: str):
        self.db_path = db_path
        self.io_lock = asyncio.Lock()

    async def _run(self, fn):
        async with self.io_lock:
            return await asyncio.to_thread(fn)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    async def init_schema(self) -> None:
        def _init():
            with self._connect() as conn:
                conn.execute("PRAGMA journal_mode = WAL")
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS users (
                        telegram_id INTEGER PRIMARY KEY,
                        language TEXT,
                        gender TEXT,
                        age_group TEXT,
                        status TEXT NOT NULL DEFAULT 'new',
                        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                    );

                    CREATE TABLE IF NOT EXISTS queue (
                        telegram_id INTEGER PRIMARY KEY,
                        gender TEXT NOT NULL,
                        age_group TEXT NOT NULL,
                        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        FOREIGN KEY (telegram_id) REFERENCES users(telegram_id) ON DELETE CASCADE
                    );

                    CREATE INDEX IF NOT EXISTS idx_queue_gender ON queue(gender);

                    CREATE TABLE IF NOT EXISTS chats (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        user1 INTEGER NOT NULL,
                        user2 INTEGER NOT NULL,
                        active INTEGER NOT NULL DEFAULT 1,
                        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        ended_at TEXT,
                        CHECK (user1 <> user2),
                        CHECK (user1 < user2),
                        FOREIGN KEY (user1) REFERENCES users(telegram_id) ON DELETE CASCADE,
                        FOREIGN KEY (user2) REFERENCES users(telegram_id) ON DELETE CASCADE
                    );

                    CREATE UNIQUE INDEX IF NOT EXISTS uq_chats_active_pair
                    ON chats(user1, user2)
                    WHERE active = 1;

                    CREATE INDEX IF NOT EXISTS idx_chats_user1_active
                    ON chats(user1)
                    WHERE active = 1;

                    CREATE INDEX IF NOT EXISTS idx_chats_user2_active
                    ON chats(user2)
                    WHERE active = 1;
                    """
                )
                conn.execute(
                    """
                    DELETE FROM queue
                    WHERE telegram_id IN (
                        SELECT user1 FROM chats WHERE active = 1
                        UNION
                        SELECT user2 FROM chats WHERE active = 1
                    )
                    """
                )

        await self._run(_init)

    async def get_user(self, telegram_id: int) -> Optional[dict[str, Any]]:
        def _query():
            with self._connect() as conn:
                row = conn.execute(
                    """
                    SELECT telegram_id, language, gender, age_group, status
                    FROM users
                    WHERE telegram_id = ?
                    LIMIT 1
                    """,
                    (telegram_id,),
                ).fetchone()
                return dict(row) if row else None

        return await self._run(_query)

    async def create_user_if_missing(self, telegram_id: int) -> dict[str, Any]:
        user = await self.get_user(telegram_id)
        if user:
            return user

        def _insert():
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO users (telegram_id, status)
                    VALUES (?, ?)
                    """,
                    (telegram_id, STATUS_NEW),
                )

        await self._run(_insert)

        user = await self.get_user(telegram_id)
        return user or {"telegram_id": telegram_id, "status": STATUS_NEW}

    async def upsert_user(self, telegram_id: int, **fields: Any) -> None:
        payload_fields = dict(fields)
        columns = ["telegram_id", *payload_fields.keys()]
        values = [telegram_id, *payload_fields.values()]
        set_parts = [f"{key}=excluded.{key}" for key in payload_fields]
        set_parts.append("updated_at=CURRENT_TIMESTAMP")
        set_clause = ", ".join(set_parts)

        def _query():
            with self._connect() as conn:
                conn.execute(
                    f"""
                    INSERT INTO users ({", ".join(columns)})
                    VALUES ({", ".join("?" for _ in columns)})
                    ON CONFLICT(telegram_id) DO UPDATE SET {set_clause}
                    """,
                    values,
                )

        await self._run(_query)

    async def add_to_queue(self, telegram_id: int, gender: str, age_group: str) -> None:
        def _query():
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO queue (telegram_id, gender, age_group)
                    VALUES (?, ?, ?)
                    ON CONFLICT(telegram_id) DO UPDATE SET
                        gender = excluded.gender,
                        age_group = excluded.age_group
                    """,
                    (telegram_id, gender, age_group),
                )

        await self._run(_query)

    async def remove_from_queue(self, telegram_id: int) -> None:
        def _query():
            with self._connect() as conn:
                conn.execute("DELETE FROM queue WHERE telegram_id = ?", (telegram_id,))

        await self._run(_query)

    async def is_in_queue(self, telegram_id: int) -> bool:
        def _query():
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT 1 FROM queue WHERE telegram_id = ? LIMIT 1",
                    (telegram_id,),
                ).fetchone()
                return bool(row)

        return await self._run(_query)

    async def get_queue_candidates(self, gender: str, exclude_telegram_id: int) -> list[dict[str, Any]]:
        def _query():
            with self._connect() as conn:
                rows = conn.execute(
                    """
                    SELECT telegram_id
                    FROM queue
                    WHERE gender = ? AND telegram_id <> ?
                    LIMIT 100
                    """,
                    (gender, exclude_telegram_id),
                ).fetchall()
                return [{"telegram_id": int(row["telegram_id"])} for row in rows]

        return await self._run(_query)

    async def get_active_chat(self, telegram_id: int) -> Optional[dict[str, Any]]:
        def _query():
            with self._connect() as conn:
                row = conn.execute(
                    """
                    SELECT user1, user2, active
                    FROM chats
                    WHERE active = 1
                      AND (user1 = ? OR user2 = ?)
                    LIMIT 1
                    """,
                    (telegram_id, telegram_id),
                ).fetchone()
                if not row:
                    return None
                return {
                    "user1": int(row["user1"]),
                    "user2": int(row["user2"]),
                    "active": bool(row["active"]),
                }

        return await self._run(_query)

    async def has_active_pair(self, user1: int, user2: int) -> bool:
        def _query():
            with self._connect() as conn:
                row = conn.execute(
                    """
                    SELECT 1
                    FROM chats
                    WHERE active = 1 AND user1 = ? AND user2 = ?
                    LIMIT 1
                    """,
                    (user1, user2),
                ).fetchone()
                return bool(row)

        return await self._run(_query)

    async def create_chat(self, user1: int, user2: int) -> None:
        def _query():
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO chats (user1, user2, active)
                    VALUES (?, ?, 1)
                    """,
                    (user1, user2),
                )

        await self._run(_query)

    async def deactivate_chat(self, user1: int, user2: int) -> None:
        def _query():
            with self._connect() as conn:
                conn.execute(
                    """
                    UPDATE chats
                    SET active = 0, ended_at = CURRENT_TIMESTAMP
                    WHERE active = 1 AND user1 = ? AND user2 = ?
                    """,
                    (user1, user2),
                )

        await self._run(_query)


@dataclass
class MatchAction:
    state: str
    partner_id: Optional[int] = None
    previous_partner_id: Optional[int] = None


class RandomChatEngine:
    def __init__(self, storage: SQLiteStorage):
        self.storage = storage
        self.state_lock = asyncio.Lock()
        self.partner_cache: dict[int, int] = {}

    async def ensure_user(self, telegram_id: int) -> dict[str, Any]:
        return await self.storage.create_user_if_missing(telegram_id)

    async def get_language(self, telegram_id: int) -> str:
        user = await self.storage.get_user(telegram_id)
        return normalize_lang(user.get("language") if user else None)

    def _cache_pair(self, user1: int, user2: int) -> None:
        self.partner_cache[user1] = user2
        self.partner_cache[user2] = user1

    def _drop_pair(self, user1: int, user2: int) -> None:
        if self.partner_cache.get(user1) == user2:
            self.partner_cache.pop(user1, None)
        if self.partner_cache.get(user2) == user1:
            self.partner_cache.pop(user2, None)

    @staticmethod
    def _extract_partner(chat: dict[str, Any], me: int) -> int:
        user1 = int(chat["user1"])
        user2 = int(chat["user2"])
        return user2 if user1 == me else user1

    async def get_partner(self, telegram_id: int) -> Optional[int]:
        cached = self.partner_cache.get(telegram_id)
        if cached:
            return cached

        chat = await self.storage.get_active_chat(telegram_id)
        if not chat:
            return None

        partner = self._extract_partner(chat, telegram_id)
        self._cache_pair(telegram_id, partner)
        return partner

    async def _find_candidate(self, telegram_id: int, my_gender: str) -> Optional[int]:
        target_gender = opposite_gender(my_gender)
        if not target_gender:
            return None

        candidates = await self.storage.get_queue_candidates(target_gender, telegram_id)
        random.shuffle(candidates)

        for row in candidates:
            candidate_id = int(row["telegram_id"])
            if candidate_id == telegram_id:
                continue

            active_chat = await self.storage.get_active_chat(candidate_id)
            if active_chat:
                await self.storage.remove_from_queue(candidate_id)
                continue

            return candidate_id

        return None

    async def _activate_chat_pair(self, user1: int, user2: int) -> bool:
        if user1 == user2:
            return False

        user1_active = await self.storage.get_active_chat(user1)
        user2_active = await self.storage.get_active_chat(user2)
        if user1_active or user2_active:
            if user2_active:
                await self.storage.remove_from_queue(user2)
            return False

        await self.storage.remove_from_queue(user1)
        await self.storage.remove_from_queue(user2)

        a, b = normalize_pair(user1, user2)
        if not await self.storage.has_active_pair(a, b):
            await self.storage.create_chat(a, b)

        await asyncio.gather(
            self.storage.upsert_user(user1, status=STATUS_IN_CHAT),
            self.storage.upsert_user(user2, status=STATUS_IN_CHAT),
        )

        self._cache_pair(user1, user2)
        return True

    async def join_queue_and_match(self, telegram_id: int) -> MatchAction:
        async with self.state_lock:
            user = await self.storage.get_user(telegram_id)
            if not has_complete_profile(user):
                return MatchAction(state="need_profile")

            active_chat = await self.storage.get_active_chat(telegram_id)
            if active_chat:
                partner = self._extract_partner(active_chat, telegram_id)
                self._cache_pair(telegram_id, partner)
                return MatchAction(state="already_in_chat", partner_id=partner)

            if await self.storage.is_in_queue(telegram_id):
                return MatchAction(state="already_searching")

            await self.storage.add_to_queue(telegram_id, user["gender"], user["age_group"])
            await self.storage.upsert_user(telegram_id, status=STATUS_SEARCHING)

            candidate_id = await self._find_candidate(telegram_id, user["gender"])
            if not candidate_id:
                return MatchAction(state="searching")

            matched = await self._activate_chat_pair(telegram_id, candidate_id)
            if matched:
                return MatchAction(state="matched", partner_id=candidate_id)

            return MatchAction(state="searching")

    async def next_and_match(self, telegram_id: int) -> MatchAction:
        async with self.state_lock:
            user = await self.storage.get_user(telegram_id)
            if not has_complete_profile(user):
                return MatchAction(state="need_profile")

            previous_partner = None
            active_chat = await self.storage.get_active_chat(telegram_id)
            if active_chat:
                previous_partner = self._extract_partner(active_chat, telegram_id)
                a, b = normalize_pair(telegram_id, previous_partner)
                await self.storage.deactivate_chat(a, b)
                self._drop_pair(telegram_id, previous_partner)
                await asyncio.gather(
                    self.storage.upsert_user(previous_partner, status=STATUS_READY),
                    self.storage.remove_from_queue(previous_partner),
                )

            await self.storage.remove_from_queue(telegram_id)
            await self.storage.add_to_queue(telegram_id, user["gender"], user["age_group"])
            await self.storage.upsert_user(telegram_id, status=STATUS_SEARCHING)

            candidate_id = await self._find_candidate(telegram_id, user["gender"])
            if not candidate_id:
                return MatchAction(state="searching", previous_partner_id=previous_partner)

            matched = await self._activate_chat_pair(telegram_id, candidate_id)
            if matched:
                return MatchAction(
                    state="matched",
                    partner_id=candidate_id,
                    previous_partner_id=previous_partner,
                )

            return MatchAction(state="searching", previous_partner_id=previous_partner)

    async def disconnect_chat(self, telegram_id: int) -> Optional[int]:
        async with self.state_lock:
            chat = await self.storage.get_active_chat(telegram_id)
            if not chat:
                await self.storage.remove_from_queue(telegram_id)
                await self.storage.upsert_user(telegram_id, status=STATUS_READY)
                self.partner_cache.pop(telegram_id, None)
                return None

            partner = self._extract_partner(chat, telegram_id)
            a, b = normalize_pair(telegram_id, partner)
            await self.storage.deactivate_chat(a, b)
            self._drop_pair(telegram_id, partner)
            await asyncio.gather(
                self.storage.upsert_user(telegram_id, status=STATUS_READY),
                self.storage.upsert_user(partner, status=STATUS_READY),
                self.storage.remove_from_queue(telegram_id),
                self.storage.remove_from_queue(partner),
            )
            return partner


async def safe_send(
    bot: Bot,
    telegram_id: int,
    text: str,
    reply_markup: Optional[InlineKeyboardMarkup] = None,
) -> None:
    try:
        await bot.send_message(chat_id=telegram_id, text=text, reply_markup=reply_markup)
    except TelegramForbiddenError:
        logger.info("Cannot send message to user %s: bot blocked", telegram_id)
    except TelegramBadRequest as exc:
        logger.warning("Telegram bad request for user %s: %s", telegram_id, exc)
    except Exception:
        logger.exception("Failed to send message to user %s", telegram_id)


async def setup_commands(bot: Bot) -> None:
    commands = [
        BotCommand(command="start", description="Start / change profile"),
        BotCommand(command="chat", description="Find random chat"),
        BotCommand(command="next", description="Next partner"),
    ]
    await bot.set_my_commands(commands)


def build_router(engine: RandomChatEngine, bot: Bot) -> Router:
    router = Router()
    media_group_lock = asyncio.Lock()
    media_group_buffers: dict[tuple[int, str], list[Message]] = {}
    media_group_tasks: dict[tuple[int, str], asyncio.Task] = {}

    @router.message(CommandStart())
    async def cmd_start(message: Message) -> None:
        if not message.from_user:
            return

        telegram_id = message.from_user.id
        await engine.ensure_user(telegram_id)
        await safe_send(
            bot,
            telegram_id,
            tr(LANG_UZ, "choose_language"),
            reply_markup=language_keyboard(),
        )

    @router.callback_query(F.data.startswith("lang:"))
    async def on_language_selected(callback: CallbackQuery) -> None:
        if not callback.from_user or not callback.data:
            return

        telegram_id = callback.from_user.id
        language = callback.data.split(":", maxsplit=1)[1]
        if language not in SUPPORTED_LANGUAGES:
            await callback.answer()
            return

        await engine.ensure_user(telegram_id)
        await engine.storage.upsert_user(telegram_id, language=language)

        await callback.answer(tr(language, "language_saved"))

        user = await engine.storage.get_user(telegram_id)
        if not user or user.get("gender") not in GENDERS:
            await safe_send(
                bot,
                telegram_id,
                tr(language, "choose_gender"),
                reply_markup=gender_keyboard(language),
            )
            return

        if user.get("age_group") not in AGE_GROUPS:
            await safe_send(
                bot,
                telegram_id,
                tr(language, "choose_age"),
                reply_markup=age_keyboard(),
            )
            return

        await engine.storage.upsert_user(telegram_id, status=STATUS_READY)
        await safe_send(bot, telegram_id, tr(language, "profile_done"))

    @router.callback_query(F.data.startswith("gender:"))
    async def on_gender_selected(callback: CallbackQuery) -> None:
        if not callback.from_user or not callback.data:
            return

        telegram_id = callback.from_user.id
        user = await engine.ensure_user(telegram_id)
        language = normalize_lang(user.get("language") if user else None)

        if not user or user.get("language") not in SUPPORTED_LANGUAGES:
            await callback.answer()
            await safe_send(
                bot,
                telegram_id,
                tr(LANG_UZ, "choose_language"),
                reply_markup=language_keyboard(),
            )
            return

        gender = callback.data.split(":", maxsplit=1)[1]
        if gender not in GENDERS:
            await callback.answer()
            return

        await engine.storage.upsert_user(telegram_id, gender=gender)
        await callback.answer()
        await safe_send(
            bot,
            telegram_id,
            tr(language, "choose_age"),
            reply_markup=age_keyboard(),
        )

    @router.callback_query(F.data.startswith("age:"))
    async def on_age_selected(callback: CallbackQuery) -> None:
        if not callback.from_user or not callback.data:
            return

        telegram_id = callback.from_user.id
        user = await engine.ensure_user(telegram_id)
        language = normalize_lang(user.get("language") if user else None)

        if not user or user.get("language") not in SUPPORTED_LANGUAGES:
            await callback.answer()
            await safe_send(
                bot,
                telegram_id,
                tr(LANG_UZ, "choose_language"),
                reply_markup=language_keyboard(),
            )
            return

        age_group = callback.data.split(":", maxsplit=1)[1]
        if age_group not in AGE_GROUPS:
            await callback.answer()
            return

        await engine.storage.upsert_user(
            telegram_id,
            age_group=age_group,
            status=STATUS_READY,
        )
        await callback.answer()
        await safe_send(bot, telegram_id, tr(language, "profile_done"))

    @router.message(Command("chat"))
    async def cmd_chat(message: Message) -> None:
        if not message.from_user:
            return

        telegram_id = message.from_user.id
        await engine.ensure_user(telegram_id)

        action = await engine.join_queue_and_match(telegram_id)
        language = await engine.get_language(telegram_id)

        if action.state == "need_profile":
            await safe_send(bot, telegram_id, tr(language, "need_profile"))
            return

        if action.state == "already_in_chat":
            await safe_send(bot, telegram_id, tr(language, "already_in_chat"))
            return

        if action.state == "already_searching":
            await safe_send(bot, telegram_id, tr(language, "already_searching"))
            return

        if action.state == "matched" and action.partner_id:
            await safe_send(bot, telegram_id, tr(language, "matched"))
            partner_language = await engine.get_language(action.partner_id)
            await safe_send(bot, action.partner_id, tr(partner_language, "matched"))
            return

        await safe_send(bot, telegram_id, tr(language, "searching"))

    @router.message(Command("next"))
    async def cmd_next(message: Message) -> None:
        if not message.from_user:
            return

        telegram_id = message.from_user.id
        await engine.ensure_user(telegram_id)

        action = await engine.next_and_match(telegram_id)
        language = await engine.get_language(telegram_id)

        if action.previous_partner_id:
            partner_language = await engine.get_language(action.previous_partner_id)
            await safe_send(
                bot,
                action.previous_partner_id,
                tr(partner_language, "partner_left"),
            )

        if action.state == "need_profile":
            await safe_send(bot, telegram_id, tr(language, "need_profile"))
            return

        if action.state == "matched" and action.partner_id:
            await safe_send(bot, telegram_id, tr(language, "matched"))
            partner_language = await engine.get_language(action.partner_id)
            await safe_send(bot, action.partner_id, tr(partner_language, "matched"))
            return

        if action.previous_partner_id:
            await safe_send(bot, telegram_id, tr(language, "you_left"))
            return

        await safe_send(bot, telegram_id, tr(language, "searching"))

    async def notify_chat_disconnected(telegram_id: int) -> None:
        disconnected_partner = await engine.disconnect_chat(telegram_id)
        language = await engine.get_language(telegram_id)
        await safe_send(bot, telegram_id, tr(language, "partner_left"))
        if disconnected_partner:
            partner_language = await engine.get_language(disconnected_partner)
            await safe_send(
                bot,
                disconnected_partner,
                tr(partner_language, "partner_left"),
            )

    async def resolve_partner_or_notify(telegram_id: int) -> Optional[int]:
        partner_id = await engine.get_partner(telegram_id)
        if partner_id:
            return partner_id

        language = await engine.get_language(telegram_id)
        await safe_send(bot, telegram_id, tr(language, "not_in_chat"))
        return None

    async def relay_single_message(message: Message) -> None:
        if not message.from_user:
            return

        telegram_id = message.from_user.id
        partner_id = await resolve_partner_or_notify(telegram_id)
        if not partner_id:
            return

        try:
            await message.copy_to(chat_id=partner_id)
        except TelegramForbiddenError:
            await notify_chat_disconnected(telegram_id)
        except TelegramBadRequest as exc:
            logger.warning("Single message relay failed: %s", exc)
            await notify_chat_disconnected(telegram_id)
        except Exception:
            logger.exception("Unexpected relay error")
            language = await engine.get_language(telegram_id)
            await safe_send(bot, telegram_id, tr(language, "error"))

    async def relay_media_group(messages: list[Message]) -> None:
        if not messages or not messages[0].from_user:
            return

        sender_id = messages[0].from_user.id
        partner_id = await resolve_partner_or_notify(sender_id)
        if not partner_id:
            return

        ordered = sorted(messages, key=lambda msg: msg.message_id)
        message_ids = [msg.message_id for msg in ordered]

        try:
            copy_messages_method = getattr(bot, "copy_messages", None)
            if callable(copy_messages_method):
                await copy_messages_method(
                    chat_id=partner_id,
                    from_chat_id=sender_id,
                    message_ids=message_ids,
                )
                return

            for item in ordered:
                await item.copy_to(chat_id=partner_id)
        except TelegramForbiddenError:
            await notify_chat_disconnected(sender_id)
        except TelegramBadRequest as exc:
            logger.warning(
                "Media group batch relay failed (%s). Falling back to item-by-item.",
                exc,
            )
            try:
                for item in ordered:
                    await item.copy_to(chat_id=partner_id)
            except (TelegramForbiddenError, TelegramBadRequest):
                await notify_chat_disconnected(sender_id)
            except Exception:
                logger.exception("Unexpected fallback relay error")
                language = await engine.get_language(sender_id)
                await safe_send(bot, sender_id, tr(language, "error"))
        except Exception:
            logger.exception("Unexpected media group relay error")
            language = await engine.get_language(sender_id)
            await safe_send(bot, sender_id, tr(language, "error"))

    async def flush_media_group(group_key: tuple[int, str]) -> None:
        await asyncio.sleep(0.6)
        async with media_group_lock:
            messages = media_group_buffers.pop(group_key, [])
            media_group_tasks.pop(group_key, None)

        if messages:
            await relay_media_group(messages)

    async def queue_media_group_message(message: Message) -> None:
        if not message.from_user or not message.media_group_id:
            return

        group_key = (message.from_user.id, message.media_group_id)
        async with media_group_lock:
            media_group_buffers.setdefault(group_key, []).append(message)
            if group_key not in media_group_tasks:
                media_group_tasks[group_key] = asyncio.create_task(
                    flush_media_group(group_key)
                )

    @router.message()
    async def relay_messages(message: Message) -> None:
        if not message.from_user:
            return

        telegram_id = message.from_user.id

        if message.text and message.text.startswith("/"):
            language = await engine.get_language(telegram_id)
            await safe_send(bot, telegram_id, tr(language, "unknown_command"))
            return

        if message.media_group_id:
            await queue_media_group_message(message)
            return

        await relay_single_message(message)

    return router


async def main() -> None:
    load_dotenv()
    config = Config.from_env()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )

    bot = Bot(token=config.bot_token)
    try:
        storage = SQLiteStorage(config.sqlite_db_path)
        await storage.init_schema()
        engine = RandomChatEngine(storage)

        dp = Dispatcher()
        dp.include_router(build_router(engine, bot))

        await setup_commands(bot)
        await dp.start_polling(bot)
    finally:
        await bot.session.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Bot stopped")
