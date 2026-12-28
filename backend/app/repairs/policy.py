"""Controller-side, fail-closed registration. The browser never selects a worker or model."""
from __future__ import annotations

from hashlib import sha256
import logging
import os
from pathlib import Path, PureWindowsPath
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, str_strip_whitespace=True)


Digest = Annotated[str, Field(pattern='^[a-f0-9]{64}$')]
Identifier = Annotated[str, Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}$')]
Provider = Annotated[str, Field(pattern=r'^codex(_[0-9]+)?$')]


class Route(Strict):
    asset: Identifier
    owner: int = Field(gt=0)
    app_uuid: Identifier
    project: str = Field(min_length=3, max_length=500)
    department: str = Field(pattern=r'^[\w.-]{1,60}$')
    workspace: Identifier
    provider: Provider
    model: Identifier
    verifier_hash: Digest
    worker_hash: Digest
    daily_limit: int = Field(ge=1, le=50)

    @property
    def fingerprint(self):
        return sha256(self.model_dump_json().encode()).hexdigest()

    def matches(self, row):
        return (row['owner'] == self.owner and row['app_uuid'] == self.app_uuid
                and row['project'] == self.project)


class Registry(Strict):
    enabled: bool
    routes: list[Route] = Field(max_length=100)

    @model_validator(mode='after')
    def unique(self):
        for values in ([r.asset for r in self.routes], [r.app_uuid.lower() for r in self.routes],
                       [PureWindowsPath(r.project) for r in self.routes],
                       [r.workspace for r in self.routes],
                       [h for r in self.routes for h in (r.verifier_hash, r.worker_hash)]):
            if len(set(values)) != len(values):
                raise ValueError('重复的项目、应用、工作台或身份')
        for route in self.routes:
            path = PureWindowsPath(route.project)
            if not path.is_absolute() or not path.name or '..' in path.parts:
                raise ValueError('需指定项目绝对路径')
        return self


def registry():
    filename = os.environ.get('SPIDERFLY_T3_REPAIRS')
    if filename:
        try:
            path = Path(filename)
            if path.is_absolute() and path.stat().st_size <= 131072:
                return Registry.model_validate_json(path.read_text(encoding='utf-8-sig'))
        except (OSError, ValidationError, ValueError):
            logging.getLogger(__name__).warning('T3 试点登记无效，已暂停新派单')
    return Registry(enabled=False, routes=[])


def lookup(settings, owner, app, project):
    if settings.enabled:
        return next((r for r in settings.routes if (owner, app, project) == (r.owner, r.app_uuid, r.project)), None)
    return None
