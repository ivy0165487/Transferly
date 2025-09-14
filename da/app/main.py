import asyncio
from datetime import datetime, timedelta

from fastapi import FastAPI, Request, Depends, Form
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .config import settings
from .db import engine, SessionLocal
from .models import Base, Bridge, Log, User
from .bridge_manager import manager
from .billing import router as billing_router
from .auth import router as auth_router, get_current_user
from .bots.discord_bot import create_bot as create_discord_bot
from .bots.telegram_bot import create_app as create_telegram_app


# ---------------- Database Init ----------------
Base.metadata.create_all(bind=engine)


# ---------------- FastAPI Init ----------------
app = FastAPI(title="Transferly")
templates = Jinja2Templates(directory="app/templates")
app.mount("/static", StaticFiles(directory="app/static"), name="static")
app.include_router(billing_router)
app.include_router(auth_router)


# ---------------- Authentication ----------------
def get_authenticated_user(request: Request):
    """Dependency that requires authentication and reloads from DB"""
    session_user = get_current_user(request)
    if not session_user:
        from fastapi import HTTPException
        raise HTTPException(status_code=401, detail="Authentication required")

    with SessionLocal() as db:
        user = db.query(User).filter_by(email=session_user.email).first()
    return user


# ---------------- Discord / Telegram Glue ----------------
dc_bot = None
tg_app = None
send_to_discord = None


async def telegram_send_fn(bridge: Bridge, sender: str, text: str, files):
    """Forward messages into Telegram"""
    from .main import tg_app  # lazy import
    msg = f"{sender}: {text}" if text else f"{sender}"
    try:
        await tg_app.bot.send_message(chat_id=int(bridge.telegram_chat_id), text=msg)
        for fname, data, mime in files:
            from telegram import InputFile
            await tg_app.bot.send_document(
                chat_id=int(bridge.telegram_chat_id),
                document=InputFile(data, filename=fname)
            )
        print(f"[T->T] ✅ Sent to Telegram chat {bridge.telegram_chat_id}")
    except Exception as e:
        print(f"[T->T] ❌ ERROR sending to Telegram chat {bridge.telegram_chat_id}: {e}")


async def discord_send_fn(bridge: Bridge, sender: str, text: str, files):
    import io as _io
    import discord as _discord

    if dc_bot is None:
        print("[T->D] ❌ dc_bot is None (Discord bot not started yet)")
        return

    try:
        channel_id = int(bridge.discord_channel_id)
    except Exception:
        print(f"[T->D] ❌ Invalid discord_channel_id on bridge: {bridge.discord_channel_id!r}")
        return

    ch = dc_bot.get_channel(channel_id)
    if not ch:
        print(f"[T->D] ❌ No access to Discord channel {channel_id}")
        return

    content = f"{sender}: {text}" if text else f"{sender}"
    try:
        await ch.send(content[:1900] if content else " ")

        for fname, data, mime in files:
            await ch.send(file=_discord.File(fp=_io.BytesIO(data), filename=fname))

        print(f"[T->D] ✅ Forwarded from Telegram to Discord channel {channel_id}")
    except Exception as e:
        print(f"[T->D] ❌ Error sending to Discord: {e}")

# ---------------- Startup / Shutdown ----------------
@app.on_event("startup")
async def startup_event():
    global dc_bot, tg_app, send_to_discord

    if getattr(app.state, "bots_started", False):
        print("[Startup] ⚠️ Bots already started, skipping duplicate startup")
        return
    app.state.bots_started = True

    with SessionLocal() as db:
        manager.load_from_db(db)

    dc_bot, send_to_discord = create_discord_bot(telegram_send_fn)
    tg_app = create_telegram_app(settings.telegram_token, send_to_discord)


    async def run_discord():
        print("[Startup] Discord bot starting…")
        try:
            await dc_bot.start(settings.discord_token)
        except Exception as e:
            print("[Startup] ❌ Discord bot crashed:", e)

    async def run_telegram():
        print("[Startup] Telegram bot starting…")
        try:
            await tg_app.initialize()
            await tg_app.start()
            await tg_app.updater.start_polling()
            await asyncio.Event().wait()  # keep alive
        except Exception as e:
            print("[Startup] ❌ Telegram bot crashed:", e)

    app.state.tasks = []
    for coro in (run_discord(), run_telegram()):
        task = asyncio.create_task(coro)
        task.add_done_callback(lambda t: print("[Startup] Bot task finished:", t.exception()))
        app.state.tasks.append(task)

    print("Bots started")


@app.on_event("shutdown")
async def shutdown_event():
    global dc_bot, tg_app

    # Stop Telegram cleanly
    if tg_app:
        await tg_app.stop()
        await tg_app.shutdown()

    # Stop Discord cleanly
    if dc_bot:
        await dc_bot.close()

    for t in getattr(app.state, "tasks", []):
        t.cancel()


# ---------------- UI Routes ----------------
@app.get("/", response_class=HTMLResponse)
def dashboard(request: Request):
    """Dashboard with analytics"""
    user = get_current_user(request)
    if not user:
        return RedirectResponse("/auth/login", status_code=302)

    with SessionLocal() as db:
        total = db.query(Bridge).count()
        active = db.query(Bridge).filter_by(active=True).count()
        since = datetime.utcnow() - timedelta(hours=24)
        last24 = db.query(Log).filter(Log.created_at >= since).count()
        bridges = db.query(Bridge).order_by(Bridge.created_at.desc()).all()

    return templates.TemplateResponse(
        "dashboard.html",
        {
            "request": request,
            "tab": "dash",
            "title": "Dashboard",
            "totals": {"total": total, "active": active, "last24": last24},
            "bridges": bridges,
            "user_email": user.email,
            "user_plan": user.plan,
        },
    )


@app.get("/Create", response_class=HTMLResponse)
def create_form(request: Request, user: User = Depends(get_authenticated_user)):
    return templates.TemplateResponse(
        "create.html",
        {
            "request": request,
            "tab": "dash",
            "user_email": user.email,
            "user_plan": user.plan,
        },
    )


@app.post("/Create")
async def create_bridge(
    request: Request,
    name: str = Form(...),
    telegram_chat_id: str = Form(...),
    discord_channel_id: str = Form(...),
):
    session_user = get_current_user(request)
    if not session_user:
        return RedirectResponse("/auth/login", status_code=302)

    with SessionLocal() as db:
        user = db.query(User).filter_by(email=session_user.email).first()

        # enforce free plan limits
        bridge_count = db.query(Bridge).count()
        if user.plan == "free" and bridge_count >= 1:
            from fastapi import HTTPException
            raise HTTPException(status_code=403, detail="Free plan allows only 1 bridge. Upgrade to Premium.")

        b = Bridge(
            name=name.strip(),
            telegram_chat_id=telegram_chat_id.strip(),
            discord_channel_id=discord_channel_id.strip(),
            active=True,
        )
        db.add(b)
        db.commit()
        db.refresh(b)
        await manager.add(b)

    return RedirectResponse("/", status_code=303)


@app.post("/toggle/{bridge_id}")
async def toggle_bridge(bridge_id: int):
    with SessionLocal() as db:
        b = db.get(Bridge, bridge_id)
        if not b:
            return RedirectResponse("/", 303)
        b.active = not b.active
        db.commit()
        if b.active:
            await manager.add(b)
        else:
            await manager.remove(b.id)
    return RedirectResponse("/", 303)


@app.post("/delete/{bridge_id}")
async def delete_bridge(bridge_id: int):
    with SessionLocal() as db:
        b = db.get(Bridge, bridge_id)
        if b:
            db.delete(b)
            db.commit()
            await manager.remove(bridge_id)
    return RedirectResponse("/", 303)


@app.get("/Billing", response_class=HTMLResponse)
def billing_page(request: Request, user: User = Depends(get_authenticated_user)):
    with SessionLocal() as db:
        fresh_user = db.query(User).filter_by(email=user.email).first()

    return templates.TemplateResponse(
        "billing.html",
        {
            "request": request,
            "tab": "billing",
            "user_email": fresh_user.email,
            "user_plan": fresh_user.plan,
        },
    )



# ---------------- Entrypoint ----------------
def create_app():
    return app


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host=settings.host, port=settings.port, reload=False)
