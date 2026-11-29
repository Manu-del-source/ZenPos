"""Email-based password setup and recovery for provisioned ZenPOS accounts."""

import logging

from django.conf import settings
from django.contrib.auth.tokens import default_token_generator
from django.core.mail import send_mail
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

logger = logging.getLogger(__name__)


def send_password_setup_email(user, *, purpose="Set up your ZenPOS password"):
    """Send a single-use, time-limited password setup link to a provisioned user."""
    if not user.email:
        return False

    uid = urlsafe_base64_encode(force_bytes(user.pk))
    token = default_token_generator.make_token(user)
    frontend_url = settings.FRONTEND_URL.rstrip("/")
    link = f"{frontend_url}/set-password?uid={uid}&token={token}"
    message = (
        f"Hello {user.get_full_name() or user.username},\n\n"
        f"{purpose} using the secure link below. The link expires after "
        f"{settings.PASSWORD_RESET_TIMEOUT // 3600} hours and can only be used once.\n\n"
        f"{link}\n\n"
        "If you did not expect this email, you can ignore it.\n\n"
        "ZenPOS"
    )
    try:
        return send_mail(
            subject=purpose,
            message=message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[user.email],
            fail_silently=False,
        )
    except Exception:
        logger.exception("Could not deliver a password setup email to user_id=%s", user.pk)
        return False
