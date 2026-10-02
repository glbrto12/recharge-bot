# بوت شحن الباقات V2 — دعم Orange Cash SMS عربي/إنجليزي

## الجديد

تمت إضافة Parser لرسائل Orange Cash بالشكلين اللذين تم تزويدنا بهما:

### English
يستخرج:
- المبلغ
- اسم المُحوِّل
- Transaction ID

### عربي
يستخرج:
- المبلغ
- اسم المُحوِّل
- رقم المعاملة

## نقطة مهمة

رسالة Orange Cash التي تصل للمستلم لا تعرض رقم موبايل المُحوِّل.
لذلك المطابقة التلقائية أصبحت بالترتيب:

1. `Transaction ID + amount` — الأقوى والأفضل.
2. `Sender name + amount` — فقط إذا وجد Order واحد مطابق بدون تعارض.
3. إذا كان هناك أكثر من تطابق، لا يتم اعتماد الدفع آلياً.

## رحلة العميل

1. يختار الشركة.
2. يختار الباقة.
3. يدخل رقم الشحن.
4. يحوّل للمحفظة.
5. يضغط "تم التحويل".
6. يرسل:
   - Transaction ID، أو
   - اسم المُحوِّل كما يظهر في Orange Cash.
7. تطبيق Android الخاص بالخط يرسل نص SMS إلى `/sms/raw`.
8. السيرفر يحلل الرسالة ويؤكد الطلب عند وجود تطابق موثوق.

## التشغيل

أنشئ `.env` من `.env.example` ثم:

```bash
pip install -r requirements.txt
python bot.py
```

وفي نافذة ثانية:

```bash
uvicorn sms_api:app --host 0.0.0.0 --port 8000
```

## اختبار الـ Parser

```bash
python test_parser.py
```

المفروض يظهر:

`All parser tests passed.`

## شكل الطلب من تطبيق Android

```json
{
  "sms_sender": "Orange",
  "raw_message": "نص رسالة Orange Cash بالكامل",
  "received_at": "2026-10-02T04:10:00+03:00"
}
```

Endpoint:

`POST /sms/raw`

Header:

`X-API-Secret: قيمة SMS_API_SECRET`

## قبل الاستخدام الحقيقي

- اختبر أولاً بتحويلات صغيرة.
- لا تعتمد على اسم المُحوِّل وحده عندما يوجد أكثر من Order بنفس المبلغ.
- الأفضل أن يرسل العميل Transaction ID.
- لا تحفظ PIN أو OTP للمحفظة داخل البوت أو التطبيق.
