"""Explicit online configuration and shared-workspace authentication."""
from dataclasses import dataclass
import base64
import binascii
import os
import secrets
from urllib.parse import urlsplit


@dataclass(frozen=True)
class DeploymentSettings:
    origin: str
    database_url: str
    username: str
    password: str
    session_secret: str

    @classmethod
    def from_environment(cls):
        online = os.environ.get('BALLAN_DEPLOYMENT') == 'online' or os.environ.get('VERCEL') == '1'
        if not online:
            return None
        origin = os.environ.get('BALLAN_PUBLIC_ORIGIN', '').rstrip('/')
        parsed = urlsplit(origin)
        if parsed.scheme != 'https' or not parsed.hostname or parsed.path or parsed.query or parsed.fragment or parsed.username:
            raise RuntimeError('Set BALLAN_PUBLIC_ORIGIN to the exact HTTPS site origin before deployment.')
        database_url = os.environ.get('DATABASE_URL', '')
        if not database_url.startswith(('postgres://', 'postgresql://')):
            raise RuntimeError('Online deployment requires DATABASE_URL for persistent PostgreSQL storage.')
        username = os.environ.get('BALLAN_ADMIN_USER', '')
        password = os.environ.get('BALLAN_ADMIN_PASSWORD', '')
        session_secret = os.environ.get('BALLAN_SESSION_SECRET', '')
        if not username or ':' in username or len(password) < 16 or len(session_secret) < 32:
            raise RuntimeError('Set an admin username, a password of at least 16 characters, and a session secret of at least 32 characters.')
        return cls(origin, database_url, username, password, session_secret)

    def authorized(self, authorization: str):
        try:
            scheme, value = authorization.split(' ', 1)
            if scheme.lower() != 'basic':
                return False
            username, password = base64.b64decode(value, validate=True).decode('utf-8').split(':', 1)
        except (ValueError, UnicodeError, binascii.Error):
            return False
        return (secrets.compare_digest(username.encode(), self.username.encode())
                & secrets.compare_digest(password.encode(), self.password.encode()))
