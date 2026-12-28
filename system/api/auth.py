from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from data.config.db import get_db
from system.auth.guards import COOKIE_NAME
from system.services.auth_service import AuthService

router = APIRouter(prefix="/auth")


class LoginBody(BaseModel):
    username: str = ""
    email: str = ""
    password: str


@router.post("/login")
def login(body: LoginBody, response: Response, db: Session = Depends(get_db)):
    try:
        result = AuthService(db).login(body.email or body.username, body.password)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    response.set_cookie(
        COOKIE_NAME,
        result["token"],
        httponly=True,
        samesite="lax",
        path="/",
    )
    return {"success": True, "user": result["user"]}


@router.post("/logout")
def logout(response: Response):
    response.delete_cookie(COOKIE_NAME, path="/")
    return {"success": True}
