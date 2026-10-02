# تحديث V5 — لوحة تحكم من Telegram + تخزين PostgreSQL

## بعد رفع التحديث

انتظر Render حتى تصبح الخدمة Live، ثم افتح البوت وابعت:

`/admin`

ستظهر لوحة التحكم فقط للحسابات الموجودة في `ADMIN_IDS`.

## لكي تكون التعديلات دائمة على Render

الخدمة الحالية على Free Web Service لا تحتفظ بملف SQLite المحلي بعد إعادة التشغيل.
النسخة V5 تدعم PostgreSQL تلقائياً عن طريق Environment Variable اسمه:

`DATABASE_URL`

### إنشاء قاعدة PostgreSQL على Render

1. من Render Dashboard اضغط `New`.
2. اختر `Postgres`.
3. اختر Free للاختبار إذا كان متاحاً.
4. أنشئ قاعدة باسم مثل `recharge-bot-db`.
5. بعد أن تصبح Available افتح صفحة القاعدة.
6. انسخ `Internal Database URL`.
7. افتح Web Service الخاصة بالبوت > `Environment`.
8. أضف Key جديد:
   `DATABASE_URL`
9. ضع Internal Database URL كـ Value.
10. Save / Deploy.

بعدها الباقات والأسعار ورقم المحفظة والرسائل والطلبات ستُحفظ في PostgreSQL.

ملاحظة: قاعدة Render Postgres المجانية مخصصة للاختبار وتنتهي بعد مدة حسب خطة Render الحالية. للاستخدام التجاري المستمر استخدم خطة قاعدة بيانات دائمة.
