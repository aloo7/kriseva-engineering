"""Never trust a download because the server said 200.

A minimal re-implementation written for this case study (not the product code).
Government portals answer an expired session with a 200 and a login page, serve
interstitials, and mislabel content types. Every downloaded payload is classified
from its own bytes before anything downstream may read it; only the verified
classes are allowed into extraction. tests/test_tas_snippets.py exercises it.
"""

from __future__ import annotations

from enum import Enum


class Truth(Enum):
    VERIFIED_PDF = "verified_pdf"
    VERIFIED_OFFICE = "verified_office"  # docx, xlsx: a ZIP container
    VERIFIED_LEGACY_OFFICE = "verified_legacy_office"  # doc, xls: an OLE container
    AUTH_REDIRECT = "auth_redirect"  # the request ended on a login or SSO page
    AUTH_BLOCKED_HTML = "auth_blocked_html"  # a 200 whose body is a login form
    INTERSTITIAL = "interstitial"  # some other HTML page instead of a document
    EMPTY = "empty"
    CONTENT_MISMATCH = "content_mismatch"  # declared one type, the bytes are another
    UNVERIFIED_BINARY = "unverified_binary"


TRUSTED = {Truth.VERIFIED_PDF, Truth.VERIFIED_OFFICE, Truth.VERIFIED_LEGACY_OFFICE}
_LOGIN_URL_MARKERS = ("/login", "/signin", "/sso", "/auth")
_LOGIN_BODY_MARKERS = (b'type="password"', b"type='password'", b"sign in", b"log in", b"captcha")


def classify(payload: bytes, declared_type: str, final_url: str) -> Truth:
    """Decide what a payload really is, from its bytes first and its headers last."""
    if any(m in final_url.lower() for m in _LOGIN_URL_MARKERS):
        return Truth.AUTH_REDIRECT
    if not payload.strip():
        return Truth.EMPTY
    head = payload[:1024].lstrip().lower()
    if head.startswith((b"<!doctype html", b"<html")) or b"<body" in head:
        if any(m in payload[:65536].lower() for m in _LOGIN_BODY_MARKERS):
            return Truth.AUTH_BLOCKED_HTML
        return Truth.INTERSTITIAL
    declared = declared_type.split(";")[0].strip().lower()
    if payload.startswith(b"%PDF-"):
        return Truth.VERIFIED_PDF
    if payload.startswith(b"PK\x03\x04"):
        return Truth.VERIFIED_OFFICE
    if payload.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return Truth.VERIFIED_LEGACY_OFFICE
    if declared == "application/pdf":
        return Truth.CONTENT_MISMATCH  # claims to be a PDF, has no PDF header
    return Truth.UNVERIFIED_BINARY
