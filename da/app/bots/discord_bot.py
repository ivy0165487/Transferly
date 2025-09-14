# app/bots/discord_bot.py
from ..bridge_manager import manager

def _safe_int(v):
    try:
        return int(str(v).strip())
    except Exception:
        return None

def create_bot(telegram_send_fn):
    """
    Returns:
      - bot: discord.Client
      - send_to_discord(bridge, sender, text, files): coroutine to send into Discord
    """
    import discord
    import io

    intents = discord.Intents.default()
    intents.message_content = True
    bot = discord.Client(intents=intents)

    # --- sender used by Telegram -> Discord ---
    async def send_to_discord(bridge, sender, text, files):
        try:
            channel_id = _safe_int(bridge.discord_channel_id)
            if channel_id is None:
                print(f"[T->D] ❌ Invalid discord_channel_id on bridge: {bridge.discord_channel_id!r}")
                return

            ch = bot.get_channel(channel_id)
            if not ch:
                print(f"[T->D] ❌ No access to Discord channel {channel_id} (wrong ID or missing permissions)")
                return

            content = f"{sender}: {text}" if text else f"{sender}"
            await ch.send(content[:1900] if content else " ")

            # Optional: files (list of (filename, bytes, mime))
            for fname, data, mime in (files or []):
                await ch.send(file=discord.File(fp=io.BytesIO(data), filename=fname))

            print(f"[T->D] ✅ Sent to Discord channel {channel_id}")
        except discord.errors.Forbidden:
            print("[T->D] ❌ Forbidden (missing Send Messages)")
        except discord.errors.HTTPException as e:
            print(f"[T->D] ❌ HTTPException: {e}")
        except Exception as e:
            print(f"[T->D] ❌ Unexpected error sending to Discord: {e}")

    # --- Discord -> Telegram handler (register once) ---
    if not getattr(bot, "_bridge_on_message_registered", False):

        @bot.event
        async def on_message(message: "discord.Message"):
            # ignore bot/self messages
            if getattr(message.author, "bot", False):
                return

            chan_id = message.channel.id
            text = message.content or ""

            # find matching active bridges for this channel
            matches = [
                b for b in manager.bridges.values()
                if getattr(b, "active", True) and _safe_int(b.discord_channel_id) == chan_id
            ]

            # dedupe by target Telegram chat id to avoid duplicates from duplicate Bridge rows
            sent_tg_chats = set()
            for b in matches:
                tg_chat = str(b.telegram_chat_id).strip()
                if tg_chat in sent_tg_chats:
                    continue
                sent_tg_chats.add(tg_chat)

                try:
                    await telegram_send_fn(b, str(message.author), text, [])
                except Exception as e:
                    print(f"[D->T] ❌ Error forwarding to Telegram for bridge {b.id}: {e}")

        bot._bridge_on_message_registered = True
        print("[Discord] ✅ on_message handler registered")
    else:
        print("[Discord] ⚠️ on_message handler already registered, skipping")

    return bot, send_to_discord

