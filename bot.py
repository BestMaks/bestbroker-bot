#!/usr/bin/env python3
"""
Real Estate Telegram Bot for bestbroker.es
Reads properties from Inmoweb XML feed and helps clients find properties.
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
# CONFIGURATION — edit these values
# ─────────────────────────────────────────────
BOT_TOKEN = "8612516842:AAEpydIzZvOT10WqlGfyrtmmOnoWt-vIqHg"

# Your Inmoweb XML feed URL (replace with your real URL)
# Example: https://www.bestbroker.es/xml/feed/?key=YOUR_API_KEY
XML_FEED_URL = "https://feed.inmoweb.es/?key=8C78BCD86E3FCAAA41316AD710150608461748B9"

# Your Telegram user ID — you'll receive lead notifications here
# Find your ID by messaging @userinfobot in Telegram
AGENT_CHAT_ID = "1740983757"

# Agency contact
AGENT_PHONE = "+34 XXX XXX XXX"
AGENT_WHATSAPP = "https://wa.me/34XXXXXXXXX"
# ─────────────────────────────────────────────

try:
    from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
    from telegram.ext import Application, CommandHandler, MessageHandler, CallbackQueryHandler, filters, ContextTypes
except ImportError:
    print("Installing python-telegram-bot...")
    import subprocess
    subprocess.run(["pip", "install", "python-telegram-bot", "--break-system-packages", "-q"])
    from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
    from telegram.ext import Application, CommandHandler, MessageHandler, CallbackQueryHandler, filters, ContextTypes


# ─────────────────────────────────────────────
# XML PARSER
# ─────────────────────────────────────────────

def load_properties_from_xml(xml_url: str = None, xml_text: str = None) -> list[dict]:
    """Parse Inmoweb XML feed and return list of property dicts."""
    try:
        if xml_url and xml_url != "YOUR_INMOWEB_XML_URL_HERE":
            response = requests.get(xml_url, timeout=30)
            root = ET.fromstring(response.content)
        elif xml_text:
            root = ET.fromstring(xml_text)
        else:
            logger.warning("No XML source configured, using empty list")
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

            # Images
            images = []
            for img in prop.findall('imagenes/imagen'):
                url = img.get('url', '')
                if url:
                    images.append(url)

            # Description
            desc_el = prop.find("descripciones/descripcion[@idioma='es']/descripcion")
            description = (desc_el.text or "").strip() if desc_el is not None else ""
            # Remove [IW] tag
            description = description.replace("[IW]", "").strip()

            title_el = prop.find("descripciones/descripcion[@idioma='es']/titulo")
            title = (title_el.text or "").strip() if title_el is not None else ""

            # Link
            link_el = prop.find("enlaces/enlace[@idioma='es']")
            link = (link_el.text or "").strip() if link_el is not None else ""
            link_ru = ""
            link_ru_el = prop.find("enlaces/enlace[@idioma='ru']")
            if link_ru_el is not None:
                link_ru = (link_ru_el.text or "").strip()

            # Operation type
            op_id = prop.find('operacion')
            operation = "Venta"
            if op_id is not None:
                op_id_val = op_id.get('id', '1')
                operation = "Alquiler" if op_id_val == "2" else "Venta"

            # Property type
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


def format_price(price: str, currency: str, operation: str) -> str:
    try:
        p = int(float(price))
        formatted = f"{p:,}".replace(',', '.')
        suffix = "/mes" if operation == "Alquiler" else ""
        return f"{formatted} {currency}{suffix}"
    except:
        return price


def format_property_card(p: dict, index: int = None, total: int = None) -> str:
    """Format a property as a Telegram message."""
    op_emoji = "🔑" if p['operation'] == "Alquiler" else "🏠"
    price_str = format_price(p['price'], p['currency'], p['operation'])

    lines = []
    if index and total:
        lines.append(f"📋 *Объект {index} из {total}*\n")

    lines.append(f"{op_emoji} *{p['type']} — {p['operation']}*")
    if p['title']:
        lines.append(f"_{p['title']}_")
    lines.append("")
    lines.append(f"💶 *{price_str}*")
    lines.append(f"📍 {p['city']}, {p['province']}")

    details = []
    if p['bedrooms']:
        details.append(f"🛏 {p['bedrooms']} комн.")
    if p['bathrooms']:
        details.append(f"🚿 {p['bathrooms']} ванн.")
    if p['area']:
        details.append(f"📐 {p['area']} м²")
    if details:
        lines.append(" · ".join(details))

    features = []
    if p['ac'] == '1':
        features.append("❄️ Кондиционер")
    if p['elevator'] == '1':
        features.append("🛗 Лифт")
    if p['furnished']:
        features.append("🪑 Меблирована")
    if p['pool']:
        features.append("🏊 Бассейн")
    if p['garage']:
        features.append("🚗 Гараж")
    if p['terrace']:
        features.append("🌿 Терраса")
    if features:
        lines.append(" · ".join(features))

    if p['description']:
        short_desc = p['description'][:300]
        if len(p['description']) > 300:
            short_desc += "..."
        lines.append(f"\n_{short_desc}_")

    return "\n".join(lines)


def build_property_keyboard(p: dict, show_contact: bool = True) -> InlineKeyboardMarkup:
    """Build inline keyboard for a property."""
    buttons = []
    if p.get('link'):
        buttons.append([InlineKeyboardButton("🌐 Подробнее на сайте", url=p['link'])])
    if p.get('link_ru') and p['link_ru'] != p.get('link'):
        buttons.append([InlineKeyboardButton("🌐 Подробнее (RU)", url=p['link_ru'])])
    if show_contact:
        buttons.append([
            InlineKeyboardButton("📞 Связаться с агентом", callback_data=f"contact_{p['id']}"),
        ])
    return InlineKeyboardMarkup(buttons)


# ─────────────────────────────────────────────
# SEARCH ENGINE
# ─────────────────────────────────────────────

def parse_user_query(text: str) -> dict:
    """Extract search parameters from natural language query."""
    text_lower = text.lower()
    filters = {}

    # Operation type
    if any(w in text_lower for w in ['alquiler', 'alquilar', 'rent', 'аренда', 'снять', 'снять']):
        filters['operation'] = 'Alquiler'
    elif any(w in text_lower for w in ['venta', 'comprar', 'купить', 'продажа', 'buy', 'sale']):
        filters['operation'] = 'Venta'

    # Bedrooms
    bedroom_match = re.search(r'(\d+)\s*(hab|dormitor|room|комнат|спальн|bedroom)', text_lower)
    if bedroom_match:
        filters['bedrooms'] = int(bedroom_match.group(1))

    # Price max
    price_match = re.search(r'(?:hasta|max|до|under|menos de)\s*(\d+[\.,]?\d*)\s*[k€]?', text_lower)
    if price_match:
        price_str = price_match.group(1).replace('.', '').replace(',', '')
        price_val = int(price_str)
        if price_val < 10000:
            price_val *= 1000  # treat "250k" as 250000
        filters['price_max'] = price_val

    # City / location
    cities = ['valencia', 'alicante', 'benidorm', 'torrevieja', 'elche', 'puzol', 'sagunto']
    for city in cities:
        if city in text_lower:
            filters['city'] = city.capitalize()
            break

    return filters


def search_properties(properties: list[dict], filters: dict) -> list[dict]:
    """Filter properties based on parsed criteria."""
    results = properties.copy()

    if 'operation' in filters:
        results = [p for p in results if p['operation'] == filters['operation']]

    if 'bedrooms' in filters:
        results = [p for p in results
                   if p['bedrooms'] and int(p['bedrooms']) >= filters['bedrooms']]

    if 'price_max' in filters:
        results = [p for p in results
                   if p['price'] and float(p['price']) <= filters['price_max']]

    if 'city' in filters:
        results = [p for p in results
                   if filters['city'].lower() in p['city'].lower()]

    return results


# ─────────────────────────────────────────────
# BOT HANDLERS
# ─────────────────────────────────────────────

# In-memory property cache
_properties_cache: list[dict] = []
_cache_loaded_at: datetime | None = None


async def get_properties(context: ContextTypes.DEFAULT_TYPE = None) -> list[dict]:
    global _properties_cache, _cache_loaded_at
    # Reload once per day
    if not _properties_cache or (
        _cache_loaded_at and (datetime.now() - _cache_loaded_at).seconds > 3600 * 8
    ):
        _properties_cache = load_properties_from_xml(xml_url=XML_FEED_URL)
        _cache_loaded_at = datetime.now()
        logger.info(f"Cache refreshed: {len(_properties_cache)} properties")
    return _properties_cache


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    name = user.first_name or "друг"
    text = (
        f"👋 Привет, *{name}*\\!\n\n"
        f"Я бот агентства *Best Broker Valencia* 🏠\n\n"
        f"Помогу найти недвижимость в Испании\\. Просто напишите что ищете\\:\n\n"
        f"• _«alquiler 4 habitaciones Valencia»_\n"
        f"• _«купить квартиру до 230000»_\n"
        f"• _«аренда квартиры Валенсия»_\n\n"
        f"Или используйте команды:\n"
        f"/venta — все объекты на продажу\n"
        f"/alquiler — все объекты в аренду\n"
        f"/all — все объекты\n"
        f"/contact — связаться с агентом"
    )
    await update.message.reply_text(text, parse_mode='MarkdownV2')


async def cmd_venta(update: Update, context: ContextTypes.DEFAULT_TYPE):
    props = await get_properties(context)
    results = [p for p in props if p['operation'] == 'Venta']
    await send_results(update, results, "продажа")


async def cmd_alquiler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    props = await get_properties(context)
    results = [p for p in props if p['operation'] == 'Alquiler']
    await send_results(update, results, "аренда")


async def cmd_all(update: Update, context: ContextTypes.DEFAULT_TYPE):
    props = await get_properties(context)
    await send_results(update, props, "все объекты")


async def cmd_contact(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (
        f"📞 *Связаться с агентом*\n\n"
        f"Best Broker Valencia\n\n"
        f"📱 Телефон: `{AGENT_PHONE}`\n"
        f"💬 WhatsApp: {AGENT_WHATSAPP}\n\n"
        f"Мы работаем по всей Валенсии и области\\.\n"
        f"Бесплатная консультация\\!"
    )
    await update.message.reply_text(text, parse_mode='MarkdownV2')


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle free-text search queries."""
    text = update.message.text
    props = await get_properties(context)

    if not props:
        await update.message.reply_text(
            "⚠️ База объектов временно недоступна. Попробуйте позже или напишите нам напрямую: /contact"
        )
        return

    await update.message.reply_text("🔍 Ищу подходящие объекты...")

    filters = parse_user_query(text)
    results = search_properties(props, filters)

    if not results:
        # No results — suggest alternatives
        all_ops = list(set(p['operation'] for p in props))
        msg = (
            f"😔 По вашему запросу ничего не найдено.\n\n"
            f"У нас сейчас *{len(props)} объектов*.\n"
            f"Попробуйте:\n"
            f"/venta — объекты на продажу\n"
            f"/alquiler — объекты в аренду\n"
            f"/all — все объекты\n\n"
            f"Или опишите иначе что ищете."
        )
        await update.message.reply_text(msg, parse_mode='Markdown')
        return

    await send_results(update, results, f"запрос: «{text}»")

    # Notify agent about new lead
    await notify_agent(context, update.effective_user, text, len(results))


async def send_results(update: Update, results: list[dict], query_label: str):
    """Send property cards to user (max 5)."""
    total = len(results)
    shown = results[:5]

    if total == 0:
        await update.message.reply_text("Объектов не найдено. Попробуйте /all")
        return

    await update.message.reply_text(
        f"✅ Найдено *{total} объект(ов)* [{query_label}]"
        + ("\n\nПоказываю первые 5:" if total > 5 else ""),
        parse_mode='Markdown'
    )

    for i, p in enumerate(shown, 1):
        card_text = format_property_card(p, i, min(total, 5))
        keyboard = build_property_keyboard(p)

        # Send with photo if available
        if p['images']:
            try:
                await update.message.reply_photo(
                    photo=p['images'][0],
                    caption=card_text,
                    parse_mode='Markdown',
                    reply_markup=keyboard
                )
                continue
            except Exception:
                pass  # fallback to text

        await update.message.reply_text(
            card_text,
            parse_mode='Markdown',
            reply_markup=keyboard,
            disable_web_page_preview=False
        )

    if total > 5:
        await update.message.reply_text(
            f"💡 Показано 5 из {total}. Уточните запрос или свяжитесь с агентом: /contact"
        )


async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle inline button callbacks."""
    query = update.callback_query
    await query.answer()

    if query.data.startswith("contact_"):
        prop_id = query.data.replace("contact_", "")
        props = await get_properties(context)
        prop = next((p for p in props if p['id'] == prop_id), None)
        prop_info = f"Ref: {prop['ref']} | {prop['type']} {prop['operation']} {prop['price']}€" if prop else f"ID: {prop_id}"

        text = (
            f"📞 *Хотите узнать больше об этом объекте?*\n\n"
            f"`{prop_info}`\n\n"
            f"Свяжитесь с нашим агентом:\n"
            f"📱 {AGENT_PHONE}\n"
            f"💬 WhatsApp: {AGENT_WHATSAPP}"
        )
        await query.message.reply_text(text, parse_mode='Markdown')

        # Notify agent
        await notify_agent(context, update.effective_user, f"Интерес к объекту {prop_info}", 1)


async def notify_agent(context: ContextTypes.DEFAULT_TYPE, user, query: str, results_count: int):
    """Send lead notification to agent."""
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
            f"📊 Показано объектов: {results_count}\n"
            f"⏰ {datetime.now().strftime('%d.%m.%Y %H:%M')}"
        )
        await context.bot.send_message(
            chat_id=AGENT_CHAT_ID,
            text=text,
            parse_mode='Markdown'
        )
    except Exception as e:
        logger.error(f"Failed to notify agent: {e}")


# ─────────────────────────────────────────────
# MAIN
# ─────────────────────────────────────────────

def main():
    logger.info("Starting Best Broker Telegram Bot...")

    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", cmd_start))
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
