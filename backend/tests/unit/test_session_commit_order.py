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
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

"""The request session must be committed before the client gets the response."""

from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute
from starlette.types import Message

from app.core import database
from app.core.database import SessionDep, get_session
from app.main import app as real_app


async def test_session_is_committed_before_the_response_starts(monkeypatch: pytest.MonkeyPatch) -> None:
    events: list[str] = []
    session = AsyncMock()
    session.commit.side_effect = lambda: events.append("commit")
    factory = MagicMock()
    factory.return_value.__aenter__ = AsyncMock(return_value=session)
    factory.return_value.__aexit__ = AsyncMock(return_value=False)
    monkeypatch.setattr(database, "async_session_factory", factory)

    app = FastAPI()

    @app.post("/things")
    async def create_thing(session: SessionDep) -> dict[str, bool]:
        events.append("handler")
        return {"ok": True}

    async def receive() -> Message:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: Message) -> None:
        events.append(message["type"])

    await app(
        {"type": "http", "method": "POST", "path": "/things", "query_string": b"", "headers": []},
        receive,
        send,
    )

    assert events == ["handler", "commit", "http.response.start", "http.response.body"]


def _walk(dependant: Dependant) -> Iterator[Dependant]:
    yield dependant
    for child in dependant.dependencies:
        yield from _walk(child)


def test_every_route_uses_the_early_committing_session() -> None:
    sessions = [
        (route.path, dependency.scope)
        for route in real_app.routes
        if isinstance(route, APIRoute)
        for dependency in _walk(route.dependant)
        if dependency.call is get_session
    ]

    assert sessions
    assert [path for path, scope in sessions if scope != "function"] == []
