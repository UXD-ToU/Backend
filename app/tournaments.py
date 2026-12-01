"""Link-accessible gift tournaments and their first completed result."""

import base64
import binascii
import json
import os
import re
import secrets
import sqlite3
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, ValidationError, field_validator
from starlette.concurrency import run_in_threadpool

router = APIRouter(prefix="/api/v1/tournaments")

MAX_CANDIDATES = 16
MAX_BODY = 4_000_000
DATA_IMAGE = re.compile(r"data:image/(?:jpeg|png|webp);base64,([A-Za-z0-9+/]+={0,2})")


class Candidate(BaseModel):
    id: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=300)
    image: str = Field(default="", max_length=230_000)
    price: str = Field(default="", pattern=r"^[0-9]{0,16}$")

    @field_validator("image")
    @classmethod
    def validate_image(cls, image: str) -> str:
        if not image:
            return image
        if data := DATA_IMAGE.fullmatch(image):
            try:
                base64.b64decode(data[1], validate=True)
            except binascii.Error as exc:
                raise ValueError("invalid inline image") from exc
            return image

        parts = urlsplit(image)
        if (len(image) > 4096 or parts.scheme not in {"http", "https"} or not parts.hostname
                or parts.username or parts.password or any(c.isspace() for c in image)):
            raise ValueError("invalid image URL")
        return image


class CreateTournament(BaseModel):
    candidates: list[Candidate] = Field(min_length=2, max_length=MAX_CANDIDATES)

    @field_validator("candidates")
    @classmethod
    def unique_candidates(cls, candidates: list[Candidate]) -> list[Candidate]:
        if len({candidate.id for candidate in candidates}) != len(candidates):
            raise ValueError("duplicate candidates")
        return candidates


class FinishTournament(BaseModel):
    choices: list[str] = Field(min_length=1, max_length=MAX_CANDIDATES - 1)


async def read_json(request: Request, model: type[BaseModel], limit: int):
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > limit:
            raise HTTPException(413, "공유할 사진의 크기가 너무 커요.")
        data.extend(chunk)
    try:
        return model.model_validate_json(data)
    except ValidationError as exc:
        raise HTTPException(422, "토너먼트 선물 후보와 선택을 확인해 주세요.") from exc


def connect() -> sqlite3.Connection:
    path = Path(os.getenv("TOU_TOURNAMENT_DB", "data/tournaments.sqlite3"))
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10)
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS tournaments (
            id TEXT PRIMARY KEY,
            candidates TEXT NOT NULL,
            winner_id TEXT
        )""")
    return db


def load_tournament(db: sqlite3.Connection, tournament_id: str):
    row = db.execute("SELECT candidates, winner_id FROM tournaments WHERE id = ?", (tournament_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "토너먼트 링크를 찾을 수 없어요.")
    return json.loads(row[0]), row[1]


def create_tournament(payload: CreateTournament):
    tournament_id = secrets.token_urlsafe(24)
    candidates = [candidate.model_dump() for candidate in payload.candidates]
    with closing(connect()) as db, db:
        db.execute("INSERT INTO tournaments (id, candidates) VALUES (?, ?)", (tournament_id, json.dumps(candidates)))
    return {"id": tournament_id, "candidates": candidates, "winnerId": None}


def bracket_winner(candidates: list[str], choices: list[str]) -> str:
    if len(choices) != len(candidates) - 1:
        raise HTTPException(422, "모든 대결의 선물을 선택해 주세요.")
    remaining = iter(choices)
    while len(candidates) > 1:
        winners = []
        for i in range(0, len(candidates) - 1, 2):
            picked = next(remaining)
            if picked not in candidates[i:i + 2]:
                raise HTTPException(422, "현재 대결에 포함된 선물을 선택해 주세요.")
            winners.append(picked)
        if len(candidates) % 2:
            winners.append(candidates[-1])
        candidates = winners
    return candidates[0]


@router.post("", status_code=201)
async def create(request: Request):
    payload = await read_json(request, CreateTournament, MAX_BODY)
    return await run_in_threadpool(create_tournament, payload)


@router.get("/{tournament_id}")
def get(tournament_id: str):
    with closing(connect()) as db:
        candidates, winner = load_tournament(db, tournament_id)
    return {"id": tournament_id, "candidates": candidates, "winnerId": winner}


@router.get("/{tournament_id}/status")
def status(tournament_id: str):
    with closing(connect()) as db:
        row = db.execute("SELECT winner_id FROM tournaments WHERE id = ?", (tournament_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "토너먼트 링크를 찾을 수 없어요.")
    return {"winnerId": row[0]}


def finish_tournament(tournament_id: str, payload: FinishTournament):
    with closing(connect()) as db, db:
        candidates, _ = load_tournament(db, tournament_id)
        winner = bracket_winner([candidate["id"] for candidate in candidates], payload.choices)
        db.execute(
            "UPDATE tournaments SET winner_id = ? WHERE id = ? AND winner_id IS NULL",
            (winner, tournament_id),
        )
        first_winner = db.execute("SELECT winner_id FROM tournaments WHERE id = ?", (tournament_id,)).fetchone()[0]
    return {"winnerId": winner, "firstWinnerId": first_winner}


@router.post("/{tournament_id}/finish")
async def finish(tournament_id: str, request: Request):
    payload = await read_json(request, FinishTournament, 8000)
    return await run_in_threadpool(finish_tournament, tournament_id, payload)
