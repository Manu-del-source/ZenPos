from unittest.mock import patch

import pytest
from django.test import override_settings

from modules.accounts.models import User
from modules.core.models import AuditLog

pytestmark = pytest.mark.django_db


@override_settings(GOOGLE_OAUTH_CLIENT_ID="google-client-id")
def test_google_login_issues_django_tokens_for_existing_verified_email(api_client, make_user):
    user = make_user("google-owner", email="owner@example.com", email_verified=False)
    claims = {"email": "OWNER@example.com", "email_verified": True, "sub": "google-subject"}

    with patch(
        "modules.accounts.google_auth_views.id_token.verify_oauth2_token",
        return_value=claims,
    ) as verify:
        response = api_client.post(
            "/api/v2/auth/google/",
            {"credential": "valid-google-id-token"},
            format="json",
        )

    verify.assert_called_once()
    assert response.status_code == 200, response.data
    assert response.data["access"]
    assert response.data["refresh"]
    assert response.data["user"]["id"] == str(user.pk)
    user.refresh_from_db()
    assert user.email_verified is True
    assert AuditLog.objects.filter(
        action="auth.google_login", entity_id=str(user.pk)
    ).exists()


@override_settings(GOOGLE_OAUTH_CLIENT_ID="google-client-id")
def test_google_login_does_not_create_unknown_accounts(api_client):
    with patch(
        "modules.accounts.google_auth_views.id_token.verify_oauth2_token",
        return_value={"email": "unknown@example.com", "email_verified": True},
    ):
        response = api_client.post(
            "/api/v2/auth/google/",
            {"credential": "valid-google-id-token"},
            format="json",
        )

    assert response.status_code == 403
    assert User.objects.filter(email="unknown@example.com").count() == 0


@override_settings(GOOGLE_OAUTH_CLIENT_ID="")
def test_google_login_is_unavailable_without_client_configuration(api_client):
    response = api_client.post(
        "/api/v2/auth/google/",
        {"credential": "valid-google-id-token"},
        format="json",
    )

    assert response.status_code == 503
