"""FastAPI route/request subclass that preserves exact JSON decimal precision."""

from collections.abc import Callable, Coroutine
from decimal import Decimal
import json
from typing import Any

from fastapi import Request, Response
from fastapi.routing import APIRoute


class ExactDecimalRequest(Request):
    """Parse JSON floating-point literals directly as Decimal to prevent IEEE-754 rounding."""

    async def json(self) -> Any:
        if not hasattr(self, "_json"):
            body = await self.body()
            self._json = json.loads(body, parse_float=Decimal)
        return self._json


class ExactDecimalAPIRoute(APIRoute):
    """APIRoute wrapper using ExactDecimalRequest for monetary precision endpoints."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        original_route_handler = super().get_route_handler()

        async def custom_route_handler(request: Request) -> Response:
            exact_request = ExactDecimalRequest(request.scope, request.receive)
            return await original_route_handler(exact_request)

        return custom_route_handler
