import os
from datetime import datetime, timezone

from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel
from telegram import Bot

from db import (
    find_match_for_payment, get_order, init_db, save_sms_event,
    set_status, transaction_exists
)
from orange_cash_parser import parse_orange_cash_sms
from api_client import process_digital_order

load_dotenv()
SMS_API_SECRET = os.environ["SMS_API_SECRET"]
BOT_TOKEN = os.environ["BOT_TOKEN"]
ADMIN_IDS = {int(x.strip()) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip().isdigit()}
bot = Bot(BOT_TOKEN)

app = FastAPI(title="Recharge Bot SMS Bridge")

class RawSms(BaseModel):
    raw_message: str
    sms_sender: str | None = None
    received_at: str | None = None

@app.on_event("startup")
def startup():
    init_db()

@app.get("/health")
def health():
    return {"ok": True}

@app.post("/sms/raw")
async def sms_raw(payload: RawSms, x_api_secret: str = Header(default="")):
    if x_api_secret != SMS_API_SECRET:
        raise HTTPException(status_code=401, detail="Unauthorized")

    parsed = parse_orange_cash_sms(payload.raw_message)
    if not parsed:
        return {"ok": False, "parsed": False, "reason": "Unsupported SMS format"}

    if transaction_exists(parsed.transaction_id):
        return {
            "ok": True, "parsed": True, "duplicate": True,
            "transaction_id": parsed.transaction_id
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
            
            await bot.send_message(
                chat_id=order["telegram_chat_id"],
                text=(
                    f"✅ تم التحقق من الدفع تلقائياً للطلب #{matched_order_id}\n"
                    f"المبلغ: {parsed.amount:.2f} جنيه\n\n"
                    f"🎉 المنتج: {order['package_name']}\n"
                    f"{api_result}"
                )
            )
        except Exception as e:
            # If API fails, keep it as "paid" and notify admin
            await bot.send_message(
                chat_id=order["telegram_chat_id"],
                text=(
                    f"✅ تم التحقق من الدفع للطلب #{matched_order_id}\n"
                    "لكن حدث خطأ أثناء جلب الكود/الشحن. الدعم الفني سيقوم بتنفيذه يدوياً."
                )
            )
            for admin_id in ADMIN_IDS:
                try:
                    await bot.send_message(
                        chat_id=admin_id,
                        text=(
                            f"⚠️ خطأ API في الطلب #{matched_order_id}:\n{e}\n\n"
                            f"يرجى تنفيذ الطلب يدوياً للعميل."
                        )
                    )
                except Exception:
                    pass

        for admin_id in ADMIN_IDS:
            try:
                await bot.send_message(
                    chat_id=admin_id,
                    text=(
                        f"✅ دفع مؤكد تلقائياً للطلب #{matched_order_id}\n"
                        f"المحوّل: {parsed.payer_name}\n"
                        f"المبلغ: {parsed.amount:.2f} جنيه\n"
                        f"رقم المعاملة: {parsed.transaction_id}\n"
                        f"رقم الحساب/ID: {order['service_phone']}"
                    )
                )
            except Exception:
                pass
    else:
        for admin_id in ADMIN_IDS:
            try:
                await bot.send_message(
                    chat_id=admin_id,
                    text=(
                        "⚠️ وصلت رسالة Orange Cash ولم تتم مطابقتها تلقائياً.\n"
                        f"المحوّل: {parsed.payer_name}\n"
                        f"المبلغ: {parsed.amount:.2f} جنيه\n"
                        f"رقم المعاملة: {parsed.transaction_id}\n"
                        f"عدد الطلبات المحتملة: {len(matches)}"
                    )
                )
            except Exception:
                pass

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
