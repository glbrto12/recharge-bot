# نشر البوت + Orange Cash API على HTTPS

هذه النسخة تجمع Telegram Bot وOrange Cash API في Web Service واحدة.

## المسارات

- `/health` اختبار أن السيرفر يعمل.
- `/telegram` Telegram webhook.
- `/sms/raw` يستقبل Orange Cash SMS من تطبيق Android.

## قبل النشر

أنشئ Bot Token من BotFather.

تحتاج القيم التالية:

- `BOT_TOKEN`
- `ADMIN_IDS`
- `PAYMENT_WALLET_NUMBER`
- `SMS_API_SECRET`
- `TELEGRAM_WEBHOOK_SECRET`
- `PUBLIC_BASE_URL`
- `DB_PATH`

لا تستخدم نفس Secret للـSMS والـTelegram.

## النشر على Render

### الطريقة الأسهل

1. ارفع هذا المجلد إلى GitHub repository خاص بك.
2. في Render اختر New > Web Service.
3. اربط الـrepository.
4. اختر Docker.
5. Health check: `/health`
6. ضع Environment Variables.

بعد إنشاء الخدمة سيظهر رابط مثل:

`https://YOUR-SERVICE.onrender.com`

ضع هذا الرابط في:

`PUBLIC_BASE_URL`

ثم اعمل Deploy جديد.

### القيم

مثال:

```text
BOT_TOKEN=123456:ABC...
ADMIN_IDS=123456789
PAYMENT_WALLET_NUMBER=01XXXXXXXXX
SMS_API_SECRET=generate-a-long-random-secret
TELEGRAM_WEBHOOK_SECRET=another_random_secret
PUBLIC_BASE_URL=https://YOUR-SERVICE.onrender.com
DB_PATH=/tmp/orders.db
```

## مهم جداً عن قاعدة البيانات

Render filesystem العادي مؤقت.

`DB_PATH=/tmp/orders.db` مناسب فقط لأول تجربة End-to-End.

في الاستخدام الحقيقي لديك خياران:

1. Render paid Web Service + Persistent Disk:
   - Mount path: `/var/data`
   - `DB_PATH=/var/data/orders.db`

2. تحويل قاعدة البيانات إلى PostgreSQL، وهو الأفضل عند زيادة الطلبات.

## بعد النشر

افتح في المتصفح:

`https://YOUR-SERVICE.onrender.com/health`

المفروض:

```json
{"ok":true}
```

ثم افتح تطبيق Android واكتب:

```text
https://YOUR-SERVICE.onrender.com
```

في خانة رابط السيرفر.

لا تضف `/sms/raw` لأن التطبيق يضيفها.

اكتب نفس `SMS_API_SECRET` واضغط Test Connection.

## اختبار Telegram

بمجرد تشغيل الخدمة، `unified_server.py` ينفذ `setWebhook` تلقائياً إلى:

`PUBLIC_BASE_URL/telegram`

ثم ابعت `/start` للبوت.

## اختبار Orange Cash

1. أنشئ Order من Telegram.
2. نفّذ تحويل تجريبي صغير.
3. أدخل Transaction ID في البوت.
4. SMS تصل إلى موبايل Orange Cash.
5. Android Bridge يرسلها إلى `/sms/raw`.
6. السيرفر يستخرج المبلغ والاسم وTransaction ID.
7. لو التطابق واحد وواضح، Order يتحول إلى Paid.
8. العميل والـAdmin يستلمان إشعار Telegram.

## تشغيل محلي

استخدم polling القديم:

```bash
python bot.py
```

ولتشغيل Webhook/FastAPI محلياً تحتاج public HTTPS URL يوجه إلى جهازك ثم:

```bash
uvicorn unified_server:app --host 0.0.0.0 --port 8000
```

واضبط `PUBLIC_BASE_URL` على عنوان HTTPS العام.

## أمان

- لا ترفع ملف `.env` إلى GitHub.
- لا ترسل Bot Token أو API Secret لأي شخص.
- التطبيق لا يحتاج PIN أو OTP للمحفظة.
- لا تعتمد على اسم المُحوّل فقط إذا يوجد أكثر من Order بنفس الاسم والمبلغ.
- Transaction ID هو وسيلة المطابقة الأساسية.
