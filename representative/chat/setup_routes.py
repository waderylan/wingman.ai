"""The owner app's setup routes: the draft the owner reviews, the one Save, the local preview, and what is still missing."""

import httpx
import pydantic_ai.exceptions
from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from representative.agent.setup import Locked, Setup
from representative.models.client import ModelError
from representative.tools import preferences


class Answer(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class ItemEdit(BaseModel):
    summary: str | None = Field(default=None, max_length=200)
    days: list[str] | None = Field(default=None, max_length=7)
    start_time: str | None = Field(default=None, max_length=8)
    end_time: str | None = Field(default=None, max_length=8)
    until: str | None = Field(default=None, max_length=10)
    text: str | None = Field(default=None, max_length=2000)
    scope: str | None = Field(default=None, max_length=1000)
    title: str | None = Field(default=None, max_length=200)
    content: str | None = Field(default=None, max_length=20_000)


def add_setup_routes(app: FastAPI, owner, setup: Setup, coordinator):
    """`owner` checks the session and its CSRF token, as for every other owner route."""

    async def changed(action):
        try:
            await action
        except KeyError:
            raise HTTPException(404, "no such step or item")
        except Locked:
            raise HTTPException(409, "This item is already saved")
        except (ValueError, preferences.PreferenceError) as exc:
            raise HTTPException(422, str(exc))
        return await setup.view()

    @app.get("/api/setup")
    async def view(request: Request):
        owner(request)
        return await setup.view()

    @app.get("/api/setup/status")
    async def status(request: Request):
        owner(request)
        try:
            has_friends = bool((await coordinator.friends())["friends"])
        except httpx.HTTPError:
            has_friends = None
        return {"missing": await setup.missing(has_friends)}

    @app.post("/api/setup/steps/{step}/answer")
    async def answer(step: str, body: Answer, request: Request):
        owner(request)
        try:
            return await changed(setup.answer(step, body.text))
        except (TimeoutError, ModelError, pydantic_ai.exceptions.AgentRunError):
            raise HTTPException(503, "Could not read that answer. Try again.")

    @app.post("/api/setup/steps/{step}/skip")
    async def skip(step: str, request: Request):
        owner(request)
        return await changed(setup.skip(step))

    @app.put("/api/setup/items/{item_id}")
    async def edit(item_id: str, body: ItemEdit, request: Request):
        owner(request)
        return await changed(setup.edit(item_id, body.model_dump(exclude_unset=True)))

    @app.delete("/api/setup/items/{item_id}")
    async def remove(item_id: str, request: Request):
        owner(request)
        return await changed(setup.remove(item_id))

    @app.post("/api/setup/save")
    async def save(request: Request):
        owner(request)
        return await changed(setup.save())

    @app.get("/api/setup/preview")
    async def preview(request: Request):
        owner(request)
        return {"examples": await setup.preview()}
