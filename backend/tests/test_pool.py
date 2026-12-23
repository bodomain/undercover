import asyncio

import httpx
from anyio.to_thread import current_default_thread_limiter

from backend.database import POOL_SIZE
from backend.main import app


def test_database_waiters_leave_threads_available_for_active_requests():
    async def burst():
        async with app.router.lifespan_context(app):
            limiter = current_default_thread_limiter()
            previous = limiter.total_tokens
            limiter.total_tokens = POOL_SIZE
            try:
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url="http://test"
                ) as client:
                    requests = (client.get("/api/claims") for _ in range(50))
                    responses = await asyncio.wait_for(asyncio.gather(*requests), 10)
                    assert all(response.status_code == 200 for response in responses)
            finally:
                limiter.total_tokens = previous
                del app.state.database_slots

    asyncio.run(burst())
