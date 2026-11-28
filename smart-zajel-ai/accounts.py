"""Local student accounts, login sessions, and versioned terms acceptance."""

import hashlib
import hmac
import re
import secrets
import sqlite3
import time
from contextlib import closing, contextmanager
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, StrictBool, StringConstraints

from engine import connect

router = APIRouter()
COOKIE = "zajel_session"
SESSION_SECONDS = 7 * 24 * 60 * 60
TERMS = {
    "version": "2026-11-28.1",
    "sections": [
        {"title": "Academic integrity", "text": "Use Smart Zajel to understand course concepts and practice. Follow your instructor’s assessment rules and submit your own work. Keep protected exam questions and answer keys private."},
        {"title": "Course materials", "text": "Use lecture material for authorized course study. Keep source credits and license notices intact. Share, reproduce, or use course material for AI training only when you have permission for that use."},
        {"title": "Your data and AI responses", "text": "Use a password unique to this demo and keep personal or confidential information out of prompts. Smart Zajel stores account and study activity on this computer. In Local CPU mode, model requests stay on this computer. A configured cloud provider receives the prompt and relevant context. Check AI responses against the lecture material."},
    ],
}


class Credentials(BaseModel):
    email: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=254)]
    password: str = Field(min_length=1, max_length=128)


class Consent(BaseModel):
    accepted: StrictBool
    version: str


class Signup(Credentials, Consent):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    password: str = Field(min_length=8, max_length=128)


@contextmanager
def database():
    with closing(connect()) as db, db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS account (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, email TEXT UNIQUE NOT NULL,
                salt BLOB NOT NULL, password_hash BLOB NOT NULL,
                terms_version TEXT, accepted_at INTEGER
            );
            CREATE TABLE IF NOT EXISTS account_session (
                token_hash TEXT PRIMARY KEY, account_id TEXT NOT NULL, expires_at INTEGER NOT NULL
            );
        """)
        yield db


def password_hash(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 600_000)


def session_hash(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def public_account(account):
    return {
        "name": account["name"],
        "email": account["email"],
        "terms_accepted": account["terms_version"] == TERMS["version"],
    }


def current_account(request: Request):
    token = request.cookies.get(COOKIE)
    if not token or len(token) != 43:
        return None
    with database() as db:
        return db.execute("""SELECT account.* FROM account_session
            JOIN account ON account.id = account_session.account_id
            WHERE token_hash=? AND expires_at>?""", (session_hash(token), int(time.time()))).fetchone()


def signed_in(account=Depends(current_account)):
    if account is None:
        raise HTTPException(401, "Sign in to continue.")
    return account


def course_account(account=Depends(signed_in)):
    if account["terms_version"] != TERMS["version"]:
        raise HTTPException(403, {"code": "terms_required", "message": "Accept the current rules and terms to continue."})
    return account


def validate_consent(consent):
    if not consent.accepted:
        raise HTTPException(400, "Accept the rules and terms to continue.")
    if consent.version != TERMS["version"]:
        raise HTTPException(409, "The rules and terms changed. Reload the page to read the current version.")


def start_session(db, request, response, account_id):
    token = secrets.token_urlsafe(32)
    expires = int(time.time()) + SESSION_SECONDS
    old_token = request.cookies.get(COOKIE)
    if old_token and len(old_token) == 43:
        db.execute("DELETE FROM account_session WHERE token_hash=?", (session_hash(old_token),))
    db.execute("DELETE FROM account_session WHERE expires_at<=?", (int(time.time()),))
    db.execute("INSERT INTO account_session VALUES (?, ?, ?)", (session_hash(token), account_id, expires))
    response.headers["Cache-Control"] = "no-store"
    response.set_cookie(COOKIE, token, max_age=SESSION_SECONDS, httponly=True, samesite="strict",
                        secure=request.url.scheme == "https")


@router.get("/api/terms")
def terms():
    return TERMS


@router.get("/api/auth/me")
def me(response: Response, account=Depends(current_account)):
    response.headers["Cache-Control"] = "no-store"
    return {"account": public_account(account) if account is not None else None}


@router.post("/api/auth/signup", status_code=201)
def signup(data: Signup, request: Request, response: Response):
    validate_consent(data)
    email = data.email.casefold()
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        raise HTTPException(400, "Enter a valid email address.")
    user_id, salt = uuid4().hex, secrets.token_bytes(16)
    digest = password_hash(data.password, salt)
    with database() as db:
        try:
            db.execute("INSERT INTO account VALUES (?, ?, ?, ?, ?, ?, ?)",
                       (user_id, data.name, email, salt, digest, TERMS["version"], int(time.time())))
        except sqlite3.IntegrityError:
            raise HTTPException(409, "That email already has a local account. Sign in instead.") from None
        start_session(db, request, response, user_id)
    return {"account": {"name": data.name, "email": email, "terms_accepted": True}}


@router.post("/api/auth/signin")
def signin(data: Credentials, request: Request, response: Response):
    with database() as db:
        account = db.execute("SELECT * FROM account WHERE email=?", (data.email.casefold(),)).fetchone()
        digest = password_hash(data.password, account["salt"] if account else b"\x00" * 16)
        if account is None or not hmac.compare_digest(digest, account["password_hash"]):
            raise HTTPException(401, "Email or password is incorrect.")
        start_session(db, request, response, account["id"])
    return {"account": public_account(account)}


@router.post("/api/auth/accept")
def accept_terms(data: Consent, account=Depends(signed_in)):
    validate_consent(data)
    with database() as db:
        db.execute("UPDATE account SET terms_version=?, accepted_at=? WHERE id=?",
                   (TERMS["version"], int(time.time()), account["id"]))
    return {"account": {**public_account(account), "terms_accepted": True}}


@router.post("/api/auth/signout")
def signout(request: Request, response: Response):
    token = request.cookies.get(COOKIE)
    if token and len(token) == 43:
        with database() as db:
            db.execute("DELETE FROM account_session WHERE token_hash=?", (session_hash(token),))
    response.delete_cookie(COOKIE)
    return {"account": None}
