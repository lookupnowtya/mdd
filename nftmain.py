import asyncio
import aiohttp
import ssl
import certifi
import logging
import re
from typing import Set, List, Tuple

from aiogram import Bot, Dispatcher
from aiogram.filters import Command
from aiogram.types import Message, InlineKeyboardButton, InlineKeyboardMarkup, CallbackQuery
from aiogram.enums import ParseMode

# ================= CONFIG =================

BOT_TOKEN = "8476801828:AAGzpzPkIY6dfMNGejtA8n6UNmdbBM94DD4"

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

ssl_context = ssl.create_default_context(cafile=certifi.where())

# ================= REGEX =================

TON_ADDR_RE = re.compile(r"(EQ|UQ)[A-Za-z0-9_-]{46,48}")
ANON_NUMBER_RE = re.compile(r"^\+?888(?:\d{5,15}|\d{1,4}(?:\s\d{1,4}){1,5})$")

def is_valid_ton_address(addr: str) -> bool:
    return bool(TON_ADDR_RE.fullmatch(addr))

def is_anon_number(text: str) -> bool:
    clean_text = text.replace(" ", "")
    return bool(ANON_NUMBER_RE.fullmatch(clean_text))

# ================= LANGUAGE STORAGE =================

user_language = {}  # user_id -> "en" / "ru"

def get_text(user_id: int, key: str) -> str:
    texts = {
        "choose_language": {"ru": "Язык / Language", "en": "Language / Язык"},
        "prompt_send": {"ru": "Отправь TON адрес / NFT username / анонимный номер +888",
                        "en": "Send TON address / NFT username / anonymous number +888"},
        "cancel": {"ru": "Отмена", "en": "Cancel"},
        "searching": {"ru": "🔍 Запрашиваю информацию...", "en": "🔍 Fetching information..."},
        "error_input": {"ru": "❌ Отправь TON адрес / NFT username / номер +888",
                        "en": "❌ Send TON address / NFT username / number +888"}
    }
    lang = user_language.get(user_id, "ru")
    return texts[key][lang]

# ================= RESOLVE USERNAME → WALLET =================

async def resolve_wallet_by_username(session: aiohttp.ClientSession, username: str) -> str | None:
    clean = username.lstrip("@").strip().lower()
    try:
        dns_url = f"https://tonapi.io/v2/dns/resolve?name={clean}.t.me"
        async with session.get(dns_url, timeout=10) as r:
            if r.status == 200:
                data = await r.json()
                resolved = data.get("resolved")
                if resolved and "address" in resolved:
                    return resolved["address"]
    except:
        pass
    try:
        frag_url = f"https://fragment.com/username/{clean}"
        async with session.get(frag_url, timeout=10) as r:
            if r.status != 200:
                return None
            html = await r.text()
            if "Not for sale" in html:
                return None
            match = TON_ADDR_RE.search(html)
            if match:
                return match.group(0)
    except:
        pass
    return None

# ================= RESOLVE ANON NUMBER → WALLET =================

async def resolve_wallet_by_anon_number(session: aiohttp.ClientSession, number: str) -> str | None:
    clean = number.replace(" ", "").lstrip("+").strip()
    try:
        frag_url = f"https://fragment.com/number/{clean}"
        async with session.get(frag_url, timeout=10) as r:
            if r.status != 200:
                return None
            html = await r.text()
            match = TON_ADDR_RE.search(html)
            if match:
                return match.group(0)
    except:
        pass
    return None

# ================= DOMAIN (.ton) =================

async def get_domain_data(session, wallet):
    try:
        url = f"https://tonapi.io/v2/accounts/{wallet}/dns/backresolve"
        async with session.get(url, timeout=10) as r:
            if r.status == 200:
                data = await r.json()
                dom = data.get("domain", {}).get("domain")
                if isinstance(dom, str) and dom.endswith(".ton"):
                    return dom
    except:
        pass
    try:
        url = f"https://tonapi.io/v2/accounts/{wallet}/nfts?limit=200"
        async with session.get(url, timeout=15) as r:
            if r.status == 200:
                data = await r.json()
                for nft in data.get("nft_items", []):
                    name = nft.get("metadata", {}).get("name")
                    if isinstance(name, str) and name.endswith(".ton"):
                        return name
    except:
        pass
    return "Не привязан"

# ================= TELEGRAM USERNAMES =================

async def get_telegram_usernames(session, wallet) -> Set[str]:
    usernames = set()
    try:
        url = f"https://tonapi.io/v2/accounts/{wallet}/nfts?limit=200"
        async with session.get(url, timeout=15) as r:
            if r.status != 200:
                return usernames
            data = await r.json()
            for nft in data.get("nft_items", []):
                cname = (nft.get("collection") or {}).get("name", "").lower()
                if "telegram" in cname and "username" in cname:
                    name = nft.get("metadata", {}).get("name")
                    if isinstance(name, str):
                        usernames.add(name.lstrip("@"))
    except:
        pass
    return usernames

# ================= NFT LIST =================

async def get_nft_items(session, wallet) -> List[str]:
    items = []
    try:
        url = f"https://tonapi.io/v2/accounts/{wallet}/nfts?limit=200"
        async with session.get(url, timeout=15) as r:
            if r.status != 200:
                return items
            data = await r.json()
            for nft in data.get("nft_items", []):
                cname = (nft.get("collection") or {}).get("name", "").lower()
                if "telegram" in cname and "username" in cname:
                    continue
                name = nft.get("metadata", {}).get("name")
                if isinstance(name, str):
                    items.append(name)
    except:
        pass
    return items

# ================= BALANCE =================

async def get_balance(session, wallet) -> Tuple[float, float]:
    try:
        async with session.get(f"https://tonapi.io/v2/accounts/{wallet}", timeout=10) as r:
            if r.status != 200:
                return 0.0, 0.0
            data = await r.json()
            ton = int(data.get("balance", 0)) / 1_000_000_000
        async with session.get(
            "https://tonapi.io/v2/rates?tokens=ton&currencies=usd", timeout=10
        ) as r:
            if r.status == 200:
                rate = await r.json()
                usd = ton * float(rate["rates"]["TON"]["prices"]["USD"])
                return ton, usd
        return ton, ton * 2.3
    except:
        return 0.0, 0.0

# ================= MAIN INFO =================

async def get_wallet_info(wallet: str) -> str:
    connector = aiohttp.TCPConnector(ssl=ssl_context)
    async with aiohttp.ClientSession(connector=connector) as session:
        domain, usernames, balance = await asyncio.gather(
            get_domain_data(session, wallet),
            get_telegram_usernames(session, wallet),
            get_balance(session, wallet),
        )
        nft_items = await get_nft_items(session, wallet)
        ton, usd = balance
        users_block = " ".join(f"@{u}" for u in sorted(usernames)) or "—"
        nft_block = " | ".join(nft_items) or "—"
        sep = "----------------------------"
        return (
            f"<b>Linked To:</b> {domain}\n"
            f"{sep}\n"
            f"<b>Wallet:</b> {wallet}\n"
            f"{sep}\n"
            f"<b>Balance:</b> {ton:.2f} TON ≈ {usd:.2f} USDT\n"
            f"{sep}\n"
            f"<b>Users({len(usernames)}):</b>\n{users_block}\n"
            f"{sep}\n"
            f"<b>NFTs({len(nft_items)}):</b> {nft_block}"
        )

# ================= BOT =================

@dp.message(Command("start"))
async def start(m: Message):
    user_id = m.from_user.id
    if user_id in user_language:
        # Пользователь уже выбрал язык → сразу сообщение
        await m.answer(get_text(user_id, "prompt_send"))
    else:
        # Новый пользователь → выбор языка
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [
                InlineKeyboardButton(text="English", callback_data="lang_en"),
                InlineKeyboardButton(text="Русский", callback_data="lang_ru")
            ]
        ])
        await m.answer(get_text(user_id, "choose_language"), reply_markup=keyboard)

@dp.callback_query(lambda c: c.data in ["lang_en", "lang_ru"])
async def language_select(c: CallbackQuery):
    user_id = c.from_user.id
    if c.data == "lang_en":
        user_language[user_id] = "en"
    else:
        user_language[user_id] = "ru"
    await c.message.edit_text(get_text(user_id, "prompt_send"))
    await c.answer()

@dp.message()
async def handle(m: Message):
    text = m.text.strip()
    user_id = m.from_user.id
    lang = user_language.get(user_id, "ru")
    connector = aiohttp.TCPConnector(ssl=ssl_context)
    async with aiohttp.ClientSession(connector=connector) as session:
        wallet = None
        if is_anon_number(text):
            wallet = await resolve_wallet_by_anon_number(session, text)
        if not wallet:
            wallet = await resolve_wallet_by_username(session, text)
        if not wallet and is_valid_ton_address(text):
            wallet = text
        if not wallet:
            return await m.answer(get_text(user_id, "error_input"))
        wait = await m.answer(get_text(user_id, "searching"))
        info = await get_wallet_info(wallet)
        await wait.delete()
        # Кнопка Cancel / Отмена
        cancel_kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=get_text(user_id, "cancel"), callback_data="cancel")]
        ])
        await m.answer(info, parse_mode=ParseMode.HTML, reply_markup=cancel_kb)

@dp.callback_query(lambda c: c.data == "cancel")
async def cancel_action(c: CallbackQuery):
    user_id = c.from_user.id
    # При Cancel возвращаем текст для ввода на выбранном языке
    await c.message.edit_text(get_text(user_id, "prompt_send"))
    await c.answer()

# ================= RUN =================

async def main():
    logger.info("BOT STARTED")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
