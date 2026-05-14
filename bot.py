#!/usr/bin/env python3
"""
Real Estate Telegram Bot for bestbroker.es
Enhanced version: interactive filters, pagination, improved search.
"""

import os
import re
import xml.etree.ElementTree as ET
from datetime import datetime
import requests
import logging

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# ─────────────────────────────────────────────
# CONFIGURATION
# ─────────────────────────────────────────────
BOT_TOKEN = os.environ.get("BOT_TOKEN", "8612516842:AAEpydIzZvOT10WqlGfyrtmmOnoWt-vIqHg")
XML_FEED_URL = os.environ.get("XML_FEED_URL", "https://feed.inmoweb.es/?key=8C78BCD86E3FCAAA41316AD710150608461748B9")
AGENT_CHAT_ID = os.environ.get("AGENT_CHAT_ID", "1740983757")
AGENT_PHONE = os.environ.get("AGENT_PHONE", "+34 XXX XXX XXX")
AGENT_WHATSAPP = os.environ.get("AGENT_WHATSAPP", "https://wa.me/34XXXXXXXXX")

PAGE_SIZE = 5  # Properties per page
CACHE_TTL_SECONDS = 3600 * 8  # 8 hours

try:
    from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto
    from telegram.ext import (
        Application, CommandHandler, MessageHandler,
        CallbackQueryHandler, filters, ContextTypes
    )
except ImportError:
    import subprocess
    subprocess.run(["pip", "install", "python-telegram-bot", "--break-system-packages", "-q"])
    from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto
    from telegram.ext import (
        Application, CommandHandler, MessageHandler,
        CallbackQueryHandler, filters, ContextTypes
    )


# ─────────────────────────────────────────────
# XML PARSER
# ─────────────────────────────────────────────

def load_properties_from_xml(xml_url: str = None, xml_text: str = None) -> list[dict]:
    try:
        if xml_url and xml_url != "YOUR_INMOWEB_XML_URL_HERE":
            response = requests.get(xml_url, timeout=30)
            root = ET.fromstring(response.content)
        elif xml_text:
            root = ET.fromstring(xml_text)
        else:
            return []
    except Exception as e:
        logger.error(f"Failed to load XML: {e}")
        return []

    properties = []
    for prop in root.findall('propiedad'):
        try:
            def get(tag, attr=None):
                el = prop.find(tag)
                if el is None:
                    return ""
                if attr:
                    return el.get(attr, "")
                return (el.text or "").strip()

            def get_caracteristica(cid):
                for c in prop.findall('caracteristicas/caracteristica'):
                    if c.get('id') == cid:
                        return (c.text or "").strip()
                return ""

            images = []
            for img in prop.findall('imagenes/imagen'):
                url = img.get('url', '')
                if url:
                    images.append(url)

            desc_el = prop.find("descripciones/descripcion[@idioma='es']/descripcion")
            description = (desc_el.text or "").strip() if desc_el is not None else ""
            description = description.replace("[IW]", "").strip()

            title_el = prop.find("descripciones/descripcion[@idioma='es']/titulo")
            title = (title_el.text or "").strip() if title_el is not None else ""

            link_el = prop.find("enlaces/enlace[@idioma='es']")
            link = (link_el.text or "").strip() if link_el is not None else ""
            link_ru_el = prop.find("enlaces/enlace[@idioma='ru']")
            link_ru = (link_ru_el.text or "").strip() if link_ru_el is not None else ""

            op_id = prop.find('operacion')
            operation = "Alquiler" if (op_id is not None and op_id.get('id', '1') == "2") else "Venta"

            familia_el = prop.find('familia')
            familia = (familia_el.text or "Piso").strip() if familia_el is not None else "Piso"

            p = {
                'id': prop.get('id', ''),
                'ref': get('referencia'),
                'title': title,
                'description': description,
                'operation': operation,
                'type': familia,
                'province': get('localizacion/provincia'),
                'city': get('localizacion/poblacion'),
                'cp': get('localizacion/cp'),
                'area': get('superficies/construida'),
                'bedrooms': get('dormitorios'),
                'bathrooms': get('banos'),
                'price': get('precio'),
                'currency': prop.find('precio').get('divisa', 'EUR') if prop.find('precio') is not None else 'EUR',
                'ac': get_caracteristica('aa'),
                'elevator': get_caracteristica('ascensor'),
                'furnished': get_caracteristica('amueblado'),
                'pool': get_caracteristica('piscina'),
                'garage': get_caracteristica('garaje'),
                'terrace': get_caracteristica('terraza'),
                'images': images,
                'link': link,
                'link_ru': link_ru,
                'date_added': get('fecha_alta'),
            }
            properties.append(p)
        except Exception as e:
            logger.error(f"Error parsing property: {e}")
            continue

    logger.info(f"Loaded {len(properties)} properties")
    return properties


# ─────────────────────────────────────────────
# CACHE
# ─────────────────────────────────────────────

_properties_cache: list[dict] = []
_cache_loaded_at: datetime | None = None


async def get_properties(context: ContextTypes.DEFAULT_TYPE = None) -> list[dict]:
    global _properties_cache, _cache_loaded_at
    if not _properties_cache or (
        _cache_loaded_at and (datetime.now() - _cache_loaded_at).seconds > CACHE_TTL_SECONDS
    ):
        _properties_cache = load_properties_from_xml(xml_url=XML_FEED_URL)
        _cache_loaded_at = datetime.now()
        logger.info(f"Cache refreshed: {len(_properties_cache)} properties")
    return _properties_cache


# ─────────────────────────────────────────────
# FORMATTERS
# ─────────────────────────────────────────────

def format_price(price: str, currency: str, operation: str) -> str:
    try:
        p = int(float(price))
        formatted = f"{p:,}".replace(',', '.')
        suffix = "/мес" if operation == "Alquiler" else ""
        return f"{formatted} {currency}{suffix}"
    except:
        return price or "—"


def format_property_card(p: dict, index: int = None, total: int = None) -> str:
    op_emoji = "🔑" if p['operation'] == "Alquiler" else "🏠"
    op_label = "Аренда" if p['operation'] == "Alquiler" else "Продажа"
    price_str = format_price(p['price'], p['currency'], p['operation'])

    lines = []

    if index is not None and total is not None:
        lines.append(f"📋 *{index} из {total}*")

    lines.append(f"{op_emoji} *{p['type']}* · {op_label}")

    if p['title']:
        lines.append(f"📌 {p['title']}")

    lines.append(f"")
    lines.append(f"💶 *{price_str}*")

    location = ", ".join(filter(None, [p['city'], p['province']]))
    if location:
        lines.append(f"📍 {location}")

    details = []
    if p['bedrooms']:
        details.append(f"🛏 {p['bedrooms']} комн.")
    if p['bathrooms']:
        details.append(f"🚿 {p['bathrooms']} санузл.")
    if p['area']:
        details.append(f"📐 {p['area']} м²")
    if details:
        lines.append("  ".join(details))

    features = []
    if p['ac'] == '1':       features.append("❄️ Кондиц.")
    if p['elevator'] == '1': features.append("🛗 Лифт")
    if p['pool'] == '1':     features.append("🏊 Бассейн")
    if p['garage'] == '1':   features.append("🚗 Гараж")
    if p['terrace'] == '1':  features.append("🌿 Терраса")
    if p['furnished'] == '1':features.append("🪑 Мебель")
    if features:
        lines.append("  ".join(features))

    if p['description']:
        short = p['description'][:280]
        if len(p['description']) > 280:
            short += "…"
        lines.append(f"\n_{short}_")

    if p['ref']:
        lines.append(f"\n`Ref: {p['ref']}`")

    return "\n".join(lines)


def build_property_keyboard(p: dict, index: int, total: int) -> InlineKeyboardMarkup:
    """Keyboard for a single property card with navigation."""
    buttons = []

    # Navigation row
    nav = []
    if index > 1:
        nav.append(InlineKeyboardButton("◀️ Назад", callback_data=f"page_{index - 2}"))
    nav.append(InlineKeyboardButton(f"{index}/{total}", callback_data="noop"))
    if index < total:
        nav.append(InlineKeyboardButton("Вперёд ▶️", callback_data=f"page_{index}"))
    if nav:
        buttons.append(nav)

    # Links row
    links = []
    if p.get('link'):
        links.append(InlineKeyboardButton("🌐 На сайте (ES)", url=p['link']))
    if p.get('link_ru') and p['link_ru'] != p.get('link'):
        links.append(InlineKeyboardButton("🌐 На сайте (RU)", url=p['link_ru']))
    if links:
        buttons.append(links)

    # Contact row
    buttons.append([
        InlineKeyboardButton("📞 Узнать подробнее", callback_data=f"contact_{p['id']}"),
    ])
    buttons.append([
        InlineKeyboardButton("🔎 Новый поиск", callback_data="new_search"),
        InlineKeyboardButton("🏠 В меню", callback_data="main_menu"),
    ])

    return InlineKeyboardMarkup(buttons)


def build_main_menu_keyboard() -> InlineKeyboardMarkup:
    """Main menu with big clear buttons."""
    buttons = [
        [
            InlineKeyboardButton("🏠 Купить", callback_data="op_Venta"),
            InlineKeyboardButton("🔑 Аренда", callback_data="op_Alquiler"),
        ],
        [
            InlineKeyboardButton("🔍 Поиск по фильтрам", callback_data="filter_menu"),
        ],
        [
            InlineKeyboardButton("📋 Все объекты", callback_data="op_all"),
        ],
        [
            InlineKeyboardButton("📞 Связаться с агентом", callback_data="contact_agent"),
        ],
    ]
    return InlineKeyboardMarkup(buttons)


def build_filter_menu_keyboard(current_filters: dict, props: list[dict]) -> InlineKeyboardMarkup:
    """Interactive filter builder keyboard."""
    buttons = []

    # ── Section: Operation ──────────────────────
    op = current_filters.get('operation', None)
    op_venta = "✅ Купить" if op == 'Venta' else "🏠 Купить"
    op_alq   = "✅ Аренда" if op == 'Alquiler' else "🔑 Аренда"
    buttons.append([
        InlineKeyboardButton(op_venta, callback_data="f_op_Venta"),
        InlineKeyboardButton(op_alq,   callback_data="f_op_Alquiler"),
    ])

    # ── Section: Property types ─────────────────
    # Short display names to avoid truncation
    TYPE_SHORT = {
        "Casa / Chalet":  "🏡 Chalet",
        "Casa adosada":   "🏘 Adosada",
        "Parcela":        "🌳 Parcela",
        "Piso":           "🏢 Piso",
        "Apartamento":    "🏠 Apto",
        "Villa":          "🏖 Villa",
        "Local":          "🏪 Local",
        "Oficina":        "🖥 Oficina",
        "Terreno":        "🌿 Terreno",
    }
    all_types = sorted(set(p['type'] for p in props if p['type']))
    selected_types = current_filters.get('types', [])
    type_btns = []
    for t in all_types:
        label = TYPE_SHORT.get(t, t[:10])
        mark = "✅ " if t in selected_types else ""
        type_btns.append(InlineKeyboardButton(f"{mark}{label}", callback_data=f"f_type_{t}"))
    # 2 per row
    for i in range(0, len(type_btns), 2):
        buttons.append(type_btns[i:i+2])

    # ── Section: Cities ─────────────────────────
    all_cities = sorted(set(p['city'] for p in props if p['city']))
    selected_city = current_filters.get('city', None)
    city_btns = []
    for city in all_cities:
        mark = "✅ " if city == selected_city else ""
        # Truncate city name to 10 chars to prevent overflow
        short = city if len(city) <= 10 else city[:9] + "."
        city_btns.append(InlineKeyboardButton(f"{mark}{short}", callback_data=f"f_city_{city}"))
    # 3 per row
    for i in range(0, len(city_btns), 3):
        buttons.append(city_btns[i:i+3])

    # ── Section: Price ──────────────────────────
    price_max = current_filters.get('price_max', None)
    price_options = [
        ("150k€", 150000),
        ("250k€", 250000),
        ("500k€", 500000),
        ("любая",  None),
    ]
    price_row = []
    for label, val in price_options:
        active = (price_max == val) or (val is None and price_max is None)
        mark = "✅ " if active else "до "
        if val is None:
            btn_label = ("✅ любая" if active else "любая")
        else:
            btn_label = f"{'✅' if active else '≤'} {label}"
        price_row.append(InlineKeyboardButton(btn_label, callback_data=f"f_price_{val}"))
    buttons.append(price_row[:2])
    buttons.append(price_row[2:])

    # ── Section: Bedrooms ───────────────────────
    beds = current_filters.get('bedrooms', None)
    bed_row = []
    for n in [1, 2, 3, 4]:
        active = beds == n
        label = f"✅{n}🛏" if active else f"{n}🛏"
        bed_row.append(InlineKeyboardButton(label, callback_data=f"f_beds_{n}"))
    bed_row.append(InlineKeyboardButton("✅ любые" if beds is None else "любые", callback_data="f_beds_0"))
    buttons.append(bed_row)

    # ── Section: Features ───────────────────────
    feats = current_filters.get('features', [])
    feat_options = [
        ("🏊 Бассейн", "pool"),
        ("🚗 Гараж",   "garage"),
        ("🌿 Терраса", "terrace"),
        ("❄️ Кондиц.", "ac"),
    ]
    feat_row = []
    for label, key in feat_options:
        mark = "✅ " if key in feats else ""
        feat_row.append(InlineKeyboardButton(f"{mark}{label}", callback_data=f"f_feat_{key}"))
    buttons.append(feat_row[:2])
    buttons.append(feat_row[2:])

    # ── Actions ─────────────────────────────────
    buttons.append([
        InlineKeyboardButton("✅ Найти", callback_data="f_apply"),
        InlineKeyboardButton("🗑 Сброс", callback_data="f_reset"),
    ])
    buttons.append([
        InlineKeyboardButton("🏠 В меню", callback_data="main_menu"),
    ])

    return InlineKeyboardMarkup(buttons)


# ─────────────────────────────────────────────
# SEARCH
# ─────────────────────────────────────────────

def parse_user_query(text: str) -> dict:
    text_lower = text.lower()
    f = {}

    if any(w in text_lower for w in ['alquiler', 'alquilar', 'rent', 'аренд', 'снять', 'сниму']):
        f['operation'] = 'Alquiler'
    elif any(w in text_lower for w in ['venta', 'comprar', 'купить', 'продаж', 'buy', 'sale', 'покупк']):
        f['operation'] = 'Venta'

    bedroom_match = re.search(r'(\d+)\s*(hab|dormitor|room|комнат|спальн|bedroom|комн)', text_lower)
    if bedroom_match:
        f['bedrooms'] = int(bedroom_match.group(1))

    price_match = re.search(r'(?:hasta|max|до|under|menos de|не дороже|не более)\s*(\d+[\.,]?\d*)\s*[k€]?', text_lower)
    if price_match:
        price_str = price_match.group(1).replace('.', '').replace(',', '')
        price_val = int(price_str)
        if price_val < 10000:
            price_val *= 1000
        f['price_max'] = price_val

    # Detect numbers that look like prices (e.g. "200000", "250k")
    if 'price_max' not in f:
        k_match = re.search(r'(\d+)k', text_lower)
        if k_match:
            f['price_max'] = int(k_match.group(1)) * 1000

    cities_map = {
        'valencia': 'Valencia', 'valenci': 'Valencia',
        'alicante': 'Alicante', 'аликанте': 'Alicante',
        'benidorm': 'Benidorm', 'торревьеха': 'Torrevieja',
        'torrevieja': 'Torrevieja', 'elche': 'Elche',
        'puzol': 'Puzol', 'пузоль': 'Puzol',
        'sagunto': 'Sagunto', 'сагунто': 'Sagunto',
        'gandia': 'Gandia', 'гандия': 'Gandia',
        'cullera': 'Cullera', 'альфафар': 'Alfafar',
        'alfafar': 'Alfafar', 'paterna': 'Paterna',
    }
    for key, val in cities_map.items():
        if key in text_lower:
            f['city'] = val
            break

    type_map = {
        'villa': 'Villa', 'chalet': 'Chalet', 'шале': 'Chalet', 'вилла': 'Villa',
        'apartamento': 'Apartamento', 'апарт': 'Apartamento',
        'piso': 'Piso', 'квартир': 'Piso', 'flat': 'Piso',
        'adosado': 'Adosado', 'таунхаус': 'Adosado',
        'local': 'Local', 'офис': 'Oficina', 'oficina': 'Oficina',
        'terreno': 'Terreno', 'участ': 'Terreno', 'земл': 'Terreno',
    }
    for key, val in type_map.items():
        if key in text_lower:
            f['types'] = [val]
            break

    return f


def apply_filters(properties: list[dict], f: dict) -> list[dict]:
    results = properties.copy()

    if 'operation' in f:
        results = [p for p in results if p['operation'] == f['operation']]

    if 'types' in f and f['types']:
        results = [p for p in results if p['type'] in f['types']]

    if 'bedrooms' in f and f['bedrooms']:
        results = [p for p in results if p['bedrooms'] and int(p['bedrooms']) >= f['bedrooms']]

    if 'price_max' in f and f['price_max']:
        results = [p for p in results if p['price'] and float(p['price']) <= f['price_max']]

    if 'city' in f and f['city']:
        results = [p for p in results if f['city'].lower() in p['city'].lower()]

    if 'features' in f:
        feat_map = {'pool': 'pool', 'garage': 'garage', 'terrace': 'terrace', 'ac': 'ac'}
        for feat in f['features']:
            results = [p for p in results if p.get(feat) == '1']

    return results


# ─────────────────────────────────────────────
# DISPLAY HELPERS
# ─────────────────────────────────────────────

async def send_property_page(message_or_query, context, results: list[dict], page_index: int, edit: bool = False):
    """Send or edit a single property card at given index."""
    total = len(results)
    if not results or page_index >= total:
        return

    p = results[page_index]
    card_text = format_property_card(p, page_index + 1, total)
    keyboard = build_property_keyboard(p, page_index + 1, total)

    # Save current results & page in user_data
    context.user_data['results'] = results
    context.user_data['page'] = page_index

    if edit:
        # Edit existing message
        try:
            if p['images']:
                await message_or_query.edit_message_media(
                    media=InputMediaPhoto(media=p['images'][0], caption=card_text, parse_mode='Markdown'),
                    reply_markup=keyboard
                )
                return
            else:
                await message_or_query.edit_message_text(
                    text=card_text,
                    parse_mode='Markdown',
                    reply_markup=keyboard
                )
                return
        except Exception as e:
            logger.warning(f"Edit failed: {e}")
            # Fall through to send new
            pass

    # Send new message
    if p['images']:
        try:
            await message_or_query.reply_photo(
                photo=p['images'][0],
                caption=card_text,
                parse_mode='Markdown',
                reply_markup=keyboard
            )
            return
        except Exception:
            pass

    await message_or_query.reply_text(
        card_text,
        parse_mode='Markdown',
        reply_markup=keyboard,
        disable_web_page_preview=True
    )


async def show_results(update: Update, context: ContextTypes.DEFAULT_TYPE, results: list[dict], label: str = ""):
    """Show first property of results with pagination."""
    total = len(results)

    if total == 0:
        text = "😔 *Ничего не найдено* по вашему запросу.\n\nПопробуйте изменить фильтры или используйте /all"
        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("🔎 Изменить фильтры", callback_data="filter_menu")],
            [InlineKeyboardButton("📋 Все объекты", callback_data="op_all")],
            [InlineKeyboardButton("🏠 В меню", callback_data="main_menu")],
        ])
        if update.callback_query:
            await update.callback_query.message.reply_text(text, parse_mode='Markdown', reply_markup=keyboard)
        else:
            await update.message.reply_text(text, parse_mode='Markdown', reply_markup=keyboard)
        return

    header = f"✅ *Найдено: {total} объект(ов)*"
    if label:
        header += f"\n_{label}_"
    if total > PAGE_SIZE:
        header += f"\n\nПоказываю по одному — листайте кнопками ▶️"

    if update.callback_query:
        await update.callback_query.message.reply_text(header, parse_mode='Markdown')
        await send_property_page(update.callback_query.message, context, results, 0)
    else:
        await update.message.reply_text(header, parse_mode='Markdown')
        await send_property_page(update.message, context, results, 0)


# ─────────────────────────────────────────────
# HANDLERS
# ─────────────────────────────────────────────

async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    name = user.first_name or "друг"
    props = await get_properties(context)
    count = len(props)

    text = (
        f"👋 Привет, *{name}*!\n\n"
        f"Я бот агентства *Best Broker Valencia* 🏠\n"
        f"В базе сейчас *{count} объектов* в Испании.\n\n"
        f"Выберите действие ниже 👇"
    )
    await update.message.reply_text(text, parse_mode='Markdown', reply_markup=build_main_menu_keyboard())


async def cmd_filter(update: Update, context: ContextTypes.DEFAULT_TYPE):
    props = await get_properties(context)
    current = context.user_data.get('filters', {})
    await update.message.reply_text(
        "🔎 *Подбор недвижимости*\nВыберите параметры:",
        parse_mode='Markdown',
        reply_markup=build_filter_menu_keyboard(current, props)
    )


async def cmd_venta(update: Update, context: ContextTypes.DEFAULT_TYPE):
    props = await get_properties(context)
    results = [p for p in props if p['operation'] == 'Venta']
    await show_results(update, context, results, "Продажа")


async def cmd_alquiler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    props = await get_properties(context)
    results = [p for p in props if p['operation'] == 'Alquiler']
    await show_results(update, context, results, "Аренда")


async def cmd_all(update: Update, context: ContextTypes.DEFAULT_TYPE):
    props = await get_properties(context)
    await show_results(update, context, props, "Все объекты")


async def cmd_contact(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (
        f"📞 *Best Broker Valencia*\n\n"
        f"📱 Телефон: `{AGENT_PHONE}`\n"
        f"💬 WhatsApp: {AGENT_WHATSAPP}\n\n"
        f"Работаем по всей Валенсии и области.\n"
        f"Бесплатная консультация!"
    )
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("💬 WhatsApp", url=AGENT_WHATSAPP)],
        [InlineKeyboardButton("🏠 В меню", callback_data="main_menu")],
    ])
    await update.message.reply_text(text, parse_mode='Markdown', reply_markup=keyboard)


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    props = await get_properties(context)

    if not props:
        await update.message.reply_text(
            "⚠️ База объектов временно недоступна. Попробуйте позже: /contact"
        )
        return

    await update.message.reply_text("🔍 Ищу подходящие объекты…")

    f = parse_user_query(text)
    results = apply_filters(props, f)

    await show_results(update, context, results, f"запрос: «{text}»")
    await notify_agent(context, update.effective_user, text, len(results))


async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data

    # ── Navigation: page_N ──
    if data.startswith("page_"):
        page = int(data.split("_")[1])
        results = context.user_data.get('results', [])
        if results:
            await send_property_page(query, context, results, page, edit=True)
        return

    # ── No-op (counter button) ──
    if data == "noop":
        return

    # ── Main menu ──
    if data == "main_menu":
        props = await get_properties(context)
        count = len(props)
        text = f"🏠 *Best Broker Valencia*\nВ базе: *{count} объектов*\n\nВыберите действие:"
        await query.message.reply_text(text, parse_mode='Markdown', reply_markup=build_main_menu_keyboard())
        return

    # ── New search ──
    if data == "new_search":
        await query.message.reply_text(
            "✏️ Напишите что ищете, например:\n\n"
            "_«аренда 3 комнаты Valencia»_\n"
            "_«купить виллу с бассейном до 500k»_\n"
            "_«alquiler piso Puzol»_\n\n"
            "Или используйте фильтры:",
            parse_mode='Markdown',
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🔎 Фильтры", callback_data="filter_menu")],
                [InlineKeyboardButton("🏠 В меню", callback_data="main_menu")],
            ])
        )
        return

    # ── Quick operation ──
    if data in ("op_Venta", "op_Alquiler", "op_all"):
        props = await get_properties(context)
        if data == "op_Venta":
            results = [p for p in props if p['operation'] == 'Venta']
            label = "Продажа"
        elif data == "op_Alquiler":
            results = [p for p in props if p['operation'] == 'Alquiler']
            label = "Аренда"
        else:
            results = props
            label = "Все объекты"
        await show_results(update, context, results, label)
        return

    # ── Filter menu ──
    if data == "filter_menu":
        props = await get_properties(context)
        current = context.user_data.get('filters', {})
        await query.message.reply_text(
            "🔎 *Подбор недвижимости*\n\nВыберите параметры поиска:",
            parse_mode='Markdown',
            reply_markup=build_filter_menu_keyboard(current, props)
        )
        return

    # ── Filter: operation ──
    if data.startswith("f_op_"):
        op = data.replace("f_op_", "")
        f = context.user_data.setdefault('filters', {})
        if f.get('operation') == op:
            f.pop('operation', None)  # toggle off
        else:
            f['operation'] = op
        props = await get_properties(context)
        try:
            await query.edit_message_reply_markup(reply_markup=build_filter_menu_keyboard(f, props))
        except Exception:
            pass
        return

    # ── Filter: property type ──
    if data.startswith("f_type_"):
        t = data.replace("f_type_", "")
        f = context.user_data.setdefault('filters', {})
        types = f.get('types', [])
        if t in types:
            types.remove(t)
        else:
            types.append(t)
        f['types'] = types
        props = await get_properties(context)
        try:
            await query.edit_message_reply_markup(reply_markup=build_filter_menu_keyboard(f, props))
        except Exception:
            pass
        return

    # ── Filter: city ──
    if data.startswith("f_city_"):
        city = data.replace("f_city_", "")
        f = context.user_data.setdefault('filters', {})
        if f.get('city') == city:
            f.pop('city', None)
        else:
            f['city'] = city
        props = await get_properties(context)
        try:
            await query.edit_message_reply_markup(reply_markup=build_filter_menu_keyboard(f, props))
        except Exception:
            pass
        return

    # ── Filter: price ──
    if data.startswith("f_price_"):
        val_str = data.replace("f_price_", "")
        f = context.user_data.setdefault('filters', {})
        if val_str == "None":
            f.pop('price_max', None)
        else:
            f['price_max'] = int(val_str)
        props = await get_properties(context)
        try:
            await query.edit_message_reply_markup(reply_markup=build_filter_menu_keyboard(f, props))
        except Exception:
            pass
        return

    # ── Filter: bedrooms ──
    if data.startswith("f_beds_"):
        n = int(data.replace("f_beds_", ""))
        f = context.user_data.setdefault('filters', {})
        if n == 0:
            f.pop('bedrooms', None)
        else:
            f['bedrooms'] = n
        props = await get_properties(context)
        try:
            await query.edit_message_reply_markup(reply_markup=build_filter_menu_keyboard(f, props))
        except Exception:
            pass
        return

    # ── Filter: features ──
    if data.startswith("f_feat_"):
        feat = data.replace("f_feat_", "")
        f = context.user_data.setdefault('filters', {})
        feats = f.get('features', [])
        if feat in feats:
            feats.remove(feat)
        else:
            feats.append(feat)
        f['features'] = feats
        props = await get_properties(context)
        try:
            await query.edit_message_reply_markup(reply_markup=build_filter_menu_keyboard(f, props))
        except Exception:
            pass
        return

    # ── Filter: apply ──
    if data == "f_apply":
        f = context.user_data.get('filters', {})
        props = await get_properties(context)
        results = apply_filters(props, f)
        parts = []
        if 'operation' in f:
            parts.append("Аренда" if f['operation'] == 'Alquiler' else "Продажа")
        if 'types' in f and f['types']:
            parts.append(", ".join(f['types']))
        if 'city' in f:
            parts.append(f['city'])
        if 'bedrooms' in f:
            parts.append(f"от {f['bedrooms']} комн.")
        if 'price_max' in f:
            parts.append(f"до {f['price_max']:,}€".replace(',', '.'))
        label = " · ".join(parts) if parts else "все"
        await show_results(update, context, results, label)
        return

    # ── Filter: reset ──
    if data == "f_reset":
        context.user_data['filters'] = {}
        props = await get_properties(context)
        try:
            await query.edit_message_reply_markup(reply_markup=build_filter_menu_keyboard({}, props))
        except Exception:
            pass
        await query.answer("Фильтры сброшены ✓", show_alert=False)
        return

    # ── Contact agent (about specific property) ──
    if data.startswith("contact_"):
        prop_id = data.replace("contact_", "")
        props = await get_properties(context)
        prop = next((p for p in props if p['id'] == prop_id), None)

        if prop:
            prop_info = f"{prop['type']} {prop['operation']} — {format_price(prop['price'], prop['currency'], prop['operation'])}, {prop['city']}"
        else:
            prop_info = f"Объект ID: {prop_id}"

        text = (
            f"📞 *Связаться с агентом*\n\n"
            f"Объект: _{prop_info}_\n\n"
            f"📱 {AGENT_PHONE}\n"
            f"💬 WhatsApp: {AGENT_WHATSAPP}"
        )
        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("💬 Написать в WhatsApp", url=AGENT_WHATSAPP)],
            [InlineKeyboardButton("🏠 В меню", callback_data="main_menu")],
        ])
        await query.message.reply_text(text, parse_mode='Markdown', reply_markup=keyboard)
        await notify_agent(context, update.effective_user, f"Интерес к объекту: {prop_info}", 1)
        return

    # ── Contact agent (general) ──
    if data == "contact_agent":
        text = (
            f"📞 *Best Broker Valencia*\n\n"
            f"📱 {AGENT_PHONE}\n"
            f"💬 WhatsApp: {AGENT_WHATSAPP}\n\n"
            f"Бесплатная консультация!"
        )
        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("💬 WhatsApp", url=AGENT_WHATSAPP)],
            [InlineKeyboardButton("🏠 В меню", callback_data="main_menu")],
        ])
        await query.message.reply_text(text, parse_mode='Markdown', reply_markup=keyboard)
        return


async def notify_agent(context: ContextTypes.DEFAULT_TYPE, user, query: str, results_count: int):
    if not AGENT_CHAT_ID or AGENT_CHAT_ID == "YOUR_TELEGRAM_USER_ID":
        return
    try:
        name = f"{user.first_name or ''} {user.last_name or ''}".strip() or "Неизвестный"
        username = f"@{user.username}" if user.username else "нет username"
        text = (
            f"🔔 *Новый лид!*\n\n"
            f"👤 {name} ({username})\n"
            f"🆔 ID: `{user.id}`\n"
            f"❓ Запрос: _{query}_\n"
            f"📊 Объектов показано: {results_count}\n"
            f"⏰ {datetime.now().strftime('%d.%m.%Y %H:%M')}"
        )
        await context.bot.send_message(chat_id=AGENT_CHAT_ID, text=text, parse_mode='Markdown')
    except Exception as e:
        logger.error(f"Failed to notify agent: {e}")


# ─────────────────────────────────────────────
# MAIN
# ─────────────────────────────────────────────

def main():
    logger.info("Starting Best Broker Telegram Bot (Enhanced)...")

    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("menu", cmd_start))
    app.add_handler(CommandHandler("filter", cmd_filter))
    app.add_handler(CommandHandler("venta", cmd_venta))
    app.add_handler(CommandHandler("alquiler", cmd_alquiler))
    app.add_handler(CommandHandler("all", cmd_all))
    app.add_handler(CommandHandler("contact", cmd_contact))
    app.add_handler(CallbackQueryHandler(handle_callback))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))

    logger.info("Bot is running. Press Ctrl+C to stop.")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
