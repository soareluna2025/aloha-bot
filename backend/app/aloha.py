from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class TeamRef(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    source_team_id: Optional[str] = Field(default=None, max_length=120)
    logo_url: Optional[str] = Field(default=None, max_length=2048)


class Score(BaseModel):
    home: Optional[int] = Field(default=None, ge=0, le=99)
    away: Optional[int] = Field(default=None, ge=0, le=99)


class CardCounts(BaseModel):
    home: Optional[int] = Field(default=None, ge=0, le=20)
    away: Optional[int] = Field(default=None, ge=0, le=20)


class GoalEvent(BaseModel):
    team: Optional[str] = Field(default=None, max_length=120)
    player_name: Optional[str] = Field(default=None, max_length=120)
    minute: Optional[int] = Field(default=None, ge=0, le=150)
    added_time: Optional[int] = Field(default=None, ge=0, le=30)
    occurred_at_utc: Optional[datetime] = None


class AlohaMatch(BaseModel):
    source_match_id: str = Field(min_length=1, max_length=160)
    selection_order: int = Field(ge=1, le=10000)
    competition: str = Field(min_length=1, max_length=160)
    competition_id: Optional[str] = Field(default=None, max_length=120)
    home: TeamRef
    away: TeamRef
    kickoff_utc: datetime
    status: str = Field(min_length=1, max_length=40)
    elapsed_minute: Optional[int] = Field(default=None, ge=0, le=150)
    added_time: Optional[int] = Field(default=None, ge=0, le=30)
    score: Score
    red_cards: CardCounts
    yellow_cards: Optional[CardCounts] = None
    goal_events: list[GoalEvent] = Field(default_factory=list)
    updated_at_utc: datetime


class AlohaMatchBatch(BaseModel):
    schema_version: str = Field(pattern=r"^1\.0$")
    batch_id: str = Field(min_length=1, max_length=160)
    generated_at_utc: datetime
    matches: list[AlohaMatch] = Field(max_length=100)
