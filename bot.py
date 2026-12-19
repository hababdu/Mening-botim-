"""Shaxsiy xabarlar, kanal va izohlar uchun Telegram yordamchi bot."""
import asyncio
import hashlib
import logging
import os
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import (BusinessConnection, CallbackQuery, InlineKeyboardButton,
                           InlineKeyboardMarkup, Message)
from aiohttp import web

from ai import AI
from db import DB

log = logging.getLogger("bot")
TZ = ZoneInfo("Asia/Tashkent")
OWNER_ID = int(os.getenv("OWNER_ID", "0"))
CHANNEL_ID = os.getenv("CHANNEL_ID", "")          # @kanalim yoki -100...
DAILY_LIMIT = int(os.getenv("DAILY_LIMIT", "300"))  # byudjetni himoya qiladi
DEBOUNCE = float(os.getenv("DEBOUNCE", "8"))        # ketma-ket xabarlarni yig'ish (soniya)
MAX_PER_DAY = int(os.getenv("MAX_PER_DAY", "3"))
PLAN_DAYS = int(os.getenv("PLAN_DAYS", "7"))
PAUSE = 30 * 60                                     # o'zingiz yozsangiz, bot shu chatda jim turadi

router = Router()
db: DB = None
ai: AI = None
buffers: dict = {}
paused: dict = {}
tasks: set = set()


def now():
    return datetime.now(TZ)


def buttons(*rows):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=t, callback_data=d) for t, d in row] for row in rows])


async def knowledge():
    facts = await db.all("SELECT text FROM facts ORDER BY id")
    samples = await db.all("SELECT text FROM samples ORDER BY id DESC LIMIT 25")
    return "\n".join(f["text"] for f in facts), "\n---\n".join(s["text"] for s in samples)


async def remember(chat, role, text):
    await db.run("INSERT INTO history (chat, role, text) VALUES ($1, $2, $3)", chat, role, text[:2000])
    await db.run("DELETE FROM history WHERE chat=$1 AND id NOT IN "
                 "(SELECT id FROM history WHERE chat=$1 ORDER BY id DESC LIMIT 12)", chat)


async def within_limit():
    key = f"used:{now():%Y-%m-%d}"
    used = int(await db.get(key, "0"))
    if used >= DAILY_LIMIT:
        return False
    await db.set(key, used + 1)
    return True


# ---------- Javob berish ----------

async def escalate(bot, msg, question, draft):
    row = await db.one(
        "INSERT INTO pending (chat_id, conn, reply_to, question, draft) VALUES ($1,$2,$3,$4,$5) RETURNING id",
        msg.chat.id, msg.business_connection_id, msg.message_id, question[:1500], draft[:2500])
    pid = row["id"]
    name = msg.from_user.full_name if msg.from_user else msg.chat.title
    rows = [[("✅ Yuborish", f"p:send:{pid}")]] if draft else []
    rows.append([("✖️ O'tkazib yuborish", f"p:skip:{pid}")])
    sent = await bot.send_message(
        OWNER_ID,
        f"❓ {name} yozdi:\n{question[:1500]}\n\n✍️ Qoralama:\n{draft[:2000] or '(yo‘q)'}\n\n"
        "O'zingiz javob bermoqchi bo'lsangiz, shu xabarga reply qiling.",
        reply_markup=buttons(*rows))
    await db.set(f"ask:{sent.message_id}", pid)


async def notify_lead(bot, msg, question, note, urgent):
    u = msg.from_user
    who = f"{u.full_name}" + (f" (@{u.username})" if u and u.username else "") if u else msg.chat.title
    link = f"tg://user?id={u.id}" if u else ""
    head = "🚨 SHOSHILINCH: og'ir holat belgisi" if urgent else "🛒 Yangi buyurtma/so'rov"
    await bot.send_message(OWNER_ID, f"{head}\n{who}\n{link}\n\n{note or '-'}\n\nOxirgi xabar:\n{question[:600]}",
                           parse_mode=None)


async def respond(bot, msg, question, where):
    chat = f"{msg.business_connection_id or ''}:{msg.chat.id}"
    if msg.business_connection_id and time.time() < paused.get(msg.chat.id, 0):
        return
    if not await within_limit():
        await escalate(bot, msg, question, "")
        return
    past = await db.all("SELECT role, text FROM history WHERE chat=$1 ORDER BY id", chat)
    facts, samples = await knowledge()
    try:
        res = await ai.answer(facts, samples, "\n".join(f"{h['role']}: {h['text']}" for h in past),
                              question, where)
    except Exception:
        log.exception("AI xatosi")
        res = {"action": "escalate", "text": ""}
    await remember(chat, "foydalanuvchi", question)
    action, text = res["action"], res["text"].strip()
    note = (res.get("note") or "").strip()
    urgent = action == "crisis"
    if action in ("lead", "crisis"):
        await notify_lead(bot, msg, question, note, urgent)
        action = "reply"
    # qoralama rejimida oddiy javobni egasi tasdiqlaydi; inqiroz xabari esa kutmaydi
    if action == "reply" and not urgent and await db.get("mode", "auto") == "tekshiruv":
        action = "escalate"
    if action == "reply" and text:
        # kutish paytida egasi o'zi javob yozgan bo'lishi mumkin
        if msg.business_connection_id and time.time() < paused.get(msg.chat.id, 0):
            return
        try:
            await bot.send_message(msg.chat.id, text[:4000], parse_mode=None,
                                   business_connection_id=msg.business_connection_id,
                                   reply_to_message_id=None if msg.business_connection_id else msg.message_id)
        except Exception:
            log.exception("Yuborib bo'lmadi")
            await escalate(bot, msg, question, text)
            return
        await remember(chat, "egasi", text)
    elif action != "ignore":
        await escalate(bot, msg, question, text)


async def queue(bot, msg, where):
    """Odam ketma-ket yozgan xabarlarni birlashtirib, bitta javob beradi."""
    text = msg.text or msg.caption
    if not text:
        await escalate(bot, msg, "[ovozli xabar, rasm yoki fayl]", "")
        return
    key = (msg.business_connection_id, msg.chat.id, msg.from_user.id if msg.from_user else 0)
    buf = buffers.setdefault(key, {"texts": [], "task": None, "msg": msg})
    buf["texts"].append(text)
    buf["msg"] = msg
    if buf["task"]:
        buf["task"].cancel()

    async def later():
        await asyncio.sleep(DEBOUNCE)
        item = buffers.pop(key)
        await respond(bot, item["msg"], "\n".join(item["texts"]), where)

    buf["task"] = task = asyncio.create_task(later())
    tasks.add(task)
    task.add_done_callback(tasks.discard)


# ---------- Telegram Business: sizning shaxsiy chatlaringiz ----------

@router.business_connection()
async def connected(conn: BusinessConnection, bot: Bot):
    if conn.user.id != OWNER_ID:
        return
    await db.set("conn", conn.id if conn.is_enabled else "")
    can = bool(conn.rights and conn.rights.can_reply)
    await bot.send_message(OWNER_ID, "🔌 Uzildi." if not conn.is_enabled else
                           f"🔌 Akkauntingizga ulandim. Javob yozish ruxsati: {'bor' if can else 'YOQ'}")


@router.business_message()
async def business(msg: Message, bot: Bot):
    if msg.business_connection_id != await db.get("conn"):
        return  # begona akkaunt botni ulagan bo'lsa, ishlamaymiz
    if msg.sender_business_bot:
        return  # o'zimiz yuborgan xabar
    if msg.from_user.id == OWNER_ID:
        paused[msg.chat.id] = time.time() + PAUSE
        if msg.text:
            await remember(f"{msg.business_connection_id}:{msg.chat.id}", "egasi", msg.text)
        return
    if msg.from_user.is_bot:
        return
    await queue(bot, msg, "egasining shaxsiy chati")


# ---------- Egasi buyruqlari ----------

owner = Router()
owner.message.filter(F.chat.type == "private", F.from_user.id == OWNER_ID)
owner.callback_query.filter(F.from_user.id == OWNER_ID)

HELP = """Buyruqlar:
/sotuv — konsultatsiya va mahsulot ma'lumotini yuklash
/bilim matn — bot biladigan ma'lumot qo'shish (kurs, narx, jadval, manzil)
/uslub matn — o'zingiz yozgan namunaviy javob yoki post
/korish — kiritilganlarni ko'rish
/ochir bilim 3 — yozuvni o'chirish
/rejim auto | tekshiruv — oddiy javoblar o'zi ketsinmi
/reja 7 senariy — 1–14 kunlik kontent reja
/post mavzu — bitta post qoralamasi
/avto on | off — yangi rejalar tasdiqsiz chiqsinmi
/senariy matn — kanal senariysi (mavzu, vaqtlar, uslub)
/kanal_avto on | off — kanalni bot o'zi yuritsin
/kanal — holat
/navbat — rejadagi postlar"""


@owner.message(Command("start", "help"))
async def help_(msg: Message):
    await msg.answer(HELP)


SOTUV_FACTS = [
    "Psixolog Muxlisa Po'latova individual konsultatsiyasi: AYOLLAR bilan ishlaydi (erkaklar so'rasa, egasiga uzat). "
    "Mavzular: oilaviy muammolar, stress, tanadagi va ruhdagi yetishmovchiliklar, Allohga bog'lanish ilmi, ichki sokinlik.",
    "Konsultatsiya narxi (odatdagi): oflayn 100$, onlayn 50$. HOZIR AKSIYA: oflayn 300 000 so'm, onlayn 150 000 so'm. "
    "Aksiya qachon tugashini bilmaysan, muddat o'ylab topma. Davomiylik, qabul vaqti va manzil kiritilmagan: so'rashsa, egasiga uzat.",
    "\"Vujudga shifo\" tabiiy mahsuloti: qora sedana, asal va zaytun yog'i aralashmasi, Qur'on oyatlari bilan ruqiya qilingan. "
    "Egasining aytishicha, tabiiy immunitetni ko'tarishga, stressga, oshqozon-ichak faoliyatiga va qon ko'payishiga yordam beradi deb ishlatiladi. "
    "Bu dori emas va natijaga kafolat yo'q. Narxi 225 000 so'm, yetkazib berish bepul. "
    "Ishlab chiqaruvchining sertifikati bor (tibbiy ruxsatnoma emas). Hajmi, ishlatish tartibi va muddati kiritilmagan: so'rashsa, egasiga uzat.",
    "Sotuv tartibi: mijoz xohlasa, ism, telefon raqami va konsultatsiya formati (onlayn/oflayn) yoki mahsulot uchun yetkazish manzilini so'ra. "
    "To'lovni egasi o'zi kelishadi, sen to'lov ma'lumoti berma.",
]


@owner.message(Command("sotuv"))
async def sales_setup(msg: Message):
    await db.run("DELETE FROM facts WHERE text LIKE '[sotuv]%'")
    for t in SOTUV_FACTS:
        await db.run("INSERT INTO facts (text) VALUES ($1)", "[sotuv] " + t)
    await msg.answer("✅ Konsultatsiya va \"Vujudga shifo\" ma'lumotlari yuklandi. Ko'rish: /korish. "
                     "Narx yoki shartlar o'zgarsa, /ochir bilim N bilan eskisini o'chirib, /bilim bilan yangisini yozing. "
                     "Avval /rejim tekshiruv da sinab ko'ring.")


@owner.message(Command("bilim", "uslub"))
async def add(msg: Message, command: CommandObject):
    table = "facts" if command.command == "bilim" else "samples"
    if not command.args:
        return await msg.answer(f"Matn bilan yozing: /{command.command} ...")
    await db.run(f"INSERT INTO {table} (text) VALUES ($1)", command.args)
    await msg.answer("✅ Saqlandi")


@owner.message(Command("korish"))
async def show(msg: Message):
    out = []
    for name, table in (("bilim", "facts"), ("uslub", "samples")):
        rows = await db.all(f"SELECT id, text FROM {table} ORDER BY id")
        out.append(f"— {name} —\n" + ("\n".join(f"{r['id']}. {r['text'][:200]}" for r in rows) or "(bo'sh)"))
    text = "\n\n".join(out)
    for i in range(0, len(text), 4000):
        await msg.answer(text[i:i + 4000], parse_mode=None)


@owner.message(Command("ochir"))
async def delete(msg: Message, command: CommandObject):
    parts = (command.args or "").split()
    if len(parts) != 2 or parts[0] not in ("bilim", "uslub") or not parts[1].isdigit():
        return await msg.answer("Masalan: /ochir bilim 3")
    table = "facts" if parts[0] == "bilim" else "samples"
    await db.run(f"DELETE FROM {table} WHERE id=$1", int(parts[1]))
    await msg.answer("🗑 O'chirildi")


@owner.message(Command("rejim", "avto"))
async def setting(msg: Message, command: CommandObject):
    key, allowed = ("mode", ("auto", "tekshiruv")) if command.command == "rejim" else ("avto", ("on", "off"))
    if command.args not in allowed:
        return await msg.answer(f"/{command.command} {' | '.join(allowed)}")
    await db.set(key, command.args)
    await msg.answer(f"✅ {command.command}: {command.args}")


def post_buttons(pid, status):
    row = [("✅ Tasdiqlash", f"r:ok:{pid}")] if status == "draft" else []
    return buttons(row + [("✖️ Bekor", f"r:no:{pid}")], [("🚀 Hozir chiqarish", f"r:now:{pid}")])


async def add_post(bot, when, text, status):
    row = await db.one("INSERT INTO posts (publish_at, text, status) VALUES ($1,$2,$3) RETURNING id",
                       when.strftime("%Y-%m-%d %H:%M"), text[:4000], status)
    mark = "avto ✅" if status == "ok" else "qoralama"
    await bot.send_message(OWNER_ID, f"#{row['id']} · {when:%d.%m %H:%M} · {mark}\n\n{text[:3900]}",
                           reply_markup=post_buttons(row["id"], status), parse_mode=None)


@owner.message(Command("reja", "post"))
async def plan(msg: Message, command: CommandObject, bot: Bot):
    args = command.args or ""
    days, topic = 1, args
    if command.command == "reja":
        head, _, rest = args.partition(" ")
        if not head.isdigit() or not 1 <= int(head) <= 14:
            return await msg.answer("Masalan: /reja 7 Python boshlovchilar uchun, har kuni 19:00 da")
        days, topic = int(head), rest
    if not topic.strip():
        return await msg.answer("Mavzu yoki senariyni yozing.")
    if not await within_limit():
        return await msg.answer("Bugungi AI limiti tugadi.")
    await msg.answer("✍️ Tayyorlayapman...")
    facts, samples = await knowledge()
    extra = " Faqat BITTA post yoz." if command.command == "post" else ""
    try:
        posts = await ai.plan(facts, samples, topic + extra, days, f"{now():%Y-%m-%d %H:%M}")
    except Exception:
        log.exception("Reja xatosi")
        return await msg.answer("AI xatosi. Birozdan keyin qayta urinib ko'ring.")
    if command.command == "post":
        posts = posts[:1]
    status = "ok" if await db.get("avto", "off") == "on" and command.command == "reja" else "draft"
    await schedule(bot, posts, status, now())



@owner.message(Command("senariy"))
async def set_brief(msg: Message, command: CommandObject):
    if not command.args:
        return await msg.answer("Kanal senariysini yozing. Masalan:\n/senariy Python boshlovchilar kanali. "
                                "Har kuni 09:00 da foydali maslahat, 19:00 da kichik topshiriq, "
                                "yakshanba kuni haftalik xulosa. Kurs haqida haftasiga bir marta eslatma.")
    await db.set("senariy", command.args)
    await msg.answer("✅ Senariy saqlandi. Ishga tushirish: /kanal_avto on")


@owner.message(Command("kanal_avto"))
async def channel_auto(msg: Message, command: CommandObject, bot: Bot):
    if command.args not in ("on", "off"):
        return await msg.answer("/kanal_avto on | off")
    if command.args == "on":
        if not CHANNEL_ID:
            return await msg.answer("Avval Render'da CHANNEL_ID ni kiriting va botni kanalga admin qiling.")
        if not await db.get("senariy"):
            return await msg.answer("Avval /senariy bilan kanal senariysini yozing.")
        try:
            me = await bot.get_chat_member(CHANNEL_ID, bot.id)
            if me.status != "administrator" or not getattr(me, "can_post_messages", False):
                return await msg.answer("Bot kanalda post yozish huquqiga ega admin emas.")
        except Exception as e:
            return await msg.answer(f"Kanalga kira olmadim: {e}"[:300])
    await db.set("kanal_avto", command.args)
    last_topup[0] = 0
    await msg.answer("✅ Kanal mustaqil boshqaruvi: " + ("YOQILDI. Reja tuzilmoqda." if command.args == "on"
                                                           else "o'chirildi. Rejadagi postlar qoladi, /navbat dan bekor qiling."))


@owner.message(Command("kanal"))
async def channel_status(msg: Message):
    n = await db.one("SELECT COUNT(*) AS n FROM posts WHERE status='ok'")
    nxt = await db.one("SELECT publish_at FROM posts WHERE status='ok' ORDER BY publish_at LIMIT 1")
    await msg.answer(f"Kanal: {CHANNEL_ID or 'ulanmagan'}\nMustaqil rejim: {await db.get('kanal_avto', 'off')}\n"
                     f"Rejadagi postlar: {n['n']}, eng yaqini: {nxt['publish_at'] if nxt else '-'}\n"
                     f"Senariy: {(await db.get('senariy')) or '(yo‘q)'}")


@owner.message(Command("navbat"))
async def agenda(msg: Message):
    rows = await db.all("SELECT * FROM posts WHERE status IN ('draft','ok') ORDER BY publish_at LIMIT 20")
    if not rows:
        return await msg.answer("Navbat bo'sh.")
    for r in rows:
        await msg.answer(f"#{r['id']} · {r['publish_at']} · {r['status']}\n\n{r['text'][:600]}",
                         reply_markup=post_buttons(r["id"], r["status"]), parse_mode=None)


async def publish(bot, pid):
    # status'ni avval band qilamiz: bir post ikki marta chiqmasin
    post = await db.one("UPDATE posts SET status='sending' WHERE id=$1 AND status IN ('draft','ok') "
                        "RETURNING text", pid)
    if not post:
        return False
    try:
        await bot.send_message(CHANNEL_ID, post["text"], parse_mode=None)
    except Exception as e:
        log.exception("Kanalga chiqmadi")
        await db.run("UPDATE posts SET status='error' WHERE id=$1", pid)
        await bot.send_message(OWNER_ID, f"⚠️ #{pid} kanalga chiqmadi: {e}", parse_mode=None)
        return False
    await db.run("UPDATE posts SET status='sent' WHERE id=$1", pid)
    return True


@owner.callback_query(F.data.startswith("r:"))
async def post_action(cb: CallbackQuery, bot: Bot):
    _, act, pid = cb.data.split(":")
    pid = int(pid)
    if act == "now":
        note = "Chiqarildi" if await publish(bot, pid) else "Chiqarilmadi"
    else:
        new, old = ("ok", "('draft')") if act == "ok" else ("cancelled", "('draft','ok')")
        row = await db.one(f"UPDATE posts SET status=$1 WHERE id=$2 AND status IN {old} RETURNING id", new, pid)
        note = ("Tasdiqlandi" if act == "ok" else "Bekor qilindi") if row else "Allaqachon hal qilingan"
    await cb.answer(note)


async def deliver(bot, pid, text=None):
    """Kutayotgan savolga egasi tasdiqlagan javobni yuboradi."""
    p = await db.one("UPDATE pending SET status='done' WHERE id=$1 AND status='new' RETURNING *", pid)
    if not p:
        return "Allaqachon hal qilingan"
    answer = text or p["draft"]
    try:
        await bot.send_message(p["chat_id"], answer[:4000], parse_mode=None,
                               business_connection_id=p["conn"],
                               reply_to_message_id=None if p["conn"] else p["reply_to"])
    except Exception as e:
        log.exception("Javob ketmadi")
        await db.run("UPDATE pending SET status='new' WHERE id=$1", pid)
        return f"Yuborilmadi: {e}"[:190]
    await remember(f"{p['conn'] or ''}:{p['chat_id']}", "egasi", answer)
    if text:  # o'z qo'lingiz bilan yozgan javobdan uslub o'rganadi
        await db.run("INSERT INTO samples (text) VALUES ($1)",
                     f"Savol: {p['question'][:300]}\nJavob: {text[:700]}")
    return "Yuborildi ✅"


@owner.callback_query(F.data.startswith("p:"))
async def pending_action(cb: CallbackQuery, bot: Bot):
    _, act, pid = cb.data.split(":")
    if act == "skip":
        await db.run("UPDATE pending SET status='skip' WHERE id=$1 AND status='new'", int(pid))
        return await cb.answer("O'tkazib yuborildi")
    await cb.answer(await deliver(bot, int(pid)))


@owner.message(F.reply_to_message, F.text)
async def manual(msg: Message, bot: Bot):
    pid = await db.get(f"ask:{msg.reply_to_message.message_id}")
    if pid:
        await msg.answer(await deliver(bot, int(pid), msg.text))


@owner.message()
async def unknown(msg: Message):
    await msg.answer(HELP)


# ---------- Obunachilar: botga yozganlar va kanal izohlari ----------

public = Router()


@public.message(F.chat.type == "private", Command("start"))
async def hello(msg: Message):
    await msg.answer("Assalomu alaykum! Men yordamchi botman. Savolingizni yozing.")


@public.message(F.chat.type == "private")
async def direct(msg: Message, bot: Bot):
    await queue(bot, msg, "botga kelgan murojaat")



@public.channel_post()
async def seen_channel_post(msg: Message):
    text = msg.text or msg.caption
    if not text or not CHANNEL_ID:
        return
    if CHANNEL_ID.lstrip("@").lower() not in (msg.chat.username or "").lower() and str(msg.chat.id) != CHANNEL_ID:
        return
    await db.run("INSERT INTO posts (publish_at, text, status) VALUES ($1,$2,'sent')",
                 f"{now():%Y-%m-%d %H:%M}", text[:4000])
    await db.run("INSERT INTO samples (text) VALUES ($1)", text[:800])
    await db.run("DELETE FROM samples WHERE id NOT IN (SELECT id FROM samples ORDER BY id DESC LIMIT 60)")


async def our_group(bot):
    """Kanalga ulangan muhokama guruhi. Boshqa guruhlarda bot jim turadi."""
    cached = await db.get(f"group:{CHANNEL_ID}")
    if not cached and CHANNEL_ID:
        chat = await bot.get_chat(CHANNEL_ID)
        cached = str(chat.linked_chat_id or "")
        if cached:
            await db.set(f"group:{CHANNEL_ID}", cached)
    return cached


@public.message(F.chat.type == "supergroup")
async def comment(msg: Message, bot: Bot):
    # kanal postlari, adminlar va botlarga javob yozmaymiz
    if msg.is_automatic_forward or msg.sender_chat or not msg.from_user or msg.from_user.is_bot:
        return
    if msg.from_user.id == OWNER_ID or not (msg.text or msg.caption):
        return
    if str(msg.chat.id) != await our_group(bot):
        return
    await queue(bot, msg, "kanal izohlari (hamma ko'radi)")


# ---------- Ishga tushirish ----------


async def recent_posts(n=12):
    rows = await db.all("SELECT text FROM posts WHERE status IN ('sent','ok','draft') "
                        "ORDER BY id DESC LIMIT $1", n)
    return "\n---\n".join(r["text"][:300] for r in rows)


async def schedule(bot, posts, status, start, quiet=False):
    """AI rejasini vaqtlarga qo'yadi. Birinchi kun vaqti o'tgan bo'lsa, ertadan boshlaydi."""
    first = [p["time"] for p in posts if p["day"] == 1]
    if first and min(first) <= f"{start:%H:%M}" and start.date() == now().date():
        start += timedelta(days=1)
    per_day = {}
    made = []
    for p in posts:
        day = max(int(p["day"]), 1)
        per_day[day] = per_day.get(day, 0) + 1
        if per_day[day] > MAX_PER_DAY or not p["text"].strip():
            continue  # kuniga cheklov: bot kanalni spamlamasin
        try:
            hh, mm = map(int, p["time"].split(":"))
            when = (start + timedelta(days=day - 1)).replace(hour=hh, minute=mm)
        except ValueError:
            when = (start + timedelta(days=day - 1)).replace(hour=19, minute=0)
        if when <= now():
            when = now() + timedelta(minutes=5)
        made.append(when)
        if quiet:
            row = await db.one("INSERT INTO posts (publish_at, text, status) VALUES ($1,$2,$3) RETURNING id",
                               when.strftime("%Y-%m-%d %H:%M"), p["text"][:4000], status)
        else:
            await add_post(bot, when, p["text"], status)
    return made


async def top_up(bot):
    """Mustaqil rejim: reja 2 kundan qisqa qolsa, senariy bo'yicha yangisini o'zi tuzadi."""
    if await db.get("kanal_avto", "off") != "on" or not CHANNEL_ID:
        return
    brief = await db.get("senariy")
    if not brief:
        return
    last = await db.one("SELECT MAX(publish_at) AS m FROM posts WHERE status IN ('ok','sending')")
    horizon = now() + timedelta(days=2)
    if last and last["m"] and datetime.strptime(last["m"], "%Y-%m-%d %H:%M").replace(tzinfo=TZ) > horizon:
        return
    # xato bo'lsa har soatda urinmaymiz: kuniga bir marta xabar beramiz
    if await db.get("topup_fail") == f"{now():%Y-%m-%d}":
        return
    if not await within_limit():
        return
    facts, samples = await knowledge()
    try:
        posts = await ai.plan(facts, samples, brief, PLAN_DAYS, f"{now():%Y-%m-%d %H:%M}", await recent_posts())
        start = now()
        if last and last["m"]:
            start = max(start, datetime.strptime(last["m"], "%Y-%m-%d %H:%M").replace(tzinfo=TZ) + timedelta(days=1))
            start = start.replace(hour=0, minute=0)
        made = await schedule(bot, posts, "ok", start, quiet=True)
    except Exception:
        log.exception("Avto-reja xatosi")
        await db.set("topup_fail", f"{now():%Y-%m-%d}")
        await bot.send_message(OWNER_ID, "⚠️ Kanal uchun yangi reja tuza olmadim. Ertaga qayta urinaman.")
        return
    if made:
        await bot.send_message(
            OWNER_ID, f"📅 Kanal uchun {len(made)} ta yangi post rejalashtirildi "
                      f"({min(made):%d.%m} – {max(made):%d.%m}). Ko'rish yoki bekor qilish: /navbat. "
                      "To'xtatish: /kanal_avto off")

last_topup = [0.0]


async def scheduler(bot):
    while True:
        try:
            due = await db.all("SELECT id FROM posts WHERE status='ok' AND publish_at <= $1",
                               f"{now():%Y-%m-%d %H:%M}")
            for r in due:
                await publish(bot, r["id"])
            if time.time() - last_topup[0] > 3600:
                last_topup[0] = time.time()
                await top_up(bot)
        except Exception:
            log.exception("Rejalashtiruvchi xatosi")
        await asyncio.sleep(30)


def build_dispatcher():
    dp = Dispatcher()
    dp.include_routers(router, owner, public)
    return dp


async def main():
    global db, ai
    logging.basicConfig(level=logging.INFO)
    token = os.environ["BOT_TOKEN"]
    if not OWNER_ID:
        raise SystemExit("OWNER_ID kiritilmagan")
    db, ai = DB(), AI()
    await db.open()
    bot, dp = Bot(token), build_dispatcher()
    updates = dp.resolve_used_update_types()
    base = os.getenv("WEBHOOK_URL") or os.getenv("RENDER_EXTERNAL_URL")  # Render o'zi beradi
    runner = None
    if base:
        from aiogram.webhook.aiohttp_server import SimpleRequestHandler
        secret = hashlib.sha256(token.encode()).hexdigest()
        app = web.Application()
        SimpleRequestHandler(dp, bot, secret_token=secret).register(app, path="/webhook")
        app.router.add_get("/", lambda r: web.Response(text="ok"))
        runner = web.AppRunner(app)
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", int(os.getenv("PORT", "10000"))).start()
        await bot.set_webhook(f"{base}/webhook", secret_token=secret, allowed_updates=updates)
    task = asyncio.create_task(scheduler(bot))
    try:
        if base:
            await asyncio.Event().wait()
        else:
            await bot.delete_webhook()
            await dp.start_polling(bot, allowed_updates=updates)
    finally:
        task.cancel()
        if runner:
            await runner.cleanup()
        await db.close()


if __name__ == "__main__":
    asyncio.run(main())
