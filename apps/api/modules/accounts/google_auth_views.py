"""Google Sign-In for existing, pre-provisioned ZenPOS accounts."""

from django.conf import settings
from django.db import transaction
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle
from rest_framework.views import APIView
from rest_framework_simplejwt.tokens import RefreshToken

from modules.core.audit import record_audit

from .models import User
from .permissions import tenant_is_active
from .serializers import UserSerializer


class GoogleLoginThrottle(AnonRateThrottle):
    scope = "login"


class GoogleLoginView(APIView):
    """Verify Google's ID token, then issue the platform's normal Django JWTs.

    Google is an identity proof only. It cannot create a ZenPOS account or
    grant tenant access; the email must match an account provisioned by an
    authorized ZenPOS administrator.
    """

    permission_classes = (AllowAny,)
    authentication_classes = ()
    throttle_classes = (GoogleLoginThrottle,)

    def post(self, request):
        credential = request.data.get("credential")
        client_id = getattr(settings, "GOOGLE_OAUTH_CLIENT_ID", "")
        if not client_id:
            return Response(
                {"detail": "Google sign-in is not configured."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        if not isinstance(credential, str) or not credential:
            return Response(
                {"detail": "A Google credential is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            claims = id_token.verify_oauth2_token(
                credential, google_requests.Request(), audience=client_id
            )
        except (ValueError, TypeError):
            return Response(
                {"detail": "The Google sign-in token is invalid or expired."},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        email = claims.get("email", "").strip().lower()
        if not email or claims.get("email_verified") is not True:
            return Response(
                {"detail": "Google must provide a verified email address."},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        user = User.objects.filter(email__iexact=email, is_active=True).select_related(
            "organization"
        ).first()
        if user is None:
            return Response(
                {"detail": "No ZenPOS account is registered with this Google email."},
                status=status.HTTP_403_FORBIDDEN,
            )
        if not tenant_is_active(user):
            return Response(
                {"detail": "This organization is suspended."},
                status=status.HTTP_403_FORBIDDEN,
            )

        with transaction.atomic():
            if not user.email_verified:
                user.email_verified = True
                user.save(update_fields=["email_verified", "updated_at"])
            refresh = RefreshToken.for_user(user)
            record_audit(
                action="auth.google_login",
                entity_type="user",
                entity_id=user.pk,
                actor=user,
                request=request,
            )

        return Response(
            {
                "access": str(refresh.access_token),
                "refresh": str(refresh),
                "user": UserSerializer(user, context={"request": request}).data,
            },
            status=status.HTTP_200_OK,
        )
