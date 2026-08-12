from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from cardinal import Cardinal

from telebot.types import Message, InlineKeyboardMarkup, InlineKeyboardButton
from tg_bot import CBT
from FunPayAPI.common.enums import MessageTypes

NAME = "AutoRecognizeLot"
VERSION = "1.0.1"
DESCRIPTION = "Автоответ покупателю по ID лота."
CREDITS = "@znecsov & @zap90a"
UUID = "8f7e2a91-3c4b-4d5e-9f6a-7b8c9d0e1f2a"
SETTINGS_PAGE = True
BIND_TO_DELETE = None

STORAGE_PATH = os.path.join("storage", "auto_recognize_lot.json")
log = logging.getLogger("FPC.AutoRecognizeLot")
LOT_ID_REGEX = r'/lots/offer\?id=(\d+)'
_lock = threading.Lock()
_states: dict[int, dict] = {}
_paid_chats: set[int] = set()


def _load() -> dict:
    if not os.path.exists(STORAGE_PATH):
        return {"rules": {}, "default_response": None, "cooldown_sec": 60}
    try:
        with open(STORAGE_PATH, encoding="utf-8") as f:
            d = json.load(f)
        d.setdefault("rules", {})
        d.setdefault("default_response", None)
        d.setdefault("cooldown_sec", 60)
        return d
    except Exception as e:
        log.error(f"[ARL] Ошибка чтения: {e}")
        return {"rules": {}, "default_response": None, "cooldown_sec": 60}


def _save(d: dict) -> None:
    os.makedirs("storage", exist_ok=True)
    try:
        with open(STORAGE_PATH, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=2)
    except Exception as e:
        log.error(f"[ARL] Ошибка записи: {e}")


def _detect_lot_id(cardinal: "Cardinal", chat_id: int) -> str | None:
    try:
        r = cardinal.account.method(
            "get", f"chat/?node={chat_id}", {"accept": "*/*"}, {}, raise_not_200=True)
        html = r.text if hasattr(r, "text") else str(r)
    except Exception:
        return str(chat_id)
    m = re.search(LOT_ID_REGEX, html) if html else None
    return m.group(1) if m else str(chat_id)


def _on_new_message(cardinal: "Cardinal", event) -> None:
    try:
        msg = event.message
        cid = msg.chat_id

        if msg.type is not None and msg.type != MessageTypes.NON_SYSTEM:
            _paid_chats.add(cid)
            log.info(
                f"[ARL] Системное сообщение в чате #{cid}, тип={msg.type}")
            return

        if msg.author_id in (0, cardinal.account.id) or not msg.text:
            return

        log.info(
            f"[ARL] Получено сообщение в чате #{cid}, текст: {msg.text[:50]}...")
        with _lock:
            data = _load()

        if cid in _paid_chats:
            log.info(
                f"[ARL] Пропуск первого сообщения после оплаты в чате #{cid}")
            _paid_chats.discard(cid)
            now = time.time()
            d2 = _load()
            d2.setdefault("last_sent", {})[str(cid)] = now
            _save(d2)
            return
        else:
            log.info(f"[ARL] Чат #{cid} НЕ в _paid_chats={_paid_chats}")

        now = time.time()
        last_sent_time = data.get("last_sent", {}).get(str(cid), 0)
        if now - last_sent_time < data.get("cooldown_sec", 60):
            log.info(f"[ARL] Кулдаун не истёк для чата #{cid}")
            return
        lot_id = _detect_lot_id(cardinal, cid)
        rule = data["rules"].get(lot_id) if lot_id else None
        text = (rule["response"] if rule and rule.get("enabled", True)
                else data.get("default_response"))
        if not text:
            log.info(f"[ARL] Нет текста ответа для чата #{cid}")
            return
        cardinal.send_message(cid, text, msg.chat_name)
        log.info(f"[ARL] Отправлен ответ в чат #{cid}")
        with _lock:
            d2 = _load()
            d2.setdefault("last_sent", {})[str(cid)] = now
            _save(d2)
    except Exception as e:
        log.error(f"[ARL] Ошибка: {e}", exc_info=True)


BIND_TO_NEW_MESSAGE = [_on_new_message]


def _on_new_order(cardinal: "Cardinal", event) -> None:
    try:
        order = event.order
        chat_id = order.chat_id if hasattr(order, 'chat_id') else None
        log.info(f"[ARL] _on_new_order: order={order}, chat_id={chat_id}")
        if chat_id:
            _paid_chats.add(chat_id)
            log.info(
                f"[ARL] Зафиксирована оплата в чате #{chat_id}, _paid_chats={_paid_chats}")
        else:
            log.warning(f"[ARL] Не удалось получить chat_id из заказа")
    except Exception as e:
        log.error(f"[ARL] Ошибка в _on_new_order: {e}", exc_info=True)


BIND_TO_NEW_ORDER = [_on_new_order]


def _kb_main() -> InlineKeyboardMarkup:
    kb = InlineKeyboardMarkup(row_width=2)
    kb.add(
        InlineKeyboardButton("📋 Список", callback_data="arl:list"),
        InlineKeyboardButton("➕ Добавить", callback_data="arl:add"),
    )
    kb.add(
        InlineKeyboardButton("✉ По умолчанию", callback_data="arl:default"),
        InlineKeyboardButton("⏱ Кулдаун", callback_data="arl:cooldown"),
    )
    return kb


def _on_plugin_settings(call, cardinal: "Cardinal") -> None:
    try:
        bot = cardinal.telegram.bot
        bot.answer_callback_query(call.id)
        cid = call.message.chat.id
        mid = call.message.id

        text = (
            "🧩 <b>AutoRecognizeLot</b>\n"
            "Автоответ покупателю по ID лота.\n\n"
            "📋 <b>Команды:</b>\n"
            "<code>/lot_respond</code> — открыть меню\n"
        )

        bot.edit_message_text(
            text, cid, mid, parse_mode="HTML", reply_markup=_kb_main())
    except Exception as e:
        log.error(f"[ARL] Ошибка _on_plugin_settings: {e}")


def _on_callback(call, cardinal: "Cardinal") -> None:
    try:
        data = call.data
        if isinstance(data, bytes):
            data = data.decode("utf-8")
        bot = cardinal.telegram.bot
        cid = call.message.chat.id

        with _lock:
            d = _load()

        if data == "arl:list":
            rules = d["rules"]
            if not rules:
                bot.send_message(
                    cid, "📋 Правил пока нет.\n/lot_respond add — добавить", reply_markup=_kb_main())
                return
            lines = [f"📋 <b>Правила</b> ({len(rules)}):"]
            for rid, r in rules.items():
                ic = "✅" if r.get("enabled", True) else "⛔"
                nm = r.get("lot_name") or f"ID {rid}"
                lines.append(f"{ic} {nm} (ID: {rid})")
            lines.append("\n/lot_respond rule ID — подробнее")
            bot.send_message(cid, "\n".join(lines),
                             parse_mode="HTML", reply_markup=_kb_main())

        elif data == "arl:add":
            _states[cid] = {"step": "add_lot_id"}
            bot.send_message(cid, (
                "➕ <b>Новое правило</b>\n\nВведите <b>ID лота</b> (число из URL товара):\n"
                "Пример: <code>22446</code>\n\nДля отмены: /cancel"
            ), parse_mode="HTML")

        elif data == "arl:default":
            _states[cid] = {"step": "default_response"}
            cur = d.get("default_response") or "(не задан)"
            bot.send_message(cid, (
                "✉ <b>Ответ по умолчанию</b>\n\n"
                f"Текущий: {cur}\n\n"
                "Введите новый текст (или <code>-</code> чтобы отключить):\n\n"
                "Для отмены: /cancel"
            ), parse_mode="HTML")

        elif data == "arl:cooldown":
            _states[cid] = {"step": "cooldown"}
            cur = d.get("cooldown_sec", 60)
            bot.send_message(cid, (
                "⏱ <b>Антиспам-кулдаун</b>\n\n"
                f"Текущий: {cur} сек.\n\n"
                "Введите новое значение (целое число, 0 = без ограничений):\n\n"
                "Для отмены: /cancel"
            ), parse_mode="HTML")

    except Exception as e:
        log.error(f"[ARL] Ошибка колбэка ({call.data}): {e}")


def _cmd_lot_respond(msg: Message, cardinal: "Cardinal", *args) -> None:
    bot = cardinal.telegram.bot
    parts = (msg.text or "").strip().split(maxsplit=1)
    cmd = parts[1].strip().lower() if len(parts) > 1 else ""
    cid = msg.chat.id

    if cid in _states:
        _on_text(msg, cardinal)
        return

    if not cmd or cmd in ("menu", "help"):
        bot.send_message(cid, (
            "🧩 <b>AutoRecognizeLot</b>\n"
            "Автоответ покупателю по ID лота.\n\n"
            "📋 <b>Команды:</b>\n"
            "<code>/lot_respond list</code> — список\n"
            "<code>/lot_respond add</code> — добавить\n"
            "<code>/lot_respond default</code> — по умолч.\n"
            "<code>/lot_respond cooldown</code> — антиспам\n"
            "<code>/lot_respond rule ID</code> — детали\n"
            "<code>/lot_respond toggle ID</code> — вкл/выкл\n"
            "<code>/lot_respond delete ID</code> — удалить"
        ), parse_mode="HTML", reply_markup=_kb_main())
        return

    with _lock:
        d = _load()

    if cmd == "list":
        rules = d["rules"]
        if not rules:
            bot.send_message(
                cid, "📋 Правил нет. /lot_respond add", reply_markup=_kb_main())
            return
        lines = [f"📋 <b>Правила</b> ({len(rules)}):"]
        for rid, r in rules.items():
            lines.append(
                f"{'✅' if r.get('enabled', True) else '⛔'} {r.get('lot_name') or f'ID {rid}'} (ID: {rid})")
        lines.append("\n/lot_respond rule ID — подробнее")
        bot.send_message(cid, "\n".join(lines),
                         parse_mode="HTML", reply_markup=_kb_main())

    elif cmd.startswith("rule "):
        rid = cmd.split(" ", 1)[1]
        r = d["rules"].get(rid)
        if not r:
            bot.send_message(cid, f"❌ Правило {rid} не найдено.")
            return
        st = "включено ✅" if r.get("enabled", True) else "отключено ⛔"
        nl = f" (<b>{r['lot_name']}</b>)" if r.get("lot_name") else ""
        bot.send_message(cid, (
            f"📦 <b>ID лота:</b> {r['lot_id']}{nl}\n"
            f"💬 <b>Ответ:</b>\n{r['response']}\n\n"
            f"Статус: {st}\n\n"
            f"/lot_respond toggle {rid} — вкл/выкл\n"
            f"/lot_respond delete {rid} — удалить"
        ), parse_mode="HTML")

    elif cmd.startswith("toggle "):
        rid = cmd.split(" ", 1)[1]
        r = d["rules"].get(rid)
        if not r:
            bot.send_message(cid, f"❌ Правило {rid} не найдено.")
            return
        r["enabled"] = not r.get("enabled", True)
        _save(d)
        bot.send_message(
            cid, f"✅ Правило {rid} {'включено ✅' if r['enabled'] else 'отключено ⛔'}", parse_mode="HTML")

    elif cmd.startswith("delete "):
        rid = cmd.split(" ", 1)[1]
        if rid not in d["rules"]:
            bot.send_message(cid, f"❌ Правило {rid} не найдено.")
            return
        del d["rules"][rid]
        _save(d)
        bot.send_message(cid, f"🗑 Правило {rid} удалено.")

    elif cmd == "add":
        _states[cid] = {"step": "add_lot_id"}
        bot.send_message(
            cid, "➕ Введите <b>ID лота</b> (число):\nПример: <code>22446</code>\n\nДля отмены: /cancel", parse_mode="HTML")

    elif cmd == "default":
        _states[cid] = {"step": "default_response"}
        cur = d.get("default_response") or "(не задан)"
        bot.send_message(
            cid, f"✉ <b>Ответ по умолчанию</b>\n\nТекущий: {cur}\n\nВведите новый текст (или <code>-</code> отключить):\n\nДля отмены: /cancel", parse_mode="HTML")

    elif cmd == "cooldown":
        _states[cid] = {"step": "cooldown"}
        cur = d.get("cooldown_sec", 60)
        bot.send_message(
            cid, f"⏱ <b>Кулдаун</b>\n\nТекущий: {cur} сек.\n\nВведите целое число:\n\nДля отмены: /cancel", parse_mode="HTML")

    else:
        bot.send_message(cid, f"❌ Неизвестно. /lot_respond — меню")


def _on_text(msg: Message, cardinal: "Cardinal", *args) -> None:
    cid = msg.chat.id
    text = (msg.text or "").strip()
    state = _states.get(cid)
    bot = cardinal.telegram.bot

    if not state:
        return
    if text.startswith("/cancel"):
        _states.pop(cid, None)
        bot.send_message(cid, "❌ Отменено.\n/lot_respond — меню",
                         reply_markup=_kb_main())
        return

    step = state.get("step", "")

    if step == "add_lot_id":
        if not text.isdigit():
            bot.send_message(cid, "⚠ ID лота должен быть числом.")
            return
        with _lock:
            d = _load()
            if text in d["rules"]:
                bot.send_message(cid, f"⚠ Правило {text} уже существует.")
                return
        _states[cid] = {"step": "add_lot_name", "lot_id": text}
        bot.send_message(
            cid, f"ID лота: <b>{text}</b>\n\nВведите <b>название товара</b> (или <code>-</code> пропустить):", parse_mode="HTML")

    elif step == "add_lot_name":
        _states[cid] = {"step": "add_response", "lot_id": state["lot_id"],
                        "lot_name": None if text == "-" else text}
        bot.send_message(
            cid, f"💬 Введите <b>текст ответа</b> для лота {state['lot_id']}:", parse_mode="HTML")

    elif step == "add_response":
        with _lock:
            d = _load()
            d["rules"][state["lot_id"]] = {
                "lot_id": state["lot_id"], "lot_name": state.get("lot_name"),
                "response": text, "enabled": True,
            }
            _save(d)
        _states.pop(cid, None)
        bot.send_message(
            cid, f"✅ <b>Правило добавлено!</b>\n\n/lot_respond rule {state['lot_id']} — управление", parse_mode="HTML", reply_markup=_kb_main())

    elif step == "default_response":
        with _lock:
            d = _load()
            d["default_response"] = None if text == "-" else text
            _save(d)
        _states.pop(cid, None)
        bot.send_message(cid, "✅ Ответ по умолчанию обновлён.",
                         reply_markup=_kb_main())

    elif step == "cooldown":
        if not text.isdigit():
            bot.send_message(cid, "⚠ Введите целое число.")
            return
        with _lock:
            d = _load()
            d["cooldown_sec"] = int(text)
            _save(d)
        _states.pop(cid, None)
        bot.send_message(
            cid, f"✅ Кулдаун установлен: {text} сек.", reply_markup=_kb_main())


def _on_pre_init(cardinal: "Cardinal") -> None:
    try:
        tg = cardinal.telegram
        if tg is None:
            log.warning("[ARL] Нет Telegram.")
            return

        tg.cbq_handler(
            lambda call: _on_plugin_settings(call, cardinal),
            lambda c: bool(c.data) and (
                isinstance(c.data, str) and c.data.startswith(f"{CBT.PLUGIN_SETTINGS}:{UUID}:") or
                isinstance(c.data, bytes) and c.data.startswith(
                    f"{CBT.PLUGIN_SETTINGS}:{UUID}:".encode())
            )
        )
        log.info("[ARL] ✅ cbq_handler для страницы плагина (PRE_INIT)")

        tg.cbq_handler(
            lambda call: _on_callback(call, cardinal),
            lambda c: bool(c.data) and (
                isinstance(c.data, str) and c.data.startswith("arl:") or
                isinstance(c.data, bytes) and c.data.startswith(b"arl:")
            )
        )
        log.info("[ARL] ✅ cbq_handler для кнопок (PRE_INIT)")
    except Exception as e:
        log.error(f"[ARL] ❌ PRE_INIT: {e}")


BIND_TO_PRE_INIT = [_on_pre_init]


def _on_post_init(cardinal: "Cardinal", *args) -> None:
    try:
        tg = cardinal.telegram
        if tg is None or tg.bot is None:
            log.warning("[ARL] Нет Telegram.")
            return

        bot = tg.bot

        bot.register_message_handler(
            lambda m: _cmd_lot_respond(m, cardinal), commands=["lot_respond"]
        )
        bot.register_message_handler(
            lambda m: _on_text(m, cardinal),
            func=lambda m: m.chat.id in _states,
            content_types=["text"]
        )

        try:
            from telebot.types import BotCommand
            bot.set_my_commands([
                BotCommand("lot_respond", "AutoRecognizeLot — автоответы")
            ])
        except Exception:
            pass

        log.info("[ARL] ✅ Инициализирован (POST_INIT)")
    except Exception as e:
        log.error(f"[ARL] ❌ POST_INIT: {e}", exc_info=True)


BIND_TO_POST_INIT = [_on_post_init]
