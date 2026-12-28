from __future__ import annotations

from typing import Annotated, Any

from email_validator import EmailNotValidError, validate_email
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import AfterValidator, BaseModel, Field

from backend.api.deps import COOKIE, Db, Owner
from backend.api.schemas import UserOut
from backend.authentication.service import (
    AuthError,
    LoginLimiter,
    authenticate,
    create_token,
    register,
    registration_open,
)
from backend.config import get_settings
from database.models import User
from monitoring.events import emit

router = APIRouter(prefix="/auth", tags=["auth"])
limiter = LoginLimiter()


def _email(value: str) -> str:
    try:
        return validate_email(value, check_deliverability=False, test_environment=True).normalized
    except EmailNotValidError as error:
        raise ValueError(str(error)) from None


class Credentials(BaseModel):
    email: Annotated[str, AfterValidator(_email)]
    password: str = Field(min_length=1, max_length=200)


class Registration(Credentials):
    display_name: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=10, max_length=200)


def _limit(request: Request, email: str) -> None:
    address = request.client.host if request.client else ""
    if not limiter.allow(f"address:{address}", f"account:{email.lower()}"):
        raise HTTPException(429, "Too many attempts. Wait a minute and try again.")


def _sign_in(response: Response, user: User) -> UserOut:
    settings = get_settings()
    response.set_cookie(
        COOKIE, create_token(user), max_age=settings.session_hours * 3600, httponly=True, samesite="strict",
        secure=settings.cookie_secure, path="/",
    )  # fmt: skip
    return UserOut.model_validate(user)


@router.get("/status")
def status(session: Db) -> dict[str, bool]:
    return {"registration_open": registration_open(session)}


@router.post("/register", status_code=201)
def create_account(data: Registration, request: Request, response: Response, session: Db) -> UserOut:
    _limit(request, data.email)
    try:
        user = register(session, data.email, data.display_name, data.password)
    except AuthError as error:
        raise HTTPException(409, str(error)) from None
    emit(session, "user.registered", actor="owner", owner_id=user.id)
    return _sign_in(response, user)


@router.post("/login")
def login(data: Credentials, request: Request, response: Response, session: Db) -> UserOut:
    _limit(request, data.email)
    try:
        user = authenticate(session, data.email, data.password)
    except AuthError as error:
        raise HTTPException(401, str(error)) from None
    emit(session, "user.signed_in", actor="owner", owner_id=user.id)
    return _sign_in(response, user)


@router.post("/logout", status_code=204)
def logout(response: Response) -> None:
    response.delete_cookie(COOKIE, path="/")


@router.get("/me")
def me(user: Owner) -> UserOut:
    return UserOut.model_validate(user)


class Preferences(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=120)
    default_budget_usd: float | None = Field(default=None, gt=0, le=10_000)
    default_require_plan_approval: bool | None = None


@router.patch("/me")
def update_me(data: Preferences, session: Db, user: Owner) -> UserOut:
    changes: dict[str, Any] = data.model_dump(exclude_none=True)
    if name := changes.pop("display_name", None):
        user.display_name = name
    user.settings = {**user.settings, **changes}
    session.flush()
    return UserOut.model_validate(user)
