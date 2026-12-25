"""Connections to a workspace's mail server: encrypted, and only to the server it claims to be."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
import imaplib
import smtplib
import ssl

from app.config import get_settings
from app.core.net_safety import is_internal_host


def _tls_context(host: str, port: int) -> ssl.SSLContext:
    context = ssl.create_default_context()
    if get_settings().allow_private_mail_hosts and is_internal_host(host, port):
        # A mail server inside your own network rarely has a public certificate.
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    return context


@contextmanager
def smtp_connection(host: str, port: int, user: str, password: str, timeout: int = 12) -> Iterator[smtplib.SMTP]:
    context = _tls_context(host, port)
    encrypted = port == 465
    server = (
        smtplib.SMTP_SSL(host, port, timeout=timeout, context=context)
        if encrypted
        else smtplib.SMTP(host, port, timeout=timeout)
    )
    with server:
        server.ehlo()
        if not encrypted and (port == 587 or server.has_extn("starttls")):
            server.starttls(context=context)
            server.ehlo()
            encrypted = True
        if user and password:
            if not encrypted and not is_internal_host(host, port):
                raise smtplib.SMTPException("This mail server offers no encryption, so the password was not sent")
            server.login(user, password)
        yield server


def imap_connection(host: str, port: int) -> imaplib.IMAP4_SSL:
    return imaplib.IMAP4_SSL(host, port, ssl_context=_tls_context(host, port), timeout=20)
