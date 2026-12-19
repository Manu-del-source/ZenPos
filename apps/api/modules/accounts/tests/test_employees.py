"""Staff records: tenant isolation and status changes."""

import pytest
from django.core import mail
from django.test import override_settings
from rest_framework.test import APIClient

from modules.accounts.models import Employee, Role, User
from modules.core.models import AuditLog

pytestmark = pytest.mark.django_db

EMP_URL = "/api/v2/employees/"


class TestEmployees:
    def test_manager_creates_employee(self, manager_client, branch):
        response = manager_client.post(
            EMP_URL,
            {
                "first_name": "Amina",
                "last_name": "Otieno",
                "phone": "0711000000",
                "branch": branch.pk,
                "start_date": "2026-01-15",
            },
            format="json",
        )
        assert response.status_code == 201, response.data
        assert response.data["employee_number"].startswith("EMP-")
        assert response.data["status"] == Employee.Status.ACTIVE
        assert AuditLog.objects.filter(action="staff.created").exists()

    def test_cashier_cannot_manage_staff(self, authenticated_client):
        assert authenticated_client.get(EMP_URL).status_code == 403

    def test_status_change_is_audited(self, manager_client, organization, branch):
        emp = Employee.objects.create(
            organization=organization,
            employee_number="EMP-000001",
            first_name="John",
            last_name="Mwangi",
            branch=branch,
        )
        response = manager_client.patch(
            f"{EMP_URL}{emp.pk}/",
            {"status": "SUSPENDED"},
            format="json",
        )
        assert response.status_code == 200, response.data
        emp.refresh_from_db()
        assert emp.status == Employee.Status.SUSPENDED
        assert AuditLog.objects.filter(
            action="staff.status_changed", entity_id=str(emp.pk)
        ).exists()

    def test_rival_cannot_see_employees(self, manager_client, rival_client, organization):
        Employee.objects.create(
            organization=organization,
            employee_number="EMP-000002",
            first_name="Hidden",
            last_name="Staff",
        )
        response = rival_client.get(EMP_URL)
        assert response.status_code == 200
        assert response.data["results"] == []

    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
        FRONTEND_URL="https://zenpos.example",
        DEFAULT_FROM_EMAIL="ZenPOS <accounts@zenpos.example>",
    )
    def test_manager_can_invite_employee_to_create_login(
        self, manager_client, branch, organization, manager, django_capture_on_commit_callbacks
    ):
        with django_capture_on_commit_callbacks(execute=True):
            response = manager_client.post(
                EMP_URL,
                {
                    "first_name": "Amina",
                    "last_name": "Otieno",
                    "email": "amina@example.com",
                    "branch": branch.pk,
                    "role": manager.user_roles.get().role_id,
                    "create_login": True,
                },
                format="json",
            )

        assert response.status_code == 201, response.data
        employee = Employee.objects.get(pk=response.data["id"])
        assert employee.user is not None
        assert employee.user.organization == organization
        assert employee.user.email_verified is False
        assert employee.user.has_usable_password() is False
        assert response.data["user_username"] == employee.user.username
        assert len(mail.outbox) == 1
        assert "set-password?uid=" in mail.outbox[0].body


    def test_invitation_cannot_delegate_platform_role(self, manager_client, branch):
        response = manager_client.post(
            EMP_URL,
            {
                "first_name": "Unauthorized", "last_name": "Invitation",
                "email": "unauthorized@example.com", "branch": branch.pk,
                "role": Role.objects.get(name="SUPER_ADMIN", organization__isnull=True).pk,
                "create_login": True,
            },
            format="json",
        )
        assert response.status_code == 400, response.data
        assert not Employee.objects.filter(email="unauthorized@example.com").exists()

    def test_branch_scoped_user_cannot_invite_outside_role_grant(
        self, manager_client, manager, branch, other_branch
    ):
        manager.user_roles.update(branch=branch)
        response = manager_client.post(
            EMP_URL,
            {
                "first_name": "Outside", "last_name": "Branch",
                "email": "outside@example.com", "branch": other_branch.pk,
                "role": Role.objects.get(name="CASHIER", organization__isnull=True).pk,
                "create_login": True,
            },
            format="json",
        )
        assert response.status_code in (400, 403), response.data
        assert not Employee.objects.filter(email="outside@example.com").exists()

    def test_branch_posted_manager_cannot_create_head_office_employee(
        self, manager_client, manager, branch
    ):
        from modules.accounts.models import UserBranchAccess

        UserBranchAccess.objects.create(user=manager, branch=branch)
        response = manager_client.post(
            EMP_URL, {"first_name": "Head", "last_name": "Office"}, format="json"
        )
        assert response.status_code == 403, response.data

    def test_hr_staff_cannot_invite_an_admin(self, api_client, make_user, branch):
        hr = make_user("hr-invite", role="HR_MANAGER")
        api_client.force_authenticate(user=hr)
        response = api_client.post(
            EMP_URL,
            {
                "first_name": "Unauthorized", "last_name": "Admin",
                "email": "no-admin@example.com", "branch": branch.pk,
                "role": Role.objects.get(name="ADMIN", organization__isnull=True).pk,
                "create_login": True,
            },
            format="json",
        )
        assert response.status_code == 400, response.data
        assert not Employee.objects.filter(email="no-admin@example.com").exists()

    def test_branch_posted_manager_cannot_list_or_move_other_branch_employees(
        self, manager_client, manager, organization, branch, other_branch
    ):
        from modules.accounts.models import UserBranchAccess

        UserBranchAccess.objects.create(user=manager, branch=branch)
        mine = Employee.objects.create(
            organization=organization, branch=branch, employee_number="EMP-000011",
            first_name="Own", last_name="Staff",
        )
        hidden = Employee.objects.create(
            organization=organization, branch=other_branch, employee_number="EMP-000012",
            first_name="Other", last_name="Staff",
        )
        response = manager_client.get(EMP_URL)
        assert response.status_code == 200
        assert [str(row["id"]) for row in response.data["results"]] == [str(mine.pk)]
        assert manager_client.get(f"{EMP_URL}{hidden.pk}/").status_code == 404
        response = manager_client.patch(
            f"{EMP_URL}{mine.pk}/", {"branch": other_branch.pk}, format="json"
        )
        assert response.status_code == 403, response.data
        mine.refresh_from_db()
        assert mine.branch_id == branch.pk


class TestDirectEmployeeLogin:
    @pytest.fixture
    def payload(self, admin_user, branch):
        return {
            "first_name": "Amina",
            "last_name": "Otieno",
            "username": "till.01",
            "password": "Tulip!2846-Counter",
            "branch": branch.pk,
            "role": Role.objects.get(name="CASHIER", organization__isnull=True).pk,
            "create_login": True,
        }

    def test_cashier_can_log_in_without_mail_and_is_blocked_after_suspension(
        self, admin_client, payload, branch, django_capture_on_commit_callbacks, mailoutbox
    ):
        with django_capture_on_commit_callbacks(execute=True):
            response = admin_client.post(EMP_URL, payload, format="json")
        assert response.status_code == 201, response.data
        assert not mailoutbox
        employee = Employee.objects.get(pk=response.data["id"])
        user = employee.user
        assert response.data["user_username"] == payload["username"]
        assert user.organization_id == branch.organization_id
        assert user.default_branch == branch
        assert user.branch_access.get().branch == branch
        assert user.user_roles.get().branch == branch
        assert user.user_roles.get().role_id == payload["role"]
        assert not user.is_staff and not user.is_superuser
        assert user.check_password(payload["password"])
        audit = AuditLog.objects.get(action="staff.account_created")
        for secret in (payload["password"], user.password):
            assert secret not in str(response.data)
            assert secret not in str(audit.after)

        cashier = APIClient()
        credentials = {"username": user.username, "password": payload["password"]}
        login = cashier.post("/api/v2/auth/login/", credentials, format="json")
        assert login.status_code == 200, login.data
        assert login.data["access"]
        suspended = admin_client.patch(
            f"{EMP_URL}{employee.pk}/", {"status": "SUSPENDED"}, format="json"
        )
        assert suspended.status_code == 200, suspended.data
        assert cashier.post("/api/v2/auth/login/", credentials, format="json").status_code == 401

    def test_optional_contact_email_is_not_a_login_or_recovery_address(
        self, admin_client, payload, django_capture_on_commit_callbacks, mailoutbox
    ):
        payload["email"] = "contact@example.com"
        with django_capture_on_commit_callbacks(execute=True):
            response = admin_client.post(EMP_URL, payload, format="json")
        assert response.status_code == 201, response.data
        employee = Employee.objects.get(pk=response.data["id"])
        assert employee.email == payload["email"]
        assert employee.user.email == ""
        assert not mailoutbox

    @pytest.mark.parametrize(
        "changes",
        [
            {"username": "ADMIN1"},
            {"username": "not a username"},
            {"password": "123"},
            {"status": "SUSPENDED"},
            {"role": None},
            {"branch": None},
            {"create_login": False},
        ],
    )
    def test_invalid_login_leaves_no_record(self, admin_client, payload, changes):
        count = User.objects.count()
        response = admin_client.post(EMP_URL, {**payload, **changes}, format="json")
        assert response.status_code == 400, response.data
        assert not Employee.objects.filter(first_name=payload["first_name"]).exists()
        assert User.objects.count() == count

    def test_hr_cannot_grant_admin_by_setting_password(self, api_client, make_user, payload):
        api_client.force_authenticate(user=make_user("hr-staff", role="HR_MANAGER"))
        payload["role"] = Role.objects.get(name="ADMIN", organization__isnull=True).pk
        response = api_client.post(EMP_URL, payload, format="json")
        assert response.status_code == 400, response.data
        assert not User.objects.filter(username=payload["username"]).exists()

    def test_employee_patch_cannot_set_credentials_or_detach_account(
        self, admin_client, payload
    ):
        response = admin_client.post(EMP_URL, payload, format="json")
        assert response.status_code == 201, response.data
        url = f"{EMP_URL}{response.data['id']}/"
        for update in ({"password": "Ignored!54643"}, {"user": None}):
            assert admin_client.patch(url, update, format="json").status_code == 400
        assert Employee.objects.get(pk=response.data["id"]).user.check_password(payload["password"])
