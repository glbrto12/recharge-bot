import os
import re
import httpx
import hashlib

from dotenv import load_dotenv
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application, CallbackQueryHandler, CommandHandler, ContextTypes,
    ConversationHandler, MessageHandler, filters,
)

from db import (
    add_package, create_order, delete_package, get_network, get_order, get_package,
    get_setting, init_db, list_networks, list_orders, list_packages, set_payment_claim,
    set_setting, set_status, toggle_package, update_package_name, update_package_price,
    connect, IS_POSTGRES, clear_catalog
)
from api_client import process_digital_order

load_dotenv()
BOT_TOKEN = os.getenv("BOT_TOKEN", "dummy_token")
ADMIN_IDS = {int(x.strip()) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip().isdigit()}

SELECT_NETWORK, SELECT_PACKAGE, ENTER_QUANTITY, ENTER_SERVICE_PHONE, ENTER_PAYMENT_REFERENCE = range(5)
ADM_MENU, ADM_ADD_NAME, ADM_ADD_PRICE, ADM_EDIT_NAME, ADM_EDIT_PRICE, ADM_EDIT_WALLET, ADM_EDIT_MESSAGE, ADM_ADD_ID = range(20, 28)

STATUS_AR = {
    "waiting_payment":"بانتظار الدفع",
    "awaiting_verification":"بانتظار التحقق",
    "paid":"تم تأكيد الدفع",
    "completed":"تم الشحن",
    "cancelled":"ملغي",
    "payment_rejected":"الدفع مرفوض",
}

MESSAGE_KEYS = {
    "payment_confirmed_message": "✅ رسالة تأكيد الدفع التلقائي",
    "manual_payment_confirmed_message": "✅ رسالة تأكيد الدفع اليدوي",
    "order_completed_message": "📦 رسالة اكتمال الشحن",
    "payment_rejected_message": "❌ رسالة رفض الدفع",
}


class SafeDict(dict):
    def __missing__(self, key):
        return "{" + key + "}"


def render_template(template, **values):
    try:
        return template.format_map(SafeDict(values))
    except Exception:
        return template


def normalize_phone(value):
    # For digital products, this is the Player ID or Email. We don't restrict it to 11 digits anymore.
    # Just return the stripped value if it's not empty.
    val = (value or "").strip()
    return val if val else None


def is_admin(user_id):
    return user_id in ADMIN_IDS


def network_keyboard():
    rows = [[InlineKeyboardButton(n["name"], callback_data=f'net:{n["code"]}')] for n in list_networks(True)]
    return InlineKeyboardMarkup(rows)


def package_keyboard(network):
    rows = [[InlineKeyboardButton(f'{p["name"]} — {float(p["price"]):g} جنيه', callback_data=f'pkg:{p["id"]}')]
            for p in list_packages(network, True)]
    rows.append([InlineKeyboardButton("⬅️ رجوع", callback_data="back:networks")])
    return InlineKeyboardMarkup(rows)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.clear()
    text = "أهلاً بيك 👋\n\nاختر القسم (ألعاب، بطاقات، حسابات):"
    kb = network_keyboard()
    if update.message:
        await update.message.reply_text(text, reply_markup=kb)
    else:
        q = update.callback_query
        await q.answer()
        await q.edit_message_text(text, reply_markup=kb)
    return SELECT_NETWORK


async def select_network(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    network = q.data.split(":", 1)[1]
    n = get_network(network)
    if not n:
        await q.edit_message_text("القسم غير متاح حالياً.")
        return ConversationHandler.END
    context.user_data["network"] = network
    await q.edit_message_text(f'اختر المنتج من قسم {n["name"]}:', reply_markup=package_keyboard(network))
    return SELECT_PACKAGE


async def select_package(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    p = get_package(q.data.split(":", 1)[1])
    if not p or not bool(p["active"]):
        await q.edit_message_text("المنتج غير متاح حالياً. ابدأ من جديد /start")
        return ConversationHandler.END
    context.user_data["package_id"] = p["id"]
    
    desc_text = f"\n\n📝 وصف الخدمة:\n{p['description']}" if p.get("description") else ""
    
    await q.edit_message_text(
        f'اخترت: {p["name"]}{desc_text}\n\n'
        f"💵 السعر لكل 1000: {float(p['price']):g} جنيه\n"
        f"🔻 الحد الأدنى: {p.get('min_qty', 1)} | 🔺 الحد الأقصى: {p.get('max_qty', 100000)}\n\n"
        "أدخل الكمية التي تريدها (بالأرقام فقط):"
    )
    return ENTER_QUANTITY

async def enter_quantity(update: Update, context: ContextTypes.DEFAULT_TYPE):
    qty_str = update.message.text.strip()
    if not qty_str.isdigit():
        await update.message.reply_text("الرجاء إدخال الكمية كأرقام فقط.")
        return ENTER_QUANTITY
        
    qty = int(qty_str)
    p = get_package(context.user_data["package_id"])
    min_q = int(p.get("min_qty", 1))
    max_q = int(p.get("max_qty", 100000))
    
    if qty < min_q or qty > max_q:
        await update.message.reply_text(f"الكمية غير متاحة! يرجى إدخال كمية بين {min_q} و {max_q}.")
        return ENTER_QUANTITY
        
    calculated_price = round((float(p["price"]) * qty) / 1000.0, 2)
    if calculated_price <= 0:
        calculated_price = float(p["price"])
        
    context.user_data["quantity"] = qty
    context.user_data["calculated_price"] = calculated_price
    
    await update.message.reply_text(
        f"الكمية: {qty}\nالسعر الإجمالي: {calculated_price} جنيه\n\n"
        "الآن ابعت الرابط (Link) أو اليوزرنيم للحصول على الخدمة:"
    )
    return ENTER_SERVICE_PHONE


async def service_phone(update: Update, context: ContextTypes.DEFAULT_TYPE):
    phone = normalize_phone(update.message.text)
    if not phone:
        await update.message.reply_text("البيانات غير صحيحة. ابعت الـ ID أو الإيميل.")
        return ENTER_SERVICE_PHONE

    p = get_package(context.user_data["package_id"])
    if not p or not bool(p["active"]):
        await update.message.reply_text("المنتج اتغير أو اتوقف. ابدأ من جديد /start")
        return ConversationHandler.END
    n = get_network(p["network"])
    u = update.effective_user
    
    qty = context.user_data.get("quantity", 1000)
    final_price = context.user_data.get("calculated_price", float(p["price"]))
    
    oid = create_order(u.id, update.effective_chat.id, u.username, u.full_name,
                       p["network"], p["id"], p["name"], final_price, phone, quantity=qty)
    context.user_data["order_id"] = oid

    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ تم التحويل", callback_data=f"paid_click:{oid}")],
        [InlineKeyboardButton("❌ إلغاء الطلب", callback_data=f"cancel:{oid}")]
    ])
    wallet = get_setting("wallet_number", "01XXXXXXXXX")
    await update.message.reply_text(
        f"🧾 رقم الطلب: #{oid}\n"
        f"القسم: {n['name'] if n else p['network']}\n"
        f"المنتج: {p['name']}\n"
        f"الرابط/اليوزر: {phone}\n"
        f"الكمية: {qty}\n"
        f"المبلغ: {final_price:g} جنيه\n\n"
        f"حوّل إلى المحفظة:\n📱 {wallet}\n\n"
        "بعد التحويل اضغط «تم التحويل».", reply_markup=kb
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
        "ابعت رقم المعاملة Transaction ID الموجود في رسالة التحويل (الأفضل).\n"
        "مثال: 25000198142480\n\n"
        "ولو مش معاك، ابعت اسم المُحوِّل بالضبط كما يظهر في Orange Cash."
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
        txid, payer_name, label = value, None, f"رقم المعاملة: {value}"
    else:
        txid, payer_name, label = None, value, f"اسم المُحوِّل: {value}"
    set_payment_claim(oid, payer_name=payer_name, transaction_id=txid)
    await update.message.reply_text(
        f"✅ تم تسجيل بيانات الدفع للطلب #{oid}\n{label}\n\n"
        "النظام الآن ينتظر رسالة Orange Cash وسيطابقها تلقائياً."
    )

    n = get_network(order["network"])
    admin_kb = InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ تأكيد يدوي", callback_data=f"admin_paid:{oid}"),
        InlineKeyboardButton("❌ رفض", callback_data=f"admin_reject:{oid}")
    ]])
    admin_text = (
        f"💳 طلب جديد ينتظر التحقق #{oid}\n"
        f"العميل: {order['customer_name']} (@{order['username'] or '-'})\n"
        f"القسم: {n['name'] if n else order['network']}\n"
        f"المنتج: {order['package_name']}\n"
        f"الكمية: {order.get('quantity', 1000)}\n"
        f"الرابط/اليوزر: {order['service_phone']}\n"
        f"المبلغ: {order['amount']} جنيه\n{label}"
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
    if order["status"] in ("paid", "completed"):
        await q.answer("لا يمكن الإلغاء بعد تأكيد الدفع.", show_alert=True)
        return ConversationHandler.END
    set_status(oid, "cancelled")
    await q.edit_message_text(f"تم إلغاء الطلب #{oid}.")
    return ConversationHandler.END


async def admin_action(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if not is_admin(update.effective_user.id):
        await q.answer("غير مسموح.", show_alert=True)
        return
    action, raw = q.data.split(":")
    oid = int(raw)
    order = get_order(oid)
    if not order:
        await q.edit_message_text("الطلب غير موجود.")
        return

    values = dict(order_id=oid, package_name=order["package_name"], service_phone=order["service_phone"], amount=order["amount"])
    if action == "admin_paid":
        set_status(oid, "paid")
        msg = render_template(get_setting("manual_payment_confirmed_message"), **values)
        await context.bot.send_message(order["telegram_chat_id"], msg)
        await q.edit_message_text(f"✅ تم تأكيد الدفع للطلب #{oid}. جاري الطلب من الـ API...")
        
        # Call Wholesale API automatically
        try:
            qty = order.get("quantity", 1000)
            api_result = await process_digital_order(oid, order["package_id"], order["service_phone"], quantity=qty)
            set_status(oid, "completed")
            # Send result to user
            final_msg = f"🎉 تم تنفيذ الطلب #{oid} بنجاح!\nالمنتج: {order['package_name']}\n\n{api_result}"
            await context.bot.send_message(order["telegram_chat_id"], final_msg)
            await q.message.reply_text(f"✅ اكتمل الطلب #{oid} وتم إرسال الكود/الشحن للعميل بنجاح.")
        except Exception as e:
            await q.message.reply_text(f"⚠️ خطأ أثناء الطلب من الـ API للطلب #{oid}:\n{e}\nيمكنك النقر على 'تم التنفيذ' يدوياً لو شحنته.")
            done_kb = InlineKeyboardMarkup([[InlineKeyboardButton("📦 تم التنفيذ يدوياً", callback_data=f"admin_done:{oid}")]])
            await q.message.reply_text("الخيارات اليدوية:", reply_markup=done_kb)

    elif action == "admin_reject":
        set_status(oid, "payment_rejected")
        msg = render_template(get_setting("payment_rejected_message"), **values)
        await context.bot.send_message(order["telegram_chat_id"], msg)
        await q.edit_message_text(f"❌ تم رفض الدفع للطلب #{oid}.")
    elif action == "admin_done":
        set_status(oid, "completed")
        msg = render_template(get_setting("order_completed_message"), **values)
        await context.bot.send_message(order["telegram_chat_id"], msg)
        await q.edit_message_text(f"📦 تم إكمال الطلب #{oid}.")


async def order_status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text("استخدم: /order 123")
        return
    oid = int(context.args[0])
    order = get_order(oid)
    if not order or (order["telegram_user_id"] != update.effective_user.id and not is_admin(update.effective_user.id)):
        await update.message.reply_text("الطلب غير موجود.")
        return
    await update.message.reply_text(
        f"طلب #{oid}\nالحالة: {STATUS_AR.get(order['status'], order['status'])}\n"
        f"المنتج: {order['package_name']}\nالكمية: {order.get('quantity', 1000)}\n"
        f"الرابط: {order['service_phone']}\n"
        f"المبلغ: {order['amount']} جنيه"
    )


# ---------------- ADMIN PANEL ----------------
def admin_home_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📦 إدارة المنتجات", callback_data="adm:packages"), InlineKeyboardButton("📋 الطلبات", callback_data="adm:orders")],
        [InlineKeyboardButton("💰 رقم التحويل", callback_data="adm:wallet"), InlineKeyboardButton("💬 الرسائل", callback_data="adm:messages")],
        [InlineKeyboardButton("✖️ إغلاق", callback_data="adm:close")],
    ])


async def admin_panel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        if update.message:
            await update.message.reply_text("غير مسموح.")
        return ConversationHandler.END
    text = "⚙️ لوحة التحكم\n\nاختار القسم اللي عايز تعدله:"
    if update.message:
        await update.message.reply_text(text, reply_markup=admin_home_keyboard())
    else:
        q = update.callback_query
        await q.answer()
        await q.edit_message_text(text, reply_markup=admin_home_keyboard())
    return ADM_MENU


def admin_networks_keyboard():
    rows = [[InlineKeyboardButton(n["name"], callback_data=f'adm:net:{n["code"]}')] for n in list_networks(False)]
    rows.append([InlineKeyboardButton("⬅️ الرئيسية", callback_data="adm:home")])
    return InlineKeyboardMarkup(rows)


def admin_package_list_keyboard(network):
    rows = []
    for p in list_packages(network, False):
        icon = "✅" if bool(p["active"]) else "⛔"
        rows.append([InlineKeyboardButton(f'{icon} {p["name"]} — {float(p["price"]):g}', callback_data=f'adm:pkg:{p["id"]}')])
    rows.append([InlineKeyboardButton("➕ إضافة باقة", callback_data=f"adm:add:{network}")])
    rows.append([InlineKeyboardButton("⬅️ الشركات", callback_data="adm:packages")])
    return InlineKeyboardMarkup(rows)


def admin_single_package_keyboard(p):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("✏️ تعديل الاسم", callback_data=f'adm:name:{p["id"]}'), InlineKeyboardButton("💵 تعديل السعر", callback_data=f'adm:price:{p["id"]}')],
        [InlineKeyboardButton("⏯ إيقاف/تفعيل", callback_data=f'adm:toggle:{p["id"]}')],
        [InlineKeyboardButton("🗑 حذف", callback_data=f'adm:delete:{p["id"]}')],
        [InlineKeyboardButton("⬅️ رجوع", callback_data=f'adm:net:{p["network"]}')],
    ])


def order_admin_keyboard(order):
    rows = []
    if order["status"] in ("waiting_payment", "awaiting_verification", "payment_rejected"):
        rows.append([InlineKeyboardButton("✅ تأكيد الدفع", callback_data=f"admin_paid:{order['id']}")])
    if order["status"] == "paid":
        rows.append([InlineKeyboardButton("📦 تم تنفيذ الشحن", callback_data=f"admin_done:{order['id']}")])
    if order["status"] not in ("completed", "cancelled"):
        rows.append([InlineKeyboardButton("❌ رفض الدفع", callback_data=f"admin_reject:{order['id']}")])
    rows.append([InlineKeyboardButton("⬅️ الطلبات", callback_data="adm:orders")])
    return InlineKeyboardMarkup(rows)


async def admin_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if not is_admin(update.effective_user.id):
        await q.answer("غير مسموح.", show_alert=True)
        return ConversationHandler.END

    parts = q.data.split(":")
    action = parts[1]

    if action == "home":
        return await admin_panel(update, context)
    if action == "close":
        await q.edit_message_text("تم إغلاق لوحة التحكم. /admin لفتحها مرة أخرى.")
        return ConversationHandler.END
    if action == "packages":
        await q.edit_message_text("📦 اختر الشركة:", reply_markup=admin_networks_keyboard())
        return ADM_MENU
    if action == "net":
        network = parts[2]
        n = get_network(network)
        await q.edit_message_text(f"📦 باقات {n['name'] if n else network}", reply_markup=admin_package_list_keyboard(network))
        return ADM_MENU
    if action == "pkg":
        p = get_package(parts[2])
        if not p:
            await q.edit_message_text("الباقة غير موجودة.", reply_markup=admin_home_keyboard())
            return ADM_MENU
        status = "مفعلة ✅" if bool(p["active"]) else "متوقفة ⛔"
        await q.edit_message_text(
            f"📦 {p['name']}\n💵 السعر: {float(p['price']):g} جنيه\nالحالة: {status}",
            reply_markup=admin_single_package_keyboard(p)
        )
        return ADM_MENU
    if action == "add":
        context.user_data["adm_network"] = parts[2]
        await q.edit_message_text("اكتب اسم الباقة الجديدة:\nمثال: فليكس 70")
        return ADM_ADD_NAME
    if action == "name":
        context.user_data["adm_package_id"] = parts[2]
        await q.edit_message_text("اكتب الاسم الجديد للباقة:")
        return ADM_EDIT_NAME
    if action == "price":
        context.user_data["adm_package_id"] = parts[2]
        await q.edit_message_text("اكتب السعر الجديد بالأرقام فقط. مثال: 125")
        return ADM_EDIT_PRICE
    if action == "toggle":
        pid = parts[2]
        new_value = toggle_package(pid)
        p = get_package(pid)
        await q.edit_message_text(
            "✅ تم تغيير حالة الباقة." if new_value is not None else "الباقة غير موجودة.",
            reply_markup=admin_single_package_keyboard(p) if p else admin_home_keyboard()
        )
        return ADM_MENU
    if action == "delete":
        pid = parts[2]
        p = get_package(pid)
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("🗑 نعم احذف", callback_data=f"adm:deleteyes:{pid}")],
            [InlineKeyboardButton("⬅️ إلغاء", callback_data=f"adm:pkg:{pid}")],
        ])
        await q.edit_message_text(f"متأكد إنك عايز تحذف «{p['name'] if p else pid}»؟", reply_markup=kb)
        return ADM_MENU
    if action == "deleteyes":
        pid = parts[2]
        p = get_package(pid)
        network = p["network"] if p else "vodafone"
        delete_package(pid)
        await q.edit_message_text("✅ تم حذف الباقة.", reply_markup=admin_package_list_keyboard(network))
        return ADM_MENU
    if action == "wallet":
        current = get_setting("wallet_number")
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("✏️ تغيير الرقم", callback_data="adm:walletedit")], [InlineKeyboardButton("⬅️ الرئيسية", callback_data="adm:home")]])
        await q.edit_message_text(f"💰 رقم التحويل الحالي:\n{current}", reply_markup=kb)
        return ADM_MENU
    if action == "walletedit":
        await q.edit_message_text("اكتب رقم المحفظة الجديد (11 رقم):")
        return ADM_EDIT_WALLET
    if action == "messages":
        rows = [[InlineKeyboardButton(label, callback_data=f"adm:msg:{key}")] for key, label in MESSAGE_KEYS.items()]
        rows.append([InlineKeyboardButton("⬅️ الرئيسية", callback_data="adm:home")])
        await q.edit_message_text("💬 اختر الرسالة اللي عايز تعدلها:", reply_markup=InlineKeyboardMarkup(rows))
        return ADM_MENU
    if action == "msg":
        key = parts[2]
        if key not in MESSAGE_KEYS:
            return ADM_MENU
        context.user_data["adm_message_key"] = key
        current = get_setting(key)
        await q.edit_message_text(
            f"{MESSAGE_KEYS[key]}\n\nالنص الحالي:\n\n{current}\n\n"
            "ابعت النص الجديد الآن. تقدر تستخدم المتغيرات:\n"
            "{order_id} {amount} {transaction_id} {package_name} {service_phone}"
        )
        return ADM_EDIT_MESSAGE
    if action == "orders":
        orders = list_orders(12)
        rows = []
        for o in orders:
            rows.append([InlineKeyboardButton(
                f"#{o['id']} • {STATUS_AR.get(o['status'], o['status'])} • {o['amount']:g}ج",
                callback_data=f"adm:order:{o['id']}"
            )])
        rows.append([InlineKeyboardButton("⬅️ الرئيسية", callback_data="adm:home")])
        await q.edit_message_text("📋 آخر الطلبات:", reply_markup=InlineKeyboardMarkup(rows))
        return ADM_MENU
    if action == "order":
        order = get_order(int(parts[2]))
        if not order:
            await q.edit_message_text("الطلب غير موجود.")
            return ADM_MENU
        text = (
            f"🧾 طلب #{order['id']}\n"
            f"الحالة: {STATUS_AR.get(order['status'], order['status'])}\n"
            f"العميل: {order['customer_name']}\n"
            f"الباقة: {order['package_name']}\n"
            f"رقم الشحن: {order['service_phone']}\n"
            f"المبلغ: {order['amount']} جنيه\n"
            f"رقم المعاملة: {order['claimed_transaction_id'] or '-'}"
        )
        await q.edit_message_text(text, reply_markup=order_admin_keyboard(order))
        return ADM_MENU
    return ADM_MENU


async def admin_add_name(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return ConversationHandler.END
    name = update.message.text.strip()
    if len(name) < 2:
        await update.message.reply_text("اكتب اسم أوضح للباقة.")
        return ADM_ADD_NAME
    context.user_data["adm_new_name"] = name
    await update.message.reply_text("اكتب الـ Service ID بتاع الخدمة دي في موقع Fast70 (أرقام فقط):")
    return ADM_ADD_ID

async def admin_add_id(update: Update, context: ContextTypes.DEFAULT_TYPE):
    service_id = update.message.text.strip()
    context.user_data["adm_new_id"] = service_id
    await update.message.reply_text("تمام. اكتب سعر البيع للعميل في البوت بالأرقام فقط. مثال: 95")
    return ADM_ADD_PRICE


async def admin_add_price(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        price = float(update.message.text.strip().replace(",", "."))
        if price <= 0:
            raise ValueError
    except ValueError:
        await update.message.reply_text("السعر غير صحيح. اكتب رقم فقط مثل 95 أو 95.5")
        return ADM_ADD_PRICE
    network = context.user_data["adm_network"]
    service_id = context.user_data.get("adm_new_id")
    pid = add_package(network, context.user_data["adm_new_name"], price, service_id=service_id)
    await update.message.reply_text("✅ تمت إضافة الباقة.", reply_markup=admin_package_list_keyboard(network))
    return ADM_MENU


async def admin_edit_name(update: Update, context: ContextTypes.DEFAULT_TYPE):
    name = update.message.text.strip()
    pid = context.user_data["adm_package_id"]
    update_package_name(pid, name)
    p = get_package(pid)
    await update.message.reply_text("✅ تم تعديل الاسم.", reply_markup=admin_single_package_keyboard(p))
    return ADM_MENU


async def admin_edit_price(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        price = float(update.message.text.strip().replace(",", "."))
        if price <= 0:
            raise ValueError
    except ValueError:
        await update.message.reply_text("السعر غير صحيح. اكتب رقم فقط.")
        return ADM_EDIT_PRICE
    pid = context.user_data["adm_package_id"]
    update_package_price(pid, price)
    p = get_package(pid)
    await update.message.reply_text("✅ تم تعديل السعر.", reply_markup=admin_single_package_keyboard(p))
    return ADM_MENU


async def admin_edit_wallet(update: Update, context: ContextTypes.DEFAULT_TYPE):
    phone = normalize_phone(update.message.text)
    if not phone:
        await update.message.reply_text("الرقم غير صحيح. ابعته 11 رقم ويبدأ بـ 01.")
        return ADM_EDIT_WALLET
    set_setting("wallet_number", phone)
    await update.message.reply_text(f"✅ تم تغيير رقم التحويل إلى:\n{phone}", reply_markup=admin_home_keyboard())
    return ADM_MENU


async def admin_edit_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    key = context.user_data.get("adm_message_key")
    text = update.message.text
    if key not in MESSAGE_KEYS:
        return ADM_MENU
    set_setting(key, text)
    await update.message.reply_text("✅ تم حفظ الرسالة الجديدة.", reply_markup=admin_home_keyboard())
    return ADM_MENU


async def sync_services(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    
    api_key = os.getenv("FAST70_API_KEY", "")
    if not api_key:
        await update.message.reply_text("❌ مفتاح FAST70_API_KEY غير موجود في إعدادات Render.")
        return

    msg = await update.message.reply_text("جاري جلب الخدمات من Fast70... ⏳")
    try:
        async with httpx.AsyncClient() as client:
            res = await client.post("https://fast70.com/api/v2", data={"key": api_key, "action": "services"}, timeout=20.0)
            services = res.json()
            if isinstance(services, dict) and "error" in services:
                await msg.edit_text(f"❌ خطأ من الموقع: {services['error']}")
                return
            
            categories = {}
            for s in services:
                c = s.get("category", "أخرى")
                if c not in categories:
                    categories[c] = []
                categories[c].append(s)
            
            context.bot_data["fast70_cats"] = categories
            
            cat_list = list(categories.keys())[:90]
            rows = []
            for i, c in enumerate(cat_list):
                rows.append([InlineKeyboardButton(f"📁 {c[:35]} ({len(categories[c])})", callback_data=f"sysync:{i}")])
                
            await msg.edit_text("✅ تم الجلب بنجاح!\n\n👇 اختر القسم اللي عايز تضيف كل خدماته في البوت دفعة واحدة:", reply_markup=InlineKeyboardMarkup(rows))
    except Exception as e:
        await msg.edit_text(f"❌ حدث خطأ أثناء الاتصال: {e}")

async def sync_callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if not is_admin(update.effective_user.id):
        return
    parts = q.data.split(":")
    idx = int(parts[1])
    categories = context.bot_data.get("fast70_cats", {})
    cat_list = list(categories.keys())[:90]
    
    if idx >= len(cat_list):
        await q.edit_message_text("❌ انتهت الجلسة. جرب /sync من جديد.")
        return
        
    cat_name = cat_list[idx]
    items = categories[cat_name]
    
    net_code = "f7_" + hashlib.md5(cat_name.encode()).hexdigest()[:6]
    
    with connect() as con:
        if IS_POSTGRES:
            con.execute("INSERT INTO networks(code,name,active,sort_order) VALUES (%s,%s,TRUE,100) ON CONFLICT (code) DO NOTHING", (net_code, cat_name))
        else:
            con.execute("INSERT OR IGNORE INTO networks(code,name,active,sort_order) VALUES (?,?,1,100)", (net_code, cat_name))
            
    added = 0
    for item in items:
        s_id = item["service"]
        s_name = item["name"]
        s_rate = float(item["rate"])
        s_desc = str(item.get("desc", ""))
        s_min = int(item.get("min", 1))
        s_max = int(item.get("max", 100000))
        
        # We put a default price: If rate is in USD, multiply by 50 to EGP and add margin.
        # We just multiply by 75 to be safe (USD -> EGP + 50% margin). 
        # The user can edit the price easily later.
        price = round(s_rate * 75.0, 2)
        if price < 5: price = 5.0
        
        add_package(net_code, s_name, price, service_id=s_id, description=s_desc, min_qty=s_min, max_qty=s_max)
        added += 1
        
    await q.edit_message_text(f"✅ مبروك!\nتم إنشاء قسم «{cat_name}» بنجاح وإضافة {added} خدمة بداخله.\n\n⚠️ أسعار البيع تم حسابها افتراضياً (سعر الموقع × 75 للتحويل لجنيه مع هامش ربح). برجاء الدخول لـ /admin وتعديل الأسعار حسب رغبتك.")

async def reset_catalog_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    clear_catalog()
    await update.message.reply_text("✅ تم مسح جميع الأقسام والخدمات القديمة من البوت بنجاح! البوت الآن فارغ تماماً وتقدر تستخدم /sync لإضافة الجديد.")


def create_application():
    init_db()
    app = Application.builder().token(BOT_TOKEN).build()

    user_conv = ConversationHandler(
        entry_points=[CommandHandler("start", start)],
        states={
            SELECT_NETWORK:[CallbackQueryHandler(select_network, pattern=r"^net:")],
            SELECT_PACKAGE:[
                CallbackQueryHandler(select_package, pattern=r"^pkg:"),
                CallbackQueryHandler(start, pattern=r"^back:networks$"),
                CallbackQueryHandler(paid_click, pattern=r"^paid_click:"),
                CallbackQueryHandler(cancel_order, pattern=r"^cancel:"),
            ],
            ENTER_QUANTITY:[MessageHandler(filters.TEXT & ~filters.COMMAND, enter_quantity)],
            ENTER_SERVICE_PHONE:[MessageHandler(filters.TEXT & ~filters.COMMAND, service_phone)],
            ENTER_PAYMENT_REFERENCE:[MessageHandler(filters.TEXT & ~filters.COMMAND, payment_reference)],
        },
        fallbacks=[CommandHandler("start", start)], allow_reentry=True,
    )

    admin_conv = ConversationHandler(
        entry_points=[CommandHandler("admin", admin_panel)],
        states={
            ADM_MENU:[CallbackQueryHandler(admin_callback, pattern=r"^adm:")],
            ADM_ADD_NAME:[MessageHandler(filters.TEXT & ~filters.COMMAND, admin_add_name)],
            ADM_ADD_ID:[MessageHandler(filters.TEXT & ~filters.COMMAND, admin_add_id)],
            ADM_ADD_PRICE:[MessageHandler(filters.TEXT & ~filters.COMMAND, admin_add_price)],
            ADM_EDIT_NAME:[MessageHandler(filters.TEXT & ~filters.COMMAND, admin_edit_name)],
            ADM_EDIT_PRICE:[MessageHandler(filters.TEXT & ~filters.COMMAND, admin_edit_price)],
            ADM_EDIT_WALLET:[MessageHandler(filters.TEXT & ~filters.COMMAND, admin_edit_wallet)],
            ADM_EDIT_MESSAGE:[MessageHandler(filters.TEXT & ~filters.COMMAND, admin_edit_message)],
        },
        fallbacks=[CommandHandler("admin", admin_panel)], allow_reentry=True,
    )

    app.add_handler(admin_conv)
    app.add_handler(user_conv)
    app.add_handler(CommandHandler("order", order_status))
    app.add_handler(CommandHandler("sync", sync_services))
    app.add_handler(CommandHandler("reset_catalog", reset_catalog_command))
    app.add_handler(CallbackQueryHandler(admin_action, pattern=r"^admin_(paid|reject|done):"))
    app.add_handler(CallbackQueryHandler(sync_callback_handler, pattern=r"^sysync:"))
    return app


def main():
    app = create_application()
    print("Bot is running in local polling mode...")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
