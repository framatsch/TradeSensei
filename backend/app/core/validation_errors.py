# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License

"""Request-validation error handling that keeps submitted secrets out of 422 responses."""

from typing import Any

from fastapi import Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.core.constants import SCHWAB_TOKEN_SERVICE_API_KEY_KEY, SNAPTRADE_CONSUMER_KEY_KEY

SECRET_INPUT_KEYS = frozenset({SCHWAB_TOKEN_SERVICE_API_KEY_KEY, "schwab_app_secret", "ibkr_flex_token", SNAPTRADE_CONSUMER_KEY_KEY})
"""Lowercase property keys whose values are never echoed in a validation error."""

REDACTED_INPUT = "[REDACTED]"
"""Replacement for a secret value echoed in the ``input`` of a validation error."""


def _redact(value: Any) -> Any:  # noqa: ANN401  # walks arbitrary JSON-like request input
    """Return ``value`` with every credential secret replaced, recursively."""
    if isinstance(value, dict):
        return {key: (REDACTED_INPUT if str(key).lower() in SECRET_INPUT_KEYS else _redact(item)) for key, item in value.items()}
    if isinstance(value, list):
        return [_redact(item) for item in value]
    return value


async def validation_exception_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    """Answer a validation error like FastAPI's default, without echoing credential secrets.

    Only the ``input`` echo of a secret property (token-service API key, Schwab app secret, IBKR Flex token, SnapTrade consumer key) is replaced; the error
    locations, types and messages are unchanged.
    """
    del request
    errors = []
    for error in exc.errors():
        redacted = dict(error)
        if "input" in redacted:
            location = redacted.get("loc") or ()
            redacted["input"] = REDACTED_INPUT if location and str(location[-1]).lower() in SECRET_INPUT_KEYS else _redact(redacted["input"])
        errors.append(redacted)
    return JSONResponse(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, content={"detail": jsonable_encoder(errors)})
