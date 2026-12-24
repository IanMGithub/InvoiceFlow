from typing import Annotated
from urllib.parse import unquote

from fastapi import Depends, Header, Request
from sqlalchemy.orm import Session

from app.config import Settings
from app.errors import Invalid
from app.services.audit import SYSTEM


def get_session(request: Request):
    with Session(request.app.state.engine) as session:
        yield session


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_actor(request: Request, x_actor: Annotated[str | None, Header()] = None) -> str:
    """A name for the audit trail. Development only: anyone can claim any name.

    Real sign-in would replace this one function.
    """
    name = " ".join(unquote(x_actor or "").split())
    if not name:
        return request.app.state.settings.default_actor
    if len(name) > 80 or not name.isprintable() or name.casefold() == SYSTEM:
        raise Invalid("INVALID_ACTOR", "Choose a different reviewer name.")
    return name


SessionDep = Annotated[Session, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]
ActorDep = Annotated[str, Depends(get_actor)]
