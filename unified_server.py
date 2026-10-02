import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException, Request
from pydantic import BaseModel
from telegram import Update

from bot import create_application, render_template
from db import (
    find_match_for_payment,
    get_order,
    get_setting,
    init_db,
    save_sms_event,
    set_status,
    transaction_exists,
)
from orange_cash_parser import parse_orange_cash_sms

from api_client import process_digital_order

load_dotenv()

SMS_API_SECRET = os.getenv("SMS_API_SECRET", "secret")
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "https://example.com").rstrip("/")
TELEGRAM_WEBHOOK_SECRET = os.getenv("TELEGRAM_WEBHOOK_SECRET", "webhook_secret")

telegram_app = create_application()


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()

    await telegram_app.initialize()
    await telegram_app.start()

    webhook_url = f"{PUBLIC_BASE_URL}/telegram"
    try:
        await telegram_app.bot.set_webhook(
            url=webhook_url,
            allowed_updates=Update.ALL_TYPES,
            secret_token=TELEGRAM_WEBHOOK_SECRET,
            drop_pending_updates=False,
        )
        print(f"Telegram webhook configured: {webhook_url}")
    except Exception as e:
        print(f"Failed to set webhook: {e}")
        print("Make sure your TELEGRAM_WEBHOOK_SECRET only contains A-Z, a-z, 0-9, _, and -")

    try:
        yield
    finally:
        await telegram_app.stop()
        await telegram_app.shutdown()


app = FastAPI(
    title="Recharge Bot Unified Server",
    lifespan=lifespan,
)


class RawSms(BaseModel):
    raw_message: str
    sms_sender: str | None = None
    received_at: str | None = None


@app.get("/")
async def root():
    return {
        "ok": True,
        "service": "recharge-bot",
        "telegram_webhook": "/telegram",
        "sms_endpoint": "/sms/raw",
    }


@app.get("/health")
async def health():
    return {"ok": True}


@app.post("/telegram")
async def telegram_webhook(
    request: Request,
    x_telegram_bot_api_secret_token: str = Header(default=""),
):
    if x_telegram_bot_api_secret_token != TELEGRAM_WEBHOOK_SECRET:
        raise HTTPException(status_code=401, detail="Invalid Telegram webhook secret")

    payload = await request.json()
    update = Update.de_json(payload, telegram_app.bot)
    await telegram_app.update_queue.put(update)
    return {"ok": True}


@app.post("/sms/raw")
async def sms_raw(
    payload: RawSms,
    x_api_secret: str = Header(default=""),
):
    if x_api_secret != SMS_API_SECRET:
        raise HTTPException(status_code=401, detail="Unauthorized")

    parsed = parse_orange_cash_sms(payload.raw_message)
    if not parsed:
        return {
            "ok": False,
            "parsed": False,
            "reason": "Unsupported SMS format",
        }

    if transaction_exists(parsed.transaction_id):
        return {
            "ok": True,
            "parsed": True,
            "duplicate": True,
            "transaction_id": parsed.transaction_id,
        }

    received_at = payload.received_at or datetime.now(timezone.utc).isoformat()

    matches, matched_by = find_match_for_payment(
        payer_name=parsed.payer_name,
        amount=parsed.amount,
        transaction_id=parsed.transaction_id,
    )

    matched_order_id = None

    if len(matches) == 1:
        order = matches[0]
        matched_order_id = order["id"]
        set_status(matched_order_id, "paid")

    save_sms_event(
        payer_name=parsed.payer_name,
        amount=parsed.amount,
        transaction_id=parsed.transaction_id,
        sms_sender=payload.sms_sender,
        raw_message=payload.raw_message,
        received_at=received_at,
        matched_order_id=matched_order_id,
    )

    if matched_order_id:
        order = get_order(matched_order_id)

        try:
            # We matched the order, now trigger the API
            api_result = await process_digital_order(matched_order_id, order["package_id"], order["service_phone"])
            set_status(matched_order_id, "completed")
            
            customer_message = (
                f"✅ تم التحقق من الدفع تلقائياً للطلب #{matched_order_id}\n"
                f"المبلغ: {parsed.amount:.2f} جنيه\n\n"
                f"🎉 المنتج: {order['package_name']}\n"
                f"{api_result}"
            )
            await telegram_app.bot.send_message(
                chat_id=order["telegram_chat_id"],
                text=customer_message,
            )
        except Exception as exc:
            print("Customer Telegram notification / API failed:", exc)
            # If API fails, keep it as "paid" and notify user that it will be manual
            try:
                await telegram_app.bot.send_message(
                    chat_id=order["telegram_chat_id"],
                    text=(
                        f"✅ تم التحقق من الدفع للطلب #{matched_order_id}\n"
                        "لكن حدث خطأ أثناء جلب الكود/الشحن. الدعم الفني سيقوم بتنفيذه يدوياً."
                    )
                )
            except Exception:
                pass

        admin_ids = {
            int(x.strip())
            for x in os.getenv("ADMIN_IDS", "").split(",")
            if x.strip().isdigit()
        }

        for admin_id in admin_ids:
            try:
                await telegram_app.bot.send_message(
                    chat_id=admin_id,
                    text=(
                        f"✅ دفع مؤكد تلقائياً للطلب #{matched_order_id}\n"
                        f"المحوّل: {parsed.payer_name}\n"
                        f"المبلغ: {parsed.amount:.2f} جنيه\n"
                        f"رقم المعاملة: {parsed.transaction_id}\n"
                        f"رقم الشحن: {order['service_phone']}"
                    ),
                )
            except Exception as exc:
                print("Admin Telegram notification failed:", exc)

    return {
        "ok": True,
        "parsed": True,
        "language": parsed.language,
        "amount": parsed.amount,
        "payer_name": parsed.payer_name,
        "transaction_id": parsed.transaction_id,
        "matched": matched_order_id is not None,
        "matched_by": matched_by if matched_order_id else None,
        "order_id": matched_order_id,
        "candidate_count": len(matches),
    }
