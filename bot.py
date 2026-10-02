import json
import os
import re
from pathlib import Path

from dotenv import load_dotenv
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application, CallbackQueryHandler, CommandHandler, ContextTypes,
    ConversationHandler, MessageHandler, filters,
)

from db import create_order, get_order, init_db, set_payment_claim, set_status

load_dotenv()
BOT_TOKEN = os.environ["BOT_TOKEN"]
PAYMENT_WALLET_NUMBER = os.getenv("PAYMENT_WALLET_NUMBER", "01XXXXXXXXX")
ADMIN_IDS = {int(x.strip()) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip().isdigit()}
PACKAGES = json.loads(Path("packages.json").read_text(encoding="utf-8"))

SELECT_NETWORK, SELECT_PACKAGE, ENTER_SERVICE_PHONE, ENTER_PAYMENT_REFERENCE = range(4)

def normalize_phone(value):
    digits = re.sub(r"\D", "", value or "")
    if digits.startswith("20") and len(digits) == 12:
        digits = "0" + digits[2:]
    return digits if len(digits) == 11 and digits.startswith("01") else None

def network_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(v["name"], callback_data=f"net:{k}")]
        for k, v in PACKAGES.items()
    ])

def package_keyboard(network):
    rows = [
        [InlineKeyboardButton(f'{p["name"]} — {p["price"]} جنيه', callback_data=f'pkg:{p["id"]}')]
        for p in PACKAGES[network]["packages"]
    ]
    rows.append([InlineKeyboardButton("⬅️ رجوع", callback_data="back:networks")])
    return InlineKeyboardMarkup(rows)

def package_by_id(network, package_id):
    return next((p for p in PACKAGES[network]["packages"] if p["id"] == package_id), None)

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.clear()
    text = "أهلاً بيك 👋\n\nاختر شركة الخط اللي عايز تشحن له الباقة:"
    if update.message:
        await update.message.reply_text(text, reply_markup=network_keyboard())
    else:
        q = update.callback_query
        await q.answer()
        await q.edit_message_text(text, reply_markup=network_keyboard())
    return SELECT_NETWORK

async def select_network(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    network = q.data.split(":", 1)[1]
    context.user_data["network"] = network
    await q.edit_message_text(
        f'اختر الباقة من {PACKAGES[network]["name"]}:',
        reply_markup=package_keyboard(network)
    )
    return SELECT_PACKAGE

async def select_package(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    network = context.user_data["network"]
    p = package_by_id(network, q.data.split(":",1)[1])
    context.user_data["package"] = p
    await q.edit_message_text(
        f'اخترت: {p["name"]} — {p["price"]} جنيه\n\n'
        "ابعت رقم الموبايل اللي هيتشحن له الباقة."
    )
    return ENTER_SERVICE_PHONE

async def service_phone(update: Update, context: ContextTypes.DEFAULT_TYPE):
    phone = normalize_phone(update.message.text)
    if not phone:
        await update.message.reply_text("الرقم غير صحيح. ابعته 11 رقم ويبدأ بـ 01.")
        return ENTER_SERVICE_PHONE

    p = context.user_data["package"]
    network = context.user_data["network"]
    u = update.effective_user

    oid = create_order(
        u.id, update.effective_chat.id, u.username, u.full_name,
        network, p["id"], p["name"], p["price"], phone
    )
    context.user_data["order_id"] = oid

    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ تم التحويل", callback_data=f"paid_click:{oid}")],
        [InlineKeyboardButton("❌ إلغاء الطلب", callback_data=f"cancel:{oid}")]
    ])

    await update.message.reply_text(
        f"🧾 رقم الطلب: #{oid}\n"
        f"الشركة: {PACKAGES[network]['name']}\n"
        f"الباقة: {p['name']}\n"
        f"رقم الشحن: {phone}\n"
        f"المبلغ: {p['price']} جنيه\n\n"
        f"حوّل إلى المحفظة:\n📱 {PAYMENT_WALLET_NUMBER}\n\n"
        "بعد التحويل اضغط «تم التحويل».",
        reply_markup=kb
    )
    return SELECT_PACKAGE

async def paid_click(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    oid = int(q.data.split(":")[1])
    order = get_order(oid)
    if not order or order["telegram_user_id"] != update.effective_user.id:
        await q.edit_message_text("الطلب غير متاح.")
        return ConversationHandler.END

    context.user_data["order_id"] = oid
    await q.edit_message_text(
        f"طلب #{oid}\n\n"
        "للتأكيد التلقائي ابعت واحد من الاتنين:\n\n"
        "1️⃣ رقم المعاملة Transaction ID الموجود في رسالة التحويل (الأفضل).\n"
        "مثال: 25000198142480\n\n"
        "أو\n\n"
        "2️⃣ اسم المُحوِّل بالضبط كما يظهر في Orange Cash.\n"
        "مثال: Mohamed A Saleh"
    )
    return ENTER_PAYMENT_REFERENCE

async def payment_reference(update: Update, context: ContextTypes.DEFAULT_TYPE):
    value = update.message.text.strip()
    oid = context.user_data.get("order_id")
    order = get_order(oid)
    if not order or order["telegram_user_id"] != update.effective_user.id:
        await update.message.reply_text("الطلب غير موجود. ابدأ /start")
        return ConversationHandler.END

    if re.fullmatch(r"\d{10,30}", value):
        txid = value
        payer_name = None
        label = f"رقم المعاملة: {txid}"
    else:
        txid = None
        payer_name = value
        label = f"اسم المُحوِّل: {payer_name}"

    set_payment_claim(oid, payer_name=payer_name, transaction_id=txid)

    await update.message.reply_text(
        f"✅ تم تسجيل بيانات الدفع للطلب #{oid}\n"
        f"{label}\n\n"
        "النظام الآن ينتظر رسالة Orange Cash على خط الاستلام وسيطابقها تلقائياً.\n"
        "إذا لم يجد تطابقاً فسيظل الطلب للمراجعة اليدوية."
    )

    admin_kb = InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ تأكيد يدوي", callback_data=f"admin_paid:{oid}"),
        InlineKeyboardButton("❌ رفض", callback_data=f"admin_reject:{oid}")
    ]])
    admin_text = (
        f"💳 طلب جديد ينتظر التحقق #{oid}\n"
        f"العميل: {order['customer_name']} (@{order['username'] or '-'})\n"
        f"الشركة: {PACKAGES[order['network']]['name']}\n"
        f"الباقة: {order['package_name']}\n"
        f"رقم الشحن: {order['service_phone']}\n"
        f"المبلغ: {order['amount']} جنيه\n"
        f"{label}"
    )
    for admin_id in ADMIN_IDS:
        try:
            await context.bot.send_message(admin_id, admin_text, reply_markup=admin_kb)
        except Exception:
            pass

    return ConversationHandler.END

async def cancel_order(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    oid = int(q.data.split(":")[1])
    order = get_order(oid)
    if not order or order["telegram_user_id"] != update.effective_user.id:
        return ConversationHandler.END
    if order["status"] in ("paid","completed"):
        await q.answer("لا يمكن الإلغاء بعد تأكيد الدفع.", show_alert=True)
        return ConversationHandler.END
    set_status(oid, "cancelled")
    await q.edit_message_text(f"تم إلغاء الطلب #{oid}.")
    return ConversationHandler.END

async def admin_action(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if update.effective_user.id not in ADMIN_IDS:
        await q.answer("غير مسموح.", show_alert=True)
        return

    action, raw = q.data.split(":")
    oid = int(raw)
    order = get_order(oid)
    if not order:
        return

    if action == "admin_paid":
        set_status(oid, "paid")
        await context.bot.send_message(order["telegram_chat_id"], f"✅ تم تأكيد دفع الطلب #{oid}.")
    elif action == "admin_reject":
        set_status(oid, "payment_rejected")
        await context.bot.send_message(order["telegram_chat_id"], f"❌ لم يتم تأكيد دفع الطلب #{oid}.")
    elif action == "admin_done":
        set_status(oid, "completed")
        await context.bot.send_message(
            order["telegram_chat_id"],
            f"🎉 تم تنفيذ الطلب #{oid} بنجاح.\n"
            f"تم شحن {order['package_name']} على {order['service_phone']}."
        )

async def order_status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text("استخدم: /order 123")
        return
    oid = int(context.args[0])
    order = get_order(oid)
    if not order or (order["telegram_user_id"] != update.effective_user.id and update.effective_user.id not in ADMIN_IDS):
        await update.message.reply_text("الطلب غير موجود.")
        return
    statuses = {
        "waiting_payment":"بانتظار الدفع",
        "awaiting_verification":"بانتظار رسالة Orange Cash",
        "paid":"تم تأكيد الدفع",
        "completed":"تم الشحن",
        "cancelled":"ملغي",
        "payment_rejected":"الدفع مرفوض",
    }
    await update.message.reply_text(
        f"طلب #{oid}\nالحالة: {statuses.get(order['status'], order['status'])}\n"
        f"الباقة: {order['package_name']}\nرقم الشحن: {order['service_phone']}\n"
        f"المبلغ: {order['amount']} جنيه"
    )


def create_application():
    """Build the Telegram application and register all handlers."""
    init_db()
    app = Application.builder().token(BOT_TOKEN).build()

    conv = ConversationHandler(
        entry_points=[CommandHandler("start", start)],
        states={
            SELECT_NETWORK:[CallbackQueryHandler(select_network, pattern=r"^net:")],
            SELECT_PACKAGE:[
                CallbackQueryHandler(select_package, pattern=r"^pkg:"),
                CallbackQueryHandler(start, pattern=r"^back:networks$"),
                CallbackQueryHandler(paid_click, pattern=r"^paid_click:"),
                CallbackQueryHandler(cancel_order, pattern=r"^cancel:"),
            ],
            ENTER_SERVICE_PHONE:[MessageHandler(filters.TEXT & ~filters.COMMAND, service_phone)],
            ENTER_PAYMENT_REFERENCE:[MessageHandler(filters.TEXT & ~filters.COMMAND, payment_reference)],
        },
        fallbacks=[CommandHandler("start", start)],
        allow_reentry=True,
    )
    app.add_handler(conv)
    app.add_handler(CommandHandler("order", order_status))
    app.add_handler(CallbackQueryHandler(admin_action, pattern=r"^admin_(paid|reject|done):"))
    return app


def main():
    app = create_application()
    print("Bot is running in local polling mode...")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
