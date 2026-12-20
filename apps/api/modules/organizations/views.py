from django.db import transaction
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import BasePermission
from rest_framework.response import Response

from modules.accounts.stations import station
from modules.core.audit import record_audit, snapshot

from .models import BusinessUnit, Organization
from .serializers import (
    BusinessUnitSerializer,
    OrganizationSerializer,
    PlatformOrganizationOnboardSerializer,
)
from .services import onboard_organization


class OrganizationViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    """Read and update your own organization."""

    serializer_class = OrganizationSerializer
    required_permissions_by_action = {
        "update": ("settings.manage",),
        "partial_update": ("settings.manage",),
    }

    def perform_update(self, serializer):
        with transaction.atomic():
            before = snapshot(serializer.instance)
            serializer.save()
            record_audit(
                action="organization.updated",
                entity_type="organization",
                entity_id=serializer.instance.pk,
                actor=self.request.user,
                request=self.request,
                before=before,
                after=snapshot(serializer.instance),
            )

    def get_queryset(self):
        user = self.request.user
        if getattr(user, "is_superuser", False):
            return Organization.objects.all()
        organization_id = getattr(user, "organization_id", None)
        if organization_id is None:
            return Organization.objects.none()
        return Organization.objects.filter(pk=organization_id)


class BusinessUnitViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    """Manage department workspaces without duplicating branch stock."""

    serializer_class = BusinessUnitSerializer
    required_permissions_by_action = {
        "create": ("settings.manage",),
        "update": ("settings.manage",),
        "partial_update": ("settings.manage",),
    }

    def get_queryset(self):
        user = self.request.user
        queryset = BusinessUnit.objects.select_related("organization", "branch")
        employee = station(user)
        if employee:
            queryset = queryset.filter(pk=employee.assigned_unit_id)
        branch_id = self.request.query_params.get("branch")
        if branch_id:
            queryset = queryset.filter(branch_id=branch_id)
        if getattr(user, "is_superuser", False):
            return queryset
        organization_id = getattr(user, "organization_id", None)
        if organization_id is None:
            return queryset.none()
        return queryset.filter(organization_id=organization_id)

    def perform_create(self, serializer):
        organization = (
            serializer.validated_data["branch"].organization
            if self.request.user.is_superuser
            else self.request.user.organization
        )
        serializer.save(organization=organization)


class IsPlatformStaff(BasePermission):
    """Platform endpoints answer to superusers only."""

    message = "Platform staff only."

    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated and request.user.is_superuser)


class PlatformOrganizationViewSet(mixins.CreateModelMixin, viewsets.GenericViewSet):
    """Opening and closing tenants: a platform-operator action (ADR-0022)."""

    permission_classes = (IsPlatformStaff,)
    queryset = Organization.objects.all()
    serializer_class = PlatformOrganizationOnboardSerializer

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        organization = onboard_organization(
            **serializer.validated_data, actor=request.user, request=request
        )
        return Response(
            OrganizationSerializer(organization, context=self.get_serializer_context()).data,
            status=status.HTTP_201_CREATED,
        )

    def _flip(self, request, is_active, audit_action):
        organization = self.get_object()
        if organization.is_active == is_active:
            state = "active" if is_active else "suspended"
            raise ValidationError({"detail": f"Organization is already {state}."})

        with transaction.atomic():
            before = snapshot(organization)
            organization.is_active = is_active
            organization.save(update_fields=["is_active", "updated_at"])
            record_audit(
                action=audit_action,
                entity_type="organization",
                entity_id=organization.pk,
                actor=request.user,
                request=request,
                before=before,
                after=snapshot(organization),
            )
        return Response(
            OrganizationSerializer(organization, context=self.get_serializer_context()).data
        )

    @action(detail=True, methods=["post"])
    def suspend(self, request, *args, **kwargs):
        return self._flip(request, is_active=False, audit_action="organization.suspended")

    @action(detail=True, methods=["post"])
    def activate(self, request, *args, **kwargs):
        return self._flip(request, is_active=True, audit_action="organization.activated")
