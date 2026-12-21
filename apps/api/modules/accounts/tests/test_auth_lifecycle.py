import pytest
from django.contrib.auth.tokens import default_token_generator
from django.core import mail
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode


@pytest.mark.django_db
class TestPasswordLifecycle:
    @pytest.fixture(autouse=True)
    def configure_test_email(self, settings):
        settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
        settings.FRONTEND_URL = "https://zenpos.example"

    def test_reset_budget_limits_sends_across_duplicate_accounts(self, api_client, make_user):
        for i in range(3):
            make_user(f"shared-{i}", email="shared@example.com")
        responses = [
            api_client.post("/api/v2/auth/password-reset/", {"email": address}, format="json")
            for address in ("shared@example.com", "SHARED@example.com", "shared@example.com")
        ]
        assert all(r.status_code == 200 and r.data == responses[0].data for r in responses)
        assert len(mail.outbox) == 5

    def test_reset_request_sends_a_single_use_link(self, api_client, make_user):
        user = make_user("reset-owner", email="owner@example.com")
        response = api_client.post(
            "/api/v2/auth/password-reset/",
            {"email": user.email},
            format="json",
        )

        assert response.status_code == 200
        assert "If an active account" in response.data["detail"]
        assert len(mail.outbox) == 1
        assert "https://zenpos.example/set-password?uid=" in mail.outbox[0].body

    def test_unverified_owner_cannot_sign_in_before_using_setup_link(self, api_client, make_user):
        user = make_user("pending-owner", email="pending@example.com", email_verified=False)
        response = api_client.post(
            "/api/v2/auth/login/",
            {"username": user.username, "password": "test-password-1"},
            format="json",
        )
        assert response.status_code == 401

    def test_reset_request_does_not_disclose_unknown_emails(self, api_client):
        response = api_client.post(
            "/api/v2/auth/password-reset/",
            {"email": "missing@example.com"},
            format="json",
        )

        assert response.status_code == 200
        assert "If an active account" in response.data["detail"]
        assert mail.outbox == []

    def test_valid_token_changes_password_and_token_cannot_be_reused(
        self, api_client, make_user
    ):
        user = make_user("reset-user", email="reset@example.com")
        user.email_verified = False
        user.save(update_fields=["email_verified", "updated_at"])
        uid = urlsafe_base64_encode(force_bytes(user.pk))
        token = default_token_generator.make_token(user)
        payload = {"uid": uid, "token": token, "password": "a-new-strong-password-9"}

        response = api_client.post(
            "/api/v2/auth/password-reset/confirm/", payload, format="json"
        )
        assert response.status_code == 200
        user.refresh_from_db()
        assert user.check_password(payload["password"])
        assert user.email_verified is True

        second = api_client.post(
            "/api/v2/auth/password-reset/confirm/", payload, format="json"
        )
        assert second.status_code == 400

    def test_invalid_token_does_not_change_password(self, api_client, make_user):
        user = make_user("invalid-reset", email="invalid@example.com")
        old_password = "test-password-1"
        uid = urlsafe_base64_encode(force_bytes(user.pk))
        response = api_client.post(
            "/api/v2/auth/password-reset/confirm/",
            {"uid": uid, "token": "invalid-token", "password": "a-new-strong-password-9"},
            format="json",
        )

        assert response.status_code == 400
        user.refresh_from_db()
        assert user.check_password(old_password)

    def test_reset_for_inactive_user_does_not_send_email(self, api_client, make_user):
        user = make_user("inactive-reset", email="inactive@example.com", is_active=False)
        response = api_client.post(
            "/api/v2/auth/password-reset/",
            {"email": user.email},
            format="json",
        )

        assert response.status_code == 200
        assert mail.outbox == []
