"""Tell the next role when work enters or leaves its queue."""
import logging
import smtplib
from email.message import EmailMessage

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import SMTP_HOST
from ..models import Notification, User

log = logging.getLogger(__name__)


def _email(to: str, message: str) -> str:
    if not SMTP_HOST:
        return "email not configured"
    mail = EmailMessage()
    mail["Subject"], mail["From"], mail["To"] = "Claims update", "claims@localhost", to
    mail.set_content(message)
    try:
        with smtplib.SMTP(SMTP_HOST, timeout=10) as server:
            server.send_message(mail)
        return "sent"
    except OSError:
        log.warning("Email delivery failed", exc_info=True)
        return "failed"


def notify(session: Session, message: str, claim_id: str, *, role: str = "", user_id: int | None = None) -> int:
    query = select(User).where(User.active)
    query = query.where(User.id == user_id) if user_id else query.where(User.role == role)
    users = session.scalars(query).all()
    for user in users:
        session.add(Notification(user_id=user.id, claim_id=claim_id, message=message[:300],
                                 email_status=_email(user.email, message)))
    return len(users)
