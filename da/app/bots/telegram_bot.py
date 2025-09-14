# app/bots/telegram_bot.py
from ..bridge_manager import manager

def _safe_int(v):
    try:
        return int(str(v).strip())
    except Exception:
        return None

def create_app(token: str, send_to_discord):
    """
    Build a PTB v20+ Application that forwards Telegram -> Discord using the provided callback.
    send_to_discord(bridge, sender, text, files) should be an awaitable (from discord_bot.create_bot).
    """
    from telegram.ext import ApplicationBuilder, MessageHandler, filters

    app = ApplicationBuilder().token(token).build()

    async def on_message(update, context):
        # basic guards
        chat = update.effective_chat
        msg = update.effective_message
        user = update.effective_user
        


        if not chat or not msg:
            return
        if user and user.is_bot:
            return

        chat_id = chat.id
        # text from message or caption
        text = (msg.text or msg.caption or "").strip()

        # Find matching active bridges for this Telegram chat
        matches = [
            b for b in manager.bridges.values()
            if getattr(b, "active", True) and _safe_int(b.telegram_chat_id) == chat_id
        ]

        # Deduplicate by Discord channel target to avoid multiple sends
        sent_dc_channels = set()
        for b in matches:
            dc_channel = str(b.discord_channel_id).strip()
            if dc_channel in sent_dc_channels:
                continue
            sent_dc_channels.add(dc_channel)

            sender_name = (user.full_name if user else "Telegram")
            try:
                await send_to_discord(b, sender_name, text, [])
            except Exception as e:
                print(f"[T->D] ❌ Error forwarding to Discord for bridge {b.id}: {e}")

    # Only handle messages (text/caption); you can add media handlers later
    app.add_handler(MessageHandler(filters.ALL, on_message))


    return app
