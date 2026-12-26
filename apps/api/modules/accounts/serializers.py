from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models import Q
from django.utils.text import slugify
from rest_framework import serializers
from rest_framework_simplejwt.exceptions import AuthenticationFailed
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer

from modules.branches.models import Branch, CashSession, Till
from modules.core.audit import record_audit, snapshot
from modules.core.models import AuditLog
from modules.core.serializers import OrganizationScopedSerializerMixin
from modules.organizations.models import Organization

from .models import Employee, Permission, Role, User, UserBranchAccess, UserRole
from .permissions import permission_codes_for
from .stations import restaurant, station

SAFE_USER_FIELDS = (
    "username",
    "email",
    "first_name",
    "last_name",
    "is_active",
    "default_branch",
    "organization",
)


class PermissionSerializer(serializers.ModelSerializer):
    class Meta:
        model = Permission
        fields = ("id", "code", "module", "description")
        read_only_fields = fields


class RoleSerializer(serializers.ModelSerializer):
    permissions = PermissionSerializer(many=True, read_only=True)
    permission_codes = serializers.SerializerMethodField()

    class Meta:
        model = Role
        fields = (
            "id",
            "name",
            "description",
            "is_system",
            "organization",
            "permissions",
            "permission_codes",
        )
        read_only_fields = fields

    def get_permission_codes(self, obj):
        return sorted(p.code for p in obj.permissions.all())


class RoleWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = Role
        fields = ("id", "name", "description", "is_system", "organization")
        read_only_fields = ("id", "is_system", "organization")

    def to_representation(self, instance):
        return RoleSerializer(instance, context=self.context).to_representation(instance)


class SetRolePermissionsSerializer(serializers.Serializer):
    permission_codes = serializers.ListField(child=serializers.CharField(), allow_empty=True)

    def validate_permission_codes(self, codes):
        caller = self.context["request"].user
        known = set(Permission.objects.filter(code__in=codes).values_list("code", flat=True))
        unknown = sorted(set(codes) - known)
        if unknown:
            raise serializers.ValidationError(f"Unknown permission code(s): {', '.join(unknown)}.")

        # A manager may configure roles only with capabilities they personally
        # hold. Otherwise users.manage would let HR create an all-powerful role
        # and then grant it to themselves or colleagues.
        if not caller.is_superuser:
            # Roles are reusable across branches, so changing a role's
            # permission set requires the caller to hold each permission
            # organization-wide, not merely at one branch.
            from .models import RolePermission, UserRole

            caller_role_ids = UserRole.objects.filter(
                user=caller, branch__isnull=True
            ).values_list("role_id", flat=True)
            allowed = set(
                RolePermission.objects.filter(role_id__in=caller_role_ids)
                .values_list("permission__code", flat=True)
            )
            forbidden = sorted(set(codes) - allowed)
            if forbidden:
                raise serializers.ValidationError(
                    {"permission_codes": (
                        "You cannot delegate permissions you do not hold: "
                        + ", ".join(forbidden)
                        + "."
                    )}
                )
        return codes


class UserSerializer(serializers.ModelSerializer):
    id = serializers.UUIDField(read_only=True, format="hex_verbose")
    organization = serializers.SerializerMethodField()
    cashier_station = serializers.SerializerMethodField()
    employee = serializers.SerializerMethodField()
    business_type = serializers.SerializerMethodField()
    default_branch = serializers.SerializerMethodField()
    roles = serializers.SerializerMethodField()
    branch_ids = serializers.SerializerMethodField()
    permissions = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = (
            "id", "username", "email", "first_name", "last_name",
            "organization", "business_type", "cashier_station", "employee", "default_branch",
            "roles", "branch_ids",
            "permissions", "is_active", "is_superuser", "email_verified",
        )
        read_only_fields = fields

    def get_organization(self, obj):
        return str(obj.organization_id) if obj.organization_id else None

    def get_cashier_station(self, obj):
        request = self.context.get("request")
        if not request or (request.user.is_authenticated and request.user != obj):
            return None
        employee = station(obj)
        if not employee:
            return None
        return {
            "branch": str(employee.branch_id),
            "unit": str(employee.assigned_unit_id),
            "unitName": employee.assigned_unit.name,
            "till": str(employee.assigned_till_id) if employee.assigned_till_id else None,
            "tillName": employee.assigned_till.name if employee.assigned_till_id else None,
            "restaurant": restaurant(employee),
        }

    def get_employee(self, obj):
        """Expose the signed-in user's inventory pairing identity."""
        request = self.context.get("request")
        if request and request.user.is_authenticated and request.user != obj:
            return None
        employee = (
            Employee.objects.filter(user=obj, deleted_at__isnull=True)
            .select_related("branch")
            .first()
        )
        if employee is None:
            return None
        return {
            "id": str(employee.pk),
            "name": employee.full_name,
            "status": employee.status,
            "branch": str(employee.branch_id) if employee.branch_id else None,
            "branch_name": employee.branch.name if employee.branch_id else "",
        }

    def get_business_type(self, obj):
        return obj.organization.business_type if obj.organization_id else None

    def get_default_branch(self, obj):
        return str(obj.default_branch_id) if obj.default_branch_id else None

    def get_roles(self, obj):
        return obj.role_names()

    def get_branch_ids(self, obj):
        return [str(access.branch_id) for access in obj.branch_access.all()]

    def get_permissions(self, obj):
        return sorted(permission_codes_for(obj))


class UserWriteSerializer(OrganizationScopedSerializerMixin, serializers.ModelSerializer):
    """Edit profile metadata only; password changes use the dedicated lifecycle endpoint."""

    organization_bound_fields = ("default_branch",)

    class Meta:
        model = User
        fields = (
            "id", "username", "email", "first_name", "last_name",
            "is_active", "default_branch",
        )
        read_only_fields = ("id",)

    def to_representation(self, instance):
        return UserSerializer(instance, context=self.context).to_representation(instance)

    def update(self, instance, validated_data):
        request = self.context.get("request")
        with transaction.atomic():
            before = snapshot(instance, SAFE_USER_FIELDS)
            user = super().update(instance, validated_data)
            record_audit(
                action="user.updated", entity_type="user", entity_id=user.pk,
                actor=request.user if request else None, request=request,
                before=before, after=snapshot(user, SAFE_USER_FIELDS),
            )
        return user


class RoleGrantSerializer(serializers.Serializer):
    role = serializers.CharField()
    branch = serializers.UUIDField(required=False, allow_null=True, default=None)


class RoleAssignmentSerializer(serializers.Serializer):
    roles = RoleGrantSerializer(many=True)

    def validate_roles(self, entries):
        caller = self.context["request"].user
        assignable = {role.name: role for role in Role.objects.visible_to(caller)}
        resolved, seen = [], set()
        for entry in entries:
            name = entry["role"]
            role = assignable.get(name)
            if role is None:
                raise serializers.ValidationError(f"'{name}' is not a role you can assign.")

            # Platform authority is never granted through ordinary staff
            # management. Django's is_superuser flag is the platform boundary.
            if role.name == "SUPER_ADMIN" and not caller.is_superuser:
                raise serializers.ValidationError(
                    "Only a platform super admin can grant the SUPER_ADMIN role."
                )
            if (
                role.organization_id not in (None, caller.organization_id)
                and not caller.is_superuser
            ):
                raise serializers.ValidationError("You cannot assign another organization's role.")

            if (
                role.is_system
                and name in {"WAITER", "KITCHEN_STAFF"}
                and not caller.is_superuser
                and (
                    caller.organization_id is None
                    or caller.organization.business_type not in {
                        Organization.BusinessType.RESTAURANT,
                        Organization.BusinessType.HYBRID,
                    }
                )
            ):
                raise serializers.ValidationError(
                    "Restaurant staff roles require a restaurant or hybrid business."
                )

            branch_id = entry["branch"]
            if branch_id is not None:
                in_organization = Branch.objects.filter(
                    pk=branch_id, organization_id=caller.organization_id
                ).exists()
                if not in_organization:
                    raise serializers.ValidationError(
                        f"Branch {branch_id} is not in your organization."
                    )

            # A branch-posted manager may not grant permissions at head-office
            # scope or at a branch they do not control.
            caller_branch_ids = set(caller.branch_access.values_list("branch_id", flat=True))
            if not caller.is_superuser and caller_branch_ids:
                if branch_id is None or branch_id not in caller_branch_ids:
                    raise serializers.ValidationError(
                        "You may assign roles only within your assigned branches."
                    )

            # HR may assign approved employee roles without personally
            # holding cashier/accounting permissions. The HR role is deliberately
            # limited to this allowlist; it cannot grant manager, owner, or
            # platform authority and cannot assign organization-created custom
            # roles. Owners and other managers are still bounded by the
            # permissions they hold in the target scope.
            caller_roles = set(caller.role_names()) if not caller.is_superuser else set()
            is_limited_hr = (
                "HR_MANAGER" in caller_roles
                and "ADMIN" not in caller_roles
                and "SUPER_ADMIN" not in caller_roles
                and not caller.is_superuser
            )
            hr_assignable_roles = {
                "MANAGER", "CASHIER", "SUPERVISOR",
                "INVENTORY_MANAGER", "STOREKEEPER", "ACCOUNTANT", "WAITER", "KITCHEN_STAFF",
            }
            if is_limited_hr:
                if role.organization_id is not None or name not in hr_assignable_roles:
                    raise serializers.ValidationError(
                        f"HR cannot assign the '{name}' role. Ask the business owner."
                    )
                if name == "MANAGER" and branch_id is None:
                    raise serializers.ValidationError(
                        "HR may assign MANAGER only to explicitly selected branch(es)."
                    )
            elif not caller.is_superuser:
                from .models import RolePermission, UserRole

                if branch_id is None:
                    caller_role_ids = UserRole.objects.filter(
                        user=caller, branch__isnull=True
                    ).values_list("role_id", flat=True)
                else:
                    caller_role_ids = UserRole.objects.filter(user=caller).filter(
                        Q(branch__isnull=True) | Q(branch_id=branch_id)
                    ).values_list("role_id", flat=True)
                caller_codes = set(
                    RolePermission.objects.filter(role_id__in=caller_role_ids)
                    .values_list("permission__code", flat=True)
                )
                role_codes = set(role.permissions.values_list("code", flat=True))
                forbidden = sorted(role_codes - caller_codes)
                if forbidden:
                    raise serializers.ValidationError(
                        f"You cannot delegate '{name}' because it includes permissions "
                        f"you do not hold in this scope: {', '.join(forbidden)}."
                    )

            key = (role.pk, branch_id)
            if key in seen:
                raise serializers.ValidationError(f"'{name}' is listed twice for the same scope.")
            seen.add(key)
            resolved.append({"role": role, "branch_id": branch_id})
        return resolved


class BranchAccessEntrySerializer(serializers.Serializer):
    branch = serializers.UUIDField()
    is_default = serializers.BooleanField(required=False, default=False)


class BranchAccessAssignmentSerializer(serializers.Serializer):
    branches = BranchAccessEntrySerializer(many=True)

    def validate_branches(self, entries):
        caller = self.context["request"].user
        organization_id = caller.organization_id
        resolved, seen, defaults = [], set(), 0
        for entry in entries:
            branch_id = entry["branch"]
            if branch_id in seen:
                raise serializers.ValidationError(f"Branch {branch_id} is listed twice.")
            seen.add(branch_id)
            if not Branch.objects.filter(
                pk=branch_id, organization_id=organization_id
            ).exists():
                raise serializers.ValidationError(
                    f"Branch {branch_id} is not in your organization."
                )
            caller_branch_ids = set(caller.branch_access.values_list("branch_id", flat=True))
            if not caller.is_superuser and caller_branch_ids and branch_id not in caller_branch_ids:
                raise serializers.ValidationError(
                    "You may assign staff only to your own branches."
                )
            if entry["is_default"]:
                defaults += 1
            resolved.append(entry)
        caller_branch_ids = set(caller.branch_access.values_list("branch_id", flat=True))
        if not caller.is_superuser and caller_branch_ids and not resolved:
            raise serializers.ValidationError(
                "You cannot remove all branch assignments from staff you manage."
            )
        if defaults > 1:
            raise serializers.ValidationError("Only one branch may be the default.")
        return resolved


class SetPasswordSerializer(serializers.Serializer):
    password = serializers.CharField(write_only=True, trim_whitespace=False)

    def validate_password(self, value):
        validate_password(value)
        return value


class AuditLogSerializer(serializers.ModelSerializer):
    actor_name = serializers.ReadOnlyField(source="actor.username")
    branch_name = serializers.ReadOnlyField(source="branch.name")

    class Meta:
        model = AuditLog
        fields = (
            "id", "created_at", "action", "entity_type", "entity_id",
            "actor", "actor_name", "branch", "branch_name", "before",
            "after", "ip_address", "attempted_username",
        )
        read_only_fields = fields


class EmployeeSerializer(OrganizationScopedSerializerMixin, serializers.ModelSerializer):
    full_name = serializers.CharField(read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    role_name = serializers.CharField(source="role.name", read_only=True)
    user_username = serializers.CharField(source="user.username", read_only=True)
    assigned_unit_name = serializers.ReadOnlyField(source="assigned_unit.name")
    assigned_till_name = serializers.ReadOnlyField(source="assigned_till.name")
    organization_bound_fields = ("branch", "user", "assigned_unit", "assigned_till")
    create_login = serializers.BooleanField(write_only=True, required=False, default=False)
    username = serializers.CharField(write_only=True, required=False, max_length=150)
    password = serializers.CharField(
        write_only=True, required=False, trim_whitespace=False, max_length=256
    )

    class Meta:
        model = Employee
        fields = (
            "id",
            "organization",
            "employee_number",
            "assigned_unit",
            "assigned_till",
            "assigned_unit_name",
            "assigned_till_name",
            "first_name",
            "last_name",
            "full_name",
            "phone",
            "email",
            "branch",
            "branch_name",
            "role",
            "role_name",
            "user",
            "user_username",
            "status",
            "start_date",
            "notes",
            "create_login",
            "username",
            "password",
            "created_at",
            "updated_at",
        )
        read_only_fields = (
            "id",
            "organization",
            "employee_number",
            "full_name",
            "branch_name",
            "role_name",
            "user_username",
            "created_at",
            "updated_at",
        )

    def validate_username(self, value):
        username = User.normalize_username(value)
        User._meta.get_field("username").clean(username, None)
        if User.objects.filter(username__iexact=username).exists():
            raise serializers.ValidationError("That username is already in use.")
        return username

    def validate_status(self, value):
        if value not in Employee.Status.values:
            raise serializers.ValidationError("Unknown employment status.")
        return value

    def validate(self, attrs):
        attrs = super().validate(attrs)
        request = self.context.get("request")
        caller = getattr(request, "user", None)
        organization_id = getattr(caller, "organization_id", None)
        role = attrs.get("role", getattr(self.instance, "role", None))
        if (
            role
            and not getattr(caller, "is_superuser", False)
            and role.organization_id not in (None, organization_id)
        ):
            raise serializers.ValidationError(
                {
                    "role": (
                        "You can only assign a role from your own organization "
                        "or a system role."
                    )
                }
            )

        if "user" in attrs and attrs["user"] != getattr(self.instance, "user", None):
            raise serializers.ValidationError({"user": "Login links cannot be reassigned here."})

        previous = self.instance
        unit = attrs.get("assigned_unit", getattr(previous, "assigned_unit", None))
        till = attrs.get("assigned_till", getattr(previous, "assigned_till", None))
        branch = attrs.get("branch", getattr(previous, "branch", None))
        assigned = previous and previous.assigned_unit_id
        if assigned and not unit:
            raise serializers.ValidationError("Choose a department for this cashier.")
        if unit or till:
            if not unit or not branch or not role or role.name != "CASHIER":
                raise serializers.ValidationError("Choose a cashier, branch and department.")
            if previous and previous.user_id and (
                previous.branch_id != branch.pk or previous.role_id != role.pk
            ):
                raise serializers.ValidationError("Linked branch and role cannot change here.")
            changed = not assigned or (
                previous.assigned_unit_id != unit.pk
                or previous.assigned_till_id != (till.pk if till else None)
            )
            if changed:
                if not branch.is_active or any(
                    not item.is_active or item.branch_id != branch.pk
                    or item.organization_id != branch.organization_id
                    for item in (unit, till) if item is not None
                ):
                    raise serializers.ValidationError("Use active choices at this branch.")
                if previous and previous.user_id:
                    if CashSession.objects.filter(
                        opened_by_id=previous.user_id, status=CashSession.Status.OPEN
                    ).exists():
                        raise serializers.ValidationError("Close the shift before reassignment.")
        elif (
            attrs.get("create_login") and role and role.name == "CASHIER"
            and branch and branch.organization.business_type == "HYBRID"
        ):
            raise serializers.ValidationError("Choose a department for this cashier.")

        direct = "username" in attrs or "password" in attrs
        if direct and not attrs.get("create_login"):
            raise serializers.ValidationError(
                {"create_login": "Credentials are only accepted when creating a login."}
            )
        if attrs.get("create_login"):
            if self.instance is not None:
                raise serializers.ValidationError(
                    {"create_login": "Create a login only with a new employee."}
                )
            if attrs.get("status", Employee.Status.ACTIVE) != Employee.Status.ACTIVE:
                raise serializers.ValidationError({"status": "Only active staff can get a login."})
            branch = attrs.get("branch")
            if direct:
                if not attrs.get("username") or not attrs.get("password"):
                    raise serializers.ValidationError(
                        {"create_login": "Enter both a username and a password."}
                    )
                if branch is None:
                    raise serializers.ValidationError({"branch": "Choose an active branch."})
                candidate = User(
                    username=attrs["username"],
                    first_name=attrs["first_name"],
                    last_name=attrs["last_name"],
                )
                try:
                    validate_password(attrs["password"], user=candidate)
                except DjangoValidationError as error:
                    raise serializers.ValidationError({"password": error.messages}) from error
            else:
                # Older API clients can still request an email-only invitation.
                email = attrs.get("email")
                if not email:
                    raise serializers.ValidationError(
                        {"create_login": "Provide a username and password to create a login."}
                    )
                if User.objects.filter(email__iexact=email).exists():
                    raise serializers.ValidationError(
                        {"email": "A ZenPOS account already uses this email address."}
                    )
            if role is None:
                raise serializers.ValidationError({"role": "Choose a role for this login."})
            if branch is not None and not branch.is_active:
                raise serializers.ValidationError({"branch": "Choose an active branch."})
            if not getattr(caller, "is_superuser", False) and (
                role.name == "SUPER_ADMIN" or getattr(caller, "organization_id", None) is None
            ):
                raise serializers.ValidationError({"role": "This role cannot be assigned."})
            # Both login methods grant a UserRole, so they must enforce the
            # same delegation rules as set-roles, including HR and business mode.
            assignment = RoleAssignmentSerializer(
                data={"roles": [{"role": role.name, "branch": branch.pk if branch else None}]},
                context=self.context,
            )
            assignment.is_valid(raise_exception=True)
            if assignment.validated_data["roles"][0]["role"].pk != role.pk:
                raise serializers.ValidationError({"role": "Choose an unambiguous role."})
        return attrs

    def _reserve_station(self, data):
        unit = data.get("assigned_unit", getattr(self.instance, "assigned_unit", None))
        till = data.get("assigned_till", getattr(self.instance, "assigned_till", None))
        status = data.get("status", getattr(self.instance, "status", Employee.Status.ACTIVE))
        if not unit or not till or status != Employee.Status.ACTIVE:
            return
        # Serialize assignments so concurrent managers cannot mix departments
        # on one register. Multiple cashiers can still share it across shifts.
        Till.objects.select_for_update().get(pk=till.pk)
        others = Employee.objects.filter(assigned_till=till, status=Employee.Status.ACTIVE)
        if self.instance:
            others = others.exclude(pk=self.instance.pk)
        if others.exclude(assigned_unit=unit).exists():
            raise serializers.ValidationError({"assigned_till": "Till used by another department."})

    @transaction.atomic
    def update(self, instance, validated_data):
        # Serialize station changes with the opening of a cashier's shift.
        instance = Employee.objects.select_for_update().get(pk=instance.pk)
        self.instance = instance
        if instance.user_id and any(
            key in validated_data and getattr(instance, key) != validated_data[key]
            for key in ("assigned_unit", "assigned_till")
        ) and CashSession.objects.filter(
            opened_by_id=instance.user_id, status=CashSession.Status.OPEN
        ).exists():
            raise serializers.ValidationError("Close the shift before reassignment.")
        self._reserve_station(validated_data)
        return super().update(instance, validated_data)

    @transaction.atomic
    def create(self, validated_data):
        self._reserve_station(validated_data)
        create_login = validated_data.pop("create_login", False)
        username = validated_data.pop("username", None)
        password = validated_data.pop("password", None)
        employee = super().create(validated_data)
        if not create_login:
            return employee

        direct = password is not None
        if not direct:
            base = slugify(employee.email.split("@", 1)[0]).replace("-", "_")[:140] or "staff"
            username = base
            suffix = 1
            while User.objects.filter(username__iexact=username).exists():
                username = f"{base}_{suffix}"
                suffix += 1

        # Internal logins follow owner provisioning. A contact address on an
        # employee record is not proof of control of a recovery or Google account.
        user = User.objects.create_user(
            username=username,
            email="" if direct else employee.email.strip().lower(),
            password=password,
            first_name=employee.first_name,
            last_name=employee.last_name,
            organization=employee.organization,
            default_branch=employee.branch,
            is_staff=not direct,
            email_verified=direct,
        )
        if employee.role:
            UserRole.objects.create(user=user, role=employee.role, branch=employee.branch)
        if employee.branch:
            UserBranchAccess.objects.create(user=user, branch=employee.branch, is_default=True)
        employee.user = user
        employee.save(update_fields=["user", "updated_at"])
        record_audit(
            action="staff.account_created" if direct else "staff.account_invited",
            entity_type="employee",
            entity_id=employee.pk,
            actor=self.context["request"].user,
            request=self.context["request"],
            after={"user_id": str(user.pk), "username": user.username, "email": user.email},
        )
        if not direct:
            from .auth_lifecycle import send_password_setup_email

            transaction.on_commit(lambda: send_password_setup_email(user))
        return employee


class AuditedTokenObtainPairSerializer(TokenObtainPairSerializer):
    def validate(self, attrs):
        data = super().validate(attrs)
        if self.user is not None and not self.user.email_verified:
            raise AuthenticationFailed("Verify your email address before signing in.")
        record_audit(
            action="auth.login", entity_type="user", entity_id=self.user.pk,
            actor=self.user, request=self.context.get("request"),
        )
        return data
