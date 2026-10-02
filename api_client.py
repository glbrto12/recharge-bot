import asyncio
import logging

logger = logging.getLogger(__name__)

async def process_digital_order(order_id: int, product_id: str, player_id: str) -> str:
    """
    Simulates calling a wholesale API (like LikeCard or Midasbuy).
    Returns the digital code or a success message.
    """
    logger.info(f"Processing order {order_id} via Wholesale API. Product: {product_id}, Player/Account ID: {player_id}")
    
    # Simulate network delay
    await asyncio.sleep(2)
    
    # In a real scenario, you would make an HTTP request here:
    # response = httpx.post("https://api.wholesale-provider.com/v1/orders", json={...})
    # data = response.json()
    
    if "psn" in product_id or "netflix" in product_id:
        # Returning a fake digital code
        return f"Code: XXXX-YYYY-ZZZZ-1234\n(هذا كود تجريبي لطلب {order_id})"
    else:
        # Returning a success message for direct top-up (e.g., PUBG UC)
        return f"تم الشحن بنجاح لحساب الـ ID: {player_id}"
