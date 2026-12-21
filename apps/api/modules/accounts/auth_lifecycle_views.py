"""Public password setup and recovery endpoints for existing ZenPOS accounts."""

import binascii

from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.tokens import default_token_generator
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.utils.encoding import force_str
from django.utils.http import urlsafe_base64_decode
from rest_framework import serializers, status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle
from rest_framework.views import APIView
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken

from modules.core.audit import record_audit

from .auth_lifecycle import send_password_setup_email
from .models import ResetMailBudget, User


class PasswordLifecycleThrottle(AnonRateThrottle):
    scope = "password_lifecycle"


class PasswordResetRequestSerializer(serializers.Serializer):
    email = serializers.EmailField()


class PasswordResetConfirmSerializer(serializers.Serializer):
    uid = serializers.CharField()
    token = serializers.CharField()
    password = serializers.CharField(write_only=True, trim_whitespace=False)

    def validate_password(self, value):
        try:
            validate_password(value)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.messages) from exc
        return value


def _reset_recipients(email):
    """Reserve at most five sends per mailbox per local day before contacting SMTP."""
    limit = 5
    users = User.objects.filter(email__iexact=email, is_active=True).order_by("pk")
    if not users.exists():
        return []
    key = salted_hmac("reset-mail", email.casefold(), algorithm="sha256").hexdigest()
    today = timezone.localdate()
    with transaction.atomic():
        budget, _ = ResetMailBudget.objects.select_for_update().get_or_create(
            recipient=key, defaults={"day": today}
        )
        if budget.day != today:
            budget.day, budget.sent = today, 0
        remaining = limit - budget.sent
        if remaining <= 0:
            return []
        # Rotate the first account each day for mailboxes shared by more than five accounts.
        count = users.count()
        offset = (today.toordinal() * limit) % count if count > limit else 0
        recipients = list(users[offset : offset + remaining])
        if offset and len(recipients) < remaining:
            recipients.extend(users[: remaining - len(recipients)])
        budget.sent += len(recipients)
        budget.save(update_fields=["sent", "day"])
    return recipients


class PasswordResetRequestView(APIView):
    """Always return the same response so callers cannot enumerate accounts."""

    permission_classes = (AllowAny,)
    authentication_classes = ()
    throttle_classes = (PasswordLifecycleThrottle,)

    def post(self, request):
        payload = PasswordResetRequestSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        email = payload.validated_data["email"].strip()
        for user in _reset_recipients(email):
            # Sending is deliberately isolated per account; a duplicate email
            # should not cause an exception or reveal which account matched.
            send_password_setup_email(user, purpose="Reset your ZenPOS password")
        return Response(
            {
                "detail": (
                    "If an active account uses that email, "
                    "a password reset link has been sent."
                )
            },
            status=status.HTTP_200_OK,
        )


class PasswordResetConfirmView(APIView):
    """Validate a single-use token, set a new password and revoke refresh sessions."""

    permission_classes = (AllowAny,)
    authentication_classes = ()
    throttle_classes = (PasswordLifecycleThrottle,)

    def post(self, request):
        payload = PasswordResetConfirmSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        data = payload.validated_data

        try:
            user_id = force_str(urlsafe_base64_decode(data["uid"]))
            user = User.objects.get(pk=user_id, is_active=True)
        except (TypeError, ValueError, OverflowError, binascii.Error, User.DoesNotExist):
            return Response(
                {"detail": "This password link is invalid or has expired."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not default_token_generator.check_token(user, data["token"]):
            return Response({"detail": "This password link is invalid or has expired."},
                            status=status.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            was_verified = user.email_verified
            user.set_password(data["password"])
            user.email_verified = True
            user.save(update_fields=["password", "email_verified", "updated_at"])
            for outstanding in OutstandingToken.objects.filter(user=user):
                BlacklistedToken.objects.get_or_create(token=outstanding)
            record_audit(
                action="auth.password_reset" if was_verified else "auth.password_setup",
                entity_type="user",
                entity_id=user.pk,
                actor=user,
                request=request,
            )

        return Response({"detail": "Password updated. You can now sign in."})
