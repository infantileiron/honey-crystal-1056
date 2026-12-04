from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue


class Login(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=150)
    password: str = Field(min_length=1, max_length=128)


class StartRun(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dataset_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    options: dict[str, JsonValue] = Field(default_factory=dict, max_length=20)


class CorrectionInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    case_id: str = Field(min_length=1, max_length=150)
    changes: dict[str, JsonValue] = Field(min_length=1, max_length=5)
    note: str = Field(min_length=3, max_length=500)
    recalculate: bool = False


class ReviewInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    decision: Literal["approved", "returned"]
    note: str = Field(min_length=3, max_length=500)
