import hashlib
import secrets
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime

from .errors import AppError

COOKIE_NAME = "backdropcraft_session"


def utc_timestamp(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, UTC).isoformat().replace("+00:00", "Z")


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Session:
    csrf_token: str
    expires: float

    def response(self) -> dict:
        return {
            "csrf_token": self.csrf_token,
            "expires_at": utc_timestamp(self.expires),
        }


class Sessions:
    def __init__(self, session_seconds: int, bootstrap_seconds: int) -> None:
        self.session_seconds = session_seconds
        self.bootstrap_seconds = bootstrap_seconds
        # Tray callbacks issue fresh bootstrap tokens from another thread.
        self._lock = threading.Lock()
        self._bootstrap: tuple[str, float] | None = None
        self._sessions: dict[str, Session] = {}

    def issue_bootstrap(self) -> str:
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._bootstrap = (digest(token), time.time() + self.bootstrap_seconds)
        return token

    def exchange(self, token: str) -> tuple[str, Session]:
        with self._lock:
            now = time.time()
            if (
                self._bootstrap is None
                or now >= self._bootstrap[1]
                or not secrets.compare_digest(digest(token), self._bootstrap[0])
            ):
                raise AppError("BOOTSTRAP_INVALID", "启动链接已失效，请从本机启动器重新进入。", 401)
            self._bootstrap = None
            self._sessions = {
                key: value for key, value in self._sessions.items() if value.expires > now
            }
            if len(self._sessions) >= 64:
                del self._sessions[next(iter(self._sessions))]
            cookie = secrets.token_urlsafe(32)
            session = Session(secrets.token_urlsafe(32), now + self.session_seconds)
            self._sessions[digest(cookie)] = session
        return cookie, session

    def require(self, cookie: str | None) -> Session:
        key = digest(cookie or "")
        with self._lock:
            session = self._sessions.get(key)
            if session is None or session.expires <= time.time():
                self._sessions.pop(key, None)
                raise AppError("SESSION_REQUIRED", "本机会话已失效，请从启动器重新进入。", 401)
        return session

    @staticmethod
    def require_csrf(session: Session, token: str | None) -> None:
        if not secrets.compare_digest((token or "").encode(), session.csrf_token.encode()):
            raise AppError("CSRF_INVALID", "请求校验失败，请刷新页面后重试。", 403)
