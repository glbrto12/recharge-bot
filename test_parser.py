from orange_cash_parser import parse_orange_cash_sms

english = """You received money transfer with amount EGP 300.00 from Mohamed A Saleh Your new balance is EGP 305.22. Transaction ID: 25000198142480.
To use Orange Cash services easily visit 
https://myo.orange.eg/OCDB-New
Or dial #7115#
For support call 7770"""

arabic = """تم استلام عملية تحويل أموال بمبلغ 300.00 جنيه من Mohamed S Ibrahim Bendary، رصيدك الحالي 1162.80 جنيه. رقم المعاملة 25000144590829
استخدم خدمات اورنچ كاش بسهولة من خلال
https://myo.orange.eg/OCDB-New
او اطلب #7115#
ولأى استفسار كلم 7770"""

for label, sms in [("EN", english), ("AR", arabic)]:
    p = parse_orange_cash_sms(sms)
    print(label, p)
    assert p is not None
    assert p.amount == 300.0
    assert p.transaction_id in ("25000198142480","25000144590829")

print("All parser tests passed.")
