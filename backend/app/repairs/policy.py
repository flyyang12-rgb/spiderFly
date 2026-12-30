"""Shared validation types for Python maintenance."""
from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, str_strip_whitespace=True)


Digest = Annotated[str, Field(pattern='^[a-f0-9]{64}$')]
Identifier = Annotated[str, Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}$')]
Provider = Annotated[str, Field(pattern=r'^codex(_[0-9]+)?$')]
