import asyncio
import logging
import httpx
import os

logger = logging.getLogger(__name__)

FAST70_API_KEY = os.getenv("FAST70_API_KEY", "")

async def process_digital_order(order_id: int, product_id: str, player_id: str) -> str:
    """
    Calls Fast70.com API to process the order.
    product_id MUST be the exact Service ID from Fast70 (e.g. 1234).
    player_id is the Player ID / Link sent to the API.
    """
    logger.info(f"Processing order {order_id} via Fast70. Service: {product_id}, Link: {player_id}")
    
    if not FAST70_API_KEY:
        logger.warning("FAST70_API_KEY is not set!")
        return f"تم قبول الطلب (لم يتم الشحن التلقائي بسبب غياب مفتاح API). الأيدي: {player_id}"

    api_url = "https://fast70.com/api/v2"
    payload = {
        "key": FAST70_API_KEY,
        "action": "add",
        "service": product_id,
        "link": player_id,
        "quantity": 1  # Often digital products on SMM panels have quantity=1, or it could vary based on the service
    }

    try:
        async with httpx.AsyncClient() as client:
            response = await client.post(api_url, data=payload, timeout=15.0)
            data = response.json()
            
            if "error" in data:
                logger.error(f"Fast70 API Error: {data['error']}")
                return f"حدث خطأ أثناء الشحن: {data['error']}\nالدعم الفني هيراجع الطلب يدوياً."
            
            if "order" in data:
                fast70_order_id = data["order"]
                return f"تم الشحن بنجاح! 🎉\nرقم العملية: {fast70_order_id}\nحساب: {player_id}"
            
            return f"استجابة غير متوقعة من السيرفر: {data}"

    except Exception as e:
        logger.error(f"Error calling Fast70 API: {e}")
        return "حدث خطأ في الاتصال بسيرفر الشحن. سيتم التنفيذ يدوياً."
