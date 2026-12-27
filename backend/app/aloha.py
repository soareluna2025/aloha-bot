from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator


class AlohaSource(BaseModel):
    model_config = ConfigDict(extra="allow")

    provider: str = Field(min_length=1, max_length=80)
    fixture_id: int = Field(gt=0)


class Competition(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: Optional[int | str] = None
    name: Optional[str] = Field(default=None, max_length=160)
    country: Optional[str] = Field(default=None, max_length=120)


class TeamRef(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: Optional[int | str] = None
    name: str = Field(min_length=1, max_length=120)
    logo: Optional[str] = Field(default=None, max_length=2048)
    country: Optional[str] = Field(default=None, max_length=120)
    country_code: Optional[str] = Field(default=None, min_length=2, max_length=2)


class Pick(BaseModel):
    model_config = ConfigDict(extra="allow")

    market: Optional[str] = Field(default=None, max_length=120)
    # AlohaScan's p_cal scale is passed through unchanged; do not assume 0..1 or percent.
    probability: Optional[float] = None


class Score(BaseModel):
    model_config = ConfigDict(extra="allow")

    home: Optional[int] = Field(default=None, ge=0, le=99)
    away: Optional[int] = Field(default=None, ge=0, le=99)


class CardCounts(BaseModel):
    model_config = ConfigDict(extra="allow")

    home_yellow: int = Field(default=0, ge=0, le=20)
    away_yellow: int = Field(default=0, ge=0, le=20)
    home_red: int = Field(default=0, ge=0, le=20)
    away_red: int = Field(default=0, ge=0, le=20)


class GoalEvent(BaseModel):
    model_config = ConfigDict(extra="allow")

    team: str = Field(min_length=1, max_length=20)
    player: Optional[str] = Field(default=None, max_length=120)
    minute: Optional[int] = Field(default=None, ge=0, le=150)
    extra_minute: Optional[int] = Field(default=None, ge=0, le=30)
    type: Optional[str] = Field(default=None, max_length=120)


class AlohaMatch(BaseModel):
    model_config = ConfigDict(extra="allow")

    source_match_id: str = Field(min_length=1, max_length=160)
    source: AlohaSource
    competition: Competition
    home_team: TeamRef
    away_team: TeamRef
    kickoff_utc: datetime
    pick: Pick = Field(default_factory=Pick)
    lambda_total: Optional[float] = Field(default=None, ge=0, le=20)
    # After kick-off: lambda v2 times the share of goals still to come at this minute. It changes every minute.
    lambda_live: Optional[float] = Field(default=None, ge=0, le=20)
    status: str = Field(min_length=1, max_length=40)

    @model_validator(mode="before")
    @classmethod
    def discard_unapproved_lambda_fields(cls, value):
        if isinstance(value, dict):
            cleaned = dict(value)
            for field in ("lambda_v2_total", "lambda_home", "lambda_away"):
                cleaned.pop(field, None)
            return cleaned
        return value
    status_short: str = Field(default="NS", max_length=20)
    score: Score = Field(default_factory=Score)
    minute: Optional[int] = Field(default=None, ge=0, le=150)
    added_time: Optional[int] = Field(default=None, ge=0, le=30)
    cards: CardCounts = Field(default_factory=CardCounts)
    goals: list[GoalEvent] = Field(default_factory=list)
    updated_at_utc: datetime


class AlohaMatchBatch(BaseModel):
    model_config = ConfigDict(extra="allow")

    schema_version: str = Field(pattern=r"^1\.0$")
    batch_id: Optional[str] = Field(default=None, min_length=1, max_length=160)
    generated_at_utc: datetime
    matches: list[AlohaMatch] = Field(max_length=50)
