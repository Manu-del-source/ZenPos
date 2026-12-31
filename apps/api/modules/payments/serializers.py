import re
from decimal import Decimal

from rest_framework import serializers

from modules.core.serializers import OrganizationScopedSerializerMixin
from modules.sales.models import Sale

from .models import Payment, PaymentAttempt
from .services import outstanding_for


class PaymentAttemptSerializer(serializers.ModelSerializer):
    class Meta:
        model = PaymentAttempt
        fields = (
            "id",
            "attempt_number",
            "provider",
            "provider_amount",
            "status",
            "error",
            "created_at",
        )


class PaymentSerializer(serializers.ModelSerializer):
    """Read-only surface for payment status polling from the POS."""

    attempts = PaymentAttemptSerializer(many=True, read_only=True)
    sale_number = serializers.ReadOnlyField(source="sale.sale_number")
    manual_confirmation = serializers.SerializerMethodField()
    manual_shortcode = serializers.ReadOnlyField(
        source="manual_mpesa_account.shortcode", allow_null=True,
    )
    transaction_reference = serializers.ReadOnlyField(source="provider_reference")
    received_by_name = serializers.ReadOnlyField(source="received_by.username")
    branch = serializers.ReadOnlyField(source="sale.branch_id")
    branch_name = serializers.ReadOnlyField(source="sale.branch.name")
    till = serializers.ReadOnlyField(source="sale.till_id")
    shift = serializers.ReadOnlyField(source="sale.cash_session_id")
    cash_session = serializers.ReadOnlyField(source="sale.cash_session_id")

    def get_manual_confirmation(self, payment):
        return payment.is_manual_confirmation

    class Meta:
        model = Payment
        fields = (
            "id",
            "sale",
            "sale_number",
            "method",
            "amount",
            "currency",
            "status",
            "source",
            "provider_reference",
            "transaction_reference",
            "received_by",
            "received_by_name",
            "branch",
            "branch_name",
            "till",
            "shift",
            "cash_session",
            "manual_confirmation",
            "manual_shortcode",
            "manual_reconciled_at",
            "manual_reconciled_by",
            "attempts",
            "created_at",
        )
        read_only_fields = fields


class InitiatePaymentSerializer(OrganizationScopedSerializerMixin, serializers.Serializer):
    """Create a payment for an existing sale and start its provider exchange.

    The sale is the organization boundary: the caller's organization must own
    it, which is checked in ``validate_sale`` against the caller's tenant, so
    another shop's sale id is a validation error, not a payment.
    """

    organization_bound_fields = ()

    sale = serializers.PrimaryKeyRelatedField(queryset=Sale.objects.all())
    method = serializers.ChoiceField(choices=(Payment.Method.CASH, Payment.Method.MPESA))
    phone = serializers.RegexField(
        regex=r"^0(1|7)\d{8}$",
        required=False,
        allow_blank=False,
        help_text="Safaricom number, e.g. 0722000000. Required for MPESA.",
    )
    amount = serializers.DecimalField(
        max_digits=14,
        decimal_places=2,
        required=False,
        min_value=Decimal("0.01"),
        help_text=(
            "Cash legs only: how much of the outstanding balance this leg "
            "settles. Omit it to settle the whole remainder in cash. An "
            "M-Pesa leg is always charged the outstanding balance — the "
            "customer's phone is asked for what is left, not a client figure."
        ),
    )

    def validate_sale(self, sale):
        caller = self.request_user
        if caller is not None and caller.is_authenticated and not caller.is_superuser:
            if sale.organization_id != caller.organization_id:
                raise serializers.ValidationError(
                    "That record belongs to a different organization."
                )

            # The sale's branch must be one the caller is posted to, exactly as
            # the sales endpoint requires: paying another shop's sale would let
            # a cashier settle money they can neither see nor reconcile. A sale
            # with no branch at all (written before branches were recorded) is
            # not another shop's, so it stays payable.
            allowed = set(caller.branch_access.values_list("branch_id", flat=True))
            if allowed and sale.branch_id is not None and sale.branch_id not in allowed:
                raise serializers.ValidationError(
                    "That sale belongs to a branch you are not posted to."
                )

            if sale.status == Sale.Status.VOIDED:
                raise serializers.ValidationError("This sale has been voided.")

        return sale

    def validate(self, attrs):
        attrs = super().validate(attrs)
        method = attrs["method"]

        if method == Payment.Method.MPESA and not attrs.get("phone"):
            raise serializers.ValidationError(
                {"phone": "A customer phone number is required for an M-Pesa payment."}
            )
        if method == Payment.Method.CASH and attrs.get("phone"):
            raise serializers.ValidationError(
                {"phone": "A cash payment cannot have a phone number."}
            )

        sale = attrs["sale"]
        # A restaurant bill (whole order, split bill or split tender) keeps its
        # declared settlement shape. A plain CASH/MPESA bill accepts only its
        # own method; a SPLIT restaurant bill accepts both legs, each checked
        # against the outstanding balance by the server below.
        is_restaurant_bill = hasattr(sale, "restaurant_order") or hasattr(
            sale, "restaurant_bill"
        )
        if is_restaurant_bill and sale.payment_method != Sale.PaymentMethod.SPLIT:
            if method != sale.payment_method:
                raise serializers.ValidationError(
                    {"method": "Use the restaurant bill's original payment method."}
                )

        if attrs.get("amount") is not None and method != Payment.Method.CASH:
            raise serializers.ValidationError(
                {
                    "amount": (
                        "Only a cash leg takes an explicit amount; the M-Pesa "
                        "leg is charged the outstanding balance."
                    )
                }
            )

        # A sale is paid when its completed payments sum to the total; PENDING
        # legs count as unpaid — the money is not in yet.
        outstanding = outstanding_for(sale)
        if outstanding <= 0:
            raise serializers.ValidationError({"sale": "This sale is already fully paid."})
        if (
            method == Payment.Method.MPESA and is_restaurant_bill
            and sale.payment_method == Sale.PaymentMethod.MPESA
            and outstanding != outstanding.to_integral_value()
        ):
            raise serializers.ValidationError(
                {"sale": "STK requires a whole-shilling restaurant bill. Use manual M-Pesa."}
            )

        leg_amount = attrs.get("amount") or outstanding
        if leg_amount > outstanding:
            raise serializers.ValidationError(
                {"amount": (f"That amount exceeds the outstanding balance of {outstanding}.")}
            )

        # A split is declared at sale time. A sale that is not a split keeps
        # the single-payment contract: one live payment at a time. A failed
        # attempt does not count as live — a retry or a cash fallback is
        # still possible after a refused STK push.
        live = [
            payment
            for payment in sale.payments.all()
            if payment.status in (Payment.Status.PENDING, Payment.Status.COMPLETED)
        ]
        if sale.payment_method != Sale.PaymentMethod.SPLIT and live:
            raise serializers.ValidationError(
                {
                    "sale": (
                        "This sale is not a split sale; it already has a "
                        "live payment. Void the sale to start again."
                    )
                }
            )
        if method == Payment.Method.MPESA and any(
            payment.method == Payment.Method.MPESA for payment in live
        ):
            raise serializers.ValidationError(
                {"sale": "This sale already has an M-Pesa payment in flight or completed."}
            )

        return attrs

    def create(self, validated_data) -> Payment:
        """A payment leg: an explicit cash figure, or the outstanding balance.

        The amount comes from the sale's ledger, never from the client: this
        endpoint asks for what the sale still owes. A cash leg may settle part
        of it (a split); anything else settles the remainder. The view re-checks
        the balance under a sale lock before the row is written — validation
        here is the friendly fast path, the lock is the authority.
        """
        sale = validated_data["sale"]
        amount = validated_data.pop("amount", None)
        if amount is None:
            amount = outstanding_for(sale)
        return Payment.objects.create(
            sale=sale,
            method=validated_data["method"],
            amount=amount,
            status=validated_data.get("status", Payment.Status.PENDING),
            received_by=validated_data.get("received_by"),
            source=Payment.Source.API if validated_data["method"] == Payment.Method.MPESA else "",
        )


def normalize_manual_reference(value):
    reference = (value or "").strip().upper()
    if reference and not re.fullmatch(r"(?=.*[A-Z])(?=.*[0-9])[A-Z0-9]{8,20}", reference):
        raise serializers.ValidationError("Enter the M-Pesa receipt code, not a phone number.")
    return reference


class ManualMpesaSerializer(serializers.Serializer):
    sale = serializers.IntegerField(min_value=1)
    account = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    receipt = serializers.CharField(
        max_length=20, required=False, allow_blank=True, allow_null=True,
    )
    transaction_reference = serializers.CharField(
        max_length=20, required=False, allow_blank=True, allow_null=True, write_only=True,
    )
    reference = serializers.CharField(
        max_length=20, required=False, allow_blank=True, allow_null=True, write_only=True,
    )
    amount = serializers.DecimalField(max_digits=14, decimal_places=2, min_value=Decimal("0.01"))
    confirmed = serializers.BooleanField(required=False)

    def validate_receipt(self, value):
        return normalize_manual_reference(value)

    def validate_transaction_reference(self, value):
        return normalize_manual_reference(value)

    def validate_reference(self, value):
        return normalize_manual_reference(value)

    def validate(self, attrs):
        references = {
            attrs.get(key) for key in ("receipt", "transaction_reference", "reference")
            if attrs.get(key)
        }
        if len(references) > 1:
            raise serializers.ValidationError({"receipt": "Use one M-Pesa transaction reference."})
        attrs["receipt"] = next(iter(references), "")
        return attrs

    def validate_confirmed(self, value):
        # Old clients can still send true; checkout no longer requires this field.
        if not value:
            raise serializers.ValidationError("Do not submit a payment marked unconfirmed.")
        return value


class ManualMpesaReviewSerializer(serializers.Serializer):
    receipt = serializers.CharField(
        max_length=20, required=False, allow_blank=True, allow_null=True,
    )
    amount = serializers.DecimalField(max_digits=14, decimal_places=2, min_value=Decimal("0.01"))
    confirmed = serializers.BooleanField()

    def validate_receipt(self, value):
        return normalize_manual_reference(value)

    def validate_confirmed(self, value):
        if not value:
            raise serializers.ValidationError("Compare the merchant statement before confirming.")
        return value
