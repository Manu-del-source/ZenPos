"""Protect split-bill allocations and totals with PostgreSQL triggers.

The migration never rewrites existing restaurant data. New or changed writes
are checked at statement time for row-local invariants and at transaction
commit for exact quantities, cent allocations, and bill/order totals. Existing
inconsistencies remain visible to the read-only split-bill checker.
"""

from django.db import migrations


FUNCTIONS = (
    """
    CREATE OR REPLACE FUNCTION sales_guard_restaurant_bill_item()
    RETURNS trigger
    LANGUAGE plpgsql
    AS $$
    DECLARE
        v_bill_order uuid;
        v_item_order uuid;
        v_old_bill_order uuid;
        v_old_item_order uuid;
        v_item_quantity integer;
        v_item_status varchar(12);
        v_allocated bigint;
        v_excluded_id bigint;
    BEGIN
        IF TG_OP <> 'INSERT' THEN
            SELECT order_id INTO v_old_bill_order
            FROM sales_restaurantbill
            WHERE id = OLD.bill_id;
            SELECT order_id INTO v_old_item_order
            FROM sales_restaurantorderitem
            WHERE id = OLD.order_item_id;
        END IF;
        IF TG_OP <> 'DELETE' THEN
            SELECT order_id INTO v_bill_order
            FROM sales_restaurantbill
            WHERE id = NEW.bill_id;
            SELECT order_id INTO v_item_order
            FROM sales_restaurantorderitem
            WHERE id = NEW.order_item_id;
        END IF;

        -- All mutations for one order use the same parent-row lock. Lock old
        -- and new parents in UUID order if an allocation is being moved.
        PERFORM 1
        FROM sales_restaurantorder
        WHERE id IN (
            v_old_bill_order, v_old_item_order, v_bill_order, v_item_order
        )
        ORDER BY id
        FOR UPDATE;

        IF TG_OP = 'DELETE' THEN
            RETURN OLD;
        END IF;

        -- Re-read after obtaining the parent lock so a concurrent item/order
        -- edit cannot leave this guard using a stale quantity or status.
        SELECT order_id INTO v_bill_order
        FROM sales_restaurantbill
        WHERE id = NEW.bill_id;
        SELECT order_id, quantity, preparation_status
        INTO v_item_order, v_item_quantity, v_item_status
        FROM sales_restaurantorderitem
        WHERE id = NEW.order_item_id;

        IF v_bill_order IS NULL OR v_item_order IS NULL THEN
            RAISE EXCEPTION 'Split bill allocation references a missing parent row.'
                USING ERRCODE = '23503';
        END IF;
        IF v_bill_order <> v_item_order THEN
            RAISE EXCEPTION 'Split bill item and source order item must belong to the same order.'
                USING ERRCODE = '23514';
        END IF;
        IF v_item_status = 'CANCELLED' THEN
            RAISE EXCEPTION 'Cancelled restaurant order items cannot be allocated to a bill.'
                USING ERRCODE = '23514';
        END IF;
        IF NEW.quantity <= 0 THEN
            RAISE EXCEPTION 'Split bill item quantity must be positive.'
                USING ERRCODE = '23514';
        END IF;
        IF NEW.subtotal < 0 OR NEW.tax_amount < 0 OR NEW.amount < 0
           OR NEW.amount <> NEW.subtotal + NEW.tax_amount THEN
            RAISE EXCEPTION 'Split bill item monetary values are inconsistent.'
                USING ERRCODE = '23514';
        END IF;

        v_excluded_id := NULL;
        IF TG_OP = 'UPDATE' THEN
            v_excluded_id := OLD.id;
        END IF;
        SELECT COALESCE(SUM(quantity), 0)::bigint INTO v_allocated
        FROM sales_restaurantbillitem
        WHERE order_item_id = NEW.order_item_id
          AND (v_excluded_id IS NULL OR id <> v_excluded_id);

        IF v_allocated + NEW.quantity > v_item_quantity THEN
            RAISE EXCEPTION 'Split bill allocations exceed the active order item quantity.'
                USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END;
    $$;
    """,
    """
    CREATE OR REPLACE FUNCTION sales_guard_restaurant_bill_change()
    RETURNS trigger
    LANGUAGE plpgsql
    AS $$
    DECLARE
        v_old_order_id uuid;
        v_new_order_id uuid;
    BEGIN
        IF TG_OP <> 'INSERT' THEN
            v_old_order_id := OLD.order_id;
        END IF;
        IF TG_OP <> 'DELETE' THEN
            v_new_order_id := NEW.order_id;
        END IF;

        PERFORM 1
        FROM sales_restaurantorder
        WHERE id IN (v_old_order_id, v_new_order_id)
        ORDER BY id
        FOR UPDATE;

        IF TG_OP = 'UPDATE' AND OLD.order_id IS DISTINCT FROM NEW.order_id
           AND EXISTS (
                SELECT 1
                FROM sales_restaurantbillitem bi
                JOIN sales_restaurantorderitem oi ON oi.id = bi.order_item_id
                WHERE bi.bill_id = OLD.id
                  AND oi.order_id <> NEW.order_id
           ) THEN
            RAISE EXCEPTION 'A bill cannot be moved away from its allocated order items.'
                USING ERRCODE = '23514';
        END IF;

        IF TG_OP = 'DELETE' THEN
            RETURN OLD;
        END IF;
        RETURN NEW;
    END;
    $$;
    """,
    """
    CREATE OR REPLACE FUNCTION sales_guard_restaurant_order_item_change()
    RETURNS trigger
    LANGUAGE plpgsql
    AS $$
    DECLARE
        v_old_order_id uuid;
        v_new_order_id uuid;
    BEGIN
        IF TG_OP <> 'INSERT' THEN
            v_old_order_id := OLD.order_id;
        END IF;
        IF TG_OP <> 'DELETE' THEN
            v_new_order_id := NEW.order_id;
        END IF;

        PERFORM 1
        FROM sales_restaurantorder
        WHERE id IN (v_old_order_id, v_new_order_id)
        ORDER BY id
        FOR UPDATE;

        IF TG_OP = 'UPDATE' AND OLD.order_id IS DISTINCT FROM NEW.order_id
           AND EXISTS (
                SELECT 1
                FROM sales_restaurantbillitem bi
                JOIN sales_restaurantbill b ON b.id = bi.bill_id
                WHERE bi.order_item_id = OLD.id
                  AND b.order_id <> NEW.order_id
           ) THEN
            RAISE EXCEPTION 'An allocated order item cannot be moved away from its bills.'
                USING ERRCODE = '23514';
        END IF;

        IF TG_OP = 'DELETE' THEN
            RETURN OLD;
        END IF;
        RETURN NEW;
    END;
    $$;
    """,
    """
    CREATE OR REPLACE FUNCTION sales_assert_restaurant_split_order(p_order_id uuid)
    RETURNS void
    LANGUAGE plpgsql
    AS $$
    DECLARE
        v_order_status varchar(12);
        v_order_subtotal numeric;
        v_order_tax numeric;
        v_order_total numeric;
        v_item_subtotal numeric;
        v_item_tax numeric;
        v_bill_subtotal numeric;
        v_bill_tax numeric;
        v_bill_total numeric;
    BEGIN
        IF p_order_id IS NULL THEN
            RETURN;
        END IF;

        SELECT status, subtotal_amount, tax_amount, total_amount
        INTO v_order_status, v_order_subtotal, v_order_tax, v_order_total
        FROM sales_restaurantorder
        WHERE id = p_order_id;
        IF NOT FOUND THEN
            RETURN;
        END IF;

        IF NOT EXISTS (
            SELECT 1 FROM sales_restaurantbill WHERE order_id = p_order_id
        ) THEN
            RETURN;
        END IF;

        PERFORM 1 FROM sales_restaurantorder WHERE id = p_order_id FOR UPDATE;
        IF v_order_status <> 'SERVED' THEN
            RAISE EXCEPTION 'Only served orders may retain split bills.'
                USING ERRCODE = '23514';
        END IF;

        IF EXISTS (
            SELECT 1
            FROM sales_restaurantbillitem bi
            JOIN sales_restaurantbill b ON b.id = bi.bill_id
            JOIN sales_restaurantorderitem oi ON oi.id = bi.order_item_id
            WHERE b.order_id = p_order_id
              AND oi.order_id <> p_order_id
        ) THEN
            RAISE EXCEPTION 'A split bill item references a different order.'
                USING ERRCODE = '23514';
        END IF;

        IF EXISTS (
            SELECT 1
            FROM sales_restaurantorderitem oi
            LEFT JOIN (
                SELECT bi.order_item_id, SUM(bi.quantity)::bigint AS allocated
                FROM sales_restaurantbillitem bi
                JOIN sales_restaurantbill b ON b.id = bi.bill_id
                WHERE b.order_id = p_order_id
                GROUP BY bi.order_item_id
            ) allocation ON allocation.order_item_id = oi.id
            WHERE oi.order_id = p_order_id
              AND (
                    (oi.preparation_status = 'CANCELLED'
                     AND COALESCE(allocation.allocated, 0) <> 0)
                 OR (oi.preparation_status <> 'CANCELLED'
                     AND COALESCE(allocation.allocated, 0) <> oi.quantity)
              )
        ) THEN
            RAISE EXCEPTION 'Every active split order item must be allocated exactly once by quantity.'
                USING ERRCODE = '23514';
        END IF;

        IF EXISTS (
            SELECT 1
            FROM sales_restaurantorderitem
            WHERE order_id = p_order_id
              AND preparation_status <> 'CANCELLED'
              AND (quantity <= 0 OR unit_price < 0 OR subtotal < 0 OR tax_amount < 0)
        ) THEN
            RAISE EXCEPTION 'An active restaurant order item has invalid quantity or money.'
                USING ERRCODE = '23514';
        END IF;

        SELECT COALESCE(SUM(subtotal), 0), COALESCE(SUM(tax_amount), 0)
        INTO v_item_subtotal, v_item_tax
        FROM sales_restaurantorderitem
        WHERE order_id = p_order_id AND preparation_status <> 'CANCELLED';
        IF v_order_subtotal <> v_item_subtotal
           OR v_order_tax <> v_item_tax
           OR v_order_total <> v_item_subtotal + v_item_tax THEN
            RAISE EXCEPTION 'Restaurant order totals do not match active order items.'
                USING ERRCODE = '23514';
        END IF;

        IF EXISTS (
            SELECT 1
            FROM sales_restaurantbill b
            LEFT JOIN sales_restaurantbillitem bi ON bi.bill_id = b.id
            WHERE b.order_id = p_order_id
            GROUP BY b.id, b.subtotal, b.tax_amount, b.amount
            HAVING b.subtotal <> COALESCE(SUM(bi.subtotal), 0)
                OR b.tax_amount <> COALESCE(SUM(bi.tax_amount), 0)
                OR b.amount <> COALESCE(SUM(bi.amount), 0)
                OR b.amount <> b.subtotal + b.tax_amount
        ) THEN
            RAISE EXCEPTION 'Restaurant bill totals do not match bill item totals.'
                USING ERRCODE = '23514';
        END IF;

        -- Match the Python largest-remainder allocator using integer cents,
        -- source-item quantities, and stable bill position for tie-breaking.
        IF EXISTS (
            WITH item_floors AS (
                SELECT
                    bi.id,
                    oi.id AS order_item_id,
                    b.position,
                    FLOOR(oi.subtotal * 100) AS subtotal_cents,
                    FLOOR(oi.tax_amount * 100) AS tax_cents,
                    SUM(bi.quantity) OVER (PARTITION BY oi.id) AS total_quantity,
                    FLOOR(
                        (oi.subtotal * 100 * bi.quantity)
                        / SUM(bi.quantity) OVER (PARTITION BY oi.id)
                    ) AS subtotal_floor_cents,
                    FLOOR(
                        (oi.tax_amount * 100 * bi.quantity)
                        / SUM(bi.quantity) OVER (PARTITION BY oi.id)
                    ) AS tax_floor_cents,
                    oi.subtotal * 100 * bi.quantity
                        / SUM(bi.quantity) OVER (PARTITION BY oi.id)
                        - FLOOR(
                            oi.subtotal * 100 * bi.quantity
                            / SUM(bi.quantity) OVER (PARTITION BY oi.id)
                        ) AS subtotal_fraction,
                    oi.tax_amount * 100 * bi.quantity
                        / SUM(bi.quantity) OVER (PARTITION BY oi.id)
                        - FLOOR(
                            oi.tax_amount * 100 * bi.quantity
                            / SUM(bi.quantity) OVER (PARTITION BY oi.id)
                        ) AS tax_fraction
                FROM sales_restaurantbillitem bi
                JOIN sales_restaurantbill b ON b.id = bi.bill_id
                JOIN sales_restaurantorderitem oi ON oi.id = bi.order_item_id
                WHERE b.order_id = p_order_id
                  AND oi.order_id = p_order_id
                  AND oi.preparation_status <> 'CANCELLED'
            ), ranked_floors AS (
                SELECT
                    *,
                    subtotal_cents - SUM(subtotal_floor_cents)
                        OVER (PARTITION BY order_item_id) AS subtotal_cents_left,
                    tax_cents - SUM(tax_floor_cents)
                        OVER (PARTITION BY order_item_id) AS tax_cents_left,
                    ROW_NUMBER() OVER (
                        PARTITION BY order_item_id
                        ORDER BY subtotal_fraction DESC, position, id
                    ) AS subtotal_rank,
                    ROW_NUMBER() OVER (
                        PARTITION BY order_item_id
                        ORDER BY tax_fraction DESC, position, id
                    ) AS tax_rank
                FROM item_floors
            )
            SELECT 1
            FROM ranked_floors rf
            JOIN sales_restaurantbillitem bi ON bi.id = rf.id
            WHERE bi.subtotal <> (
                    rf.subtotal_floor_cents
                    + CASE WHEN rf.subtotal_rank <= rf.subtotal_cents_left THEN 1 ELSE 0 END
                ) / 100.0
               OR bi.tax_amount <> (
                    rf.tax_floor_cents
                    + CASE WHEN rf.tax_rank <= rf.tax_cents_left THEN 1 ELSE 0 END
                ) / 100.0
        ) THEN
            RAISE EXCEPTION 'Split bill item money is not the cent-exact source-item allocation.'
                USING ERRCODE = '23514';
        END IF;

        SELECT COALESCE(SUM(subtotal), 0), COALESCE(SUM(tax_amount), 0),
               COALESCE(SUM(amount), 0)
        INTO v_bill_subtotal, v_bill_tax, v_bill_total
        FROM sales_restaurantbill
        WHERE order_id = p_order_id;
        IF v_bill_subtotal <> v_order_subtotal
           OR v_bill_tax <> v_order_tax
           OR v_bill_total <> v_order_total THEN
            RAISE EXCEPTION 'Split bill totals do not equal the restaurant order totals.'
                USING ERRCODE = '23514';
        END IF;

        IF EXISTS (
            SELECT 1
            FROM sales_restaurantbill b
            JOIN sales_sale s ON s.id = b.sale_id
            JOIN sales_restaurantorder o ON o.id = b.order_id
            WHERE b.order_id = p_order_id
              AND (
                    s.organization_id IS DISTINCT FROM o.organization_id
                 OR s.branch_id IS DISTINCT FROM o.branch_id
                 OR s.business_unit_id IS DISTINCT FROM o.business_unit_id
                 OR s.total_amount <> b.amount
                 OR s.tax_amount <> b.tax_amount
              )
        ) THEN
            RAISE EXCEPTION 'A split bill sale does not agree with its bill and order scope.'
                USING ERRCODE = '23514';
        END IF;
    END;
    $$;
    """,
    """
    CREATE OR REPLACE FUNCTION sales_check_restaurant_split_change()
    RETURNS trigger
    LANGUAGE plpgsql
    AS $$
    DECLARE
        v_old_order_id uuid;
        v_new_order_id uuid;
    BEGIN
        IF TG_TABLE_NAME = 'sales_restaurantbill' THEN
            IF TG_OP <> 'INSERT' THEN
                v_old_order_id := OLD.order_id;
            END IF;
            IF TG_OP <> 'DELETE' THEN
                v_new_order_id := NEW.order_id;
            END IF;
        ELSIF TG_TABLE_NAME = 'sales_restaurantbillitem' THEN
            IF TG_OP <> 'INSERT' THEN
                SELECT order_id INTO v_old_order_id
                FROM sales_restaurantorderitem WHERE id = OLD.order_item_id;
            END IF;
            IF TG_OP <> 'DELETE' THEN
                SELECT order_id INTO v_new_order_id
                FROM sales_restaurantorderitem WHERE id = NEW.order_item_id;
            END IF;
        ELSIF TG_TABLE_NAME = 'sales_restaurantorderitem' THEN
            IF TG_OP <> 'INSERT' THEN
                v_old_order_id := OLD.order_id;
            END IF;
            IF TG_OP <> 'DELETE' THEN
                v_new_order_id := NEW.order_id;
            END IF;
        ELSIF TG_TABLE_NAME = 'sales_restaurantorder' THEN
            v_old_order_id := OLD.id;
            v_new_order_id := NEW.id;
        END IF;

        IF v_old_order_id IS NOT NULL THEN
            PERFORM sales_assert_restaurant_split_order(v_old_order_id);
        END IF;
        IF v_new_order_id IS NOT NULL
           AND v_new_order_id IS DISTINCT FROM v_old_order_id THEN
            PERFORM sales_assert_restaurant_split_order(v_new_order_id);
        END IF;
        RETURN NULL;
    END;
    $$;
    """,
)

ROW_GUARDS = (
    ("sales_rest_bill_item_guard", "sales_restaurantbillitem", "INSERT OR UPDATE OR DELETE", "sales_guard_restaurant_bill_item()"),
    ("sales_rest_bill_guard", "sales_restaurantbill", "INSERT OR UPDATE OR DELETE", "sales_guard_restaurant_bill_change()"),
    ("sales_rest_order_item_guard", "sales_restaurantorderitem", "INSERT OR UPDATE OR DELETE", "sales_guard_restaurant_order_item_change()"),
)

CONSTRAINT_TRIGGERS = (
    ("sales_rest_split_bill_check", "sales_restaurantbill", "INSERT OR UPDATE OR DELETE"),
    ("sales_rest_split_bill_item_check", "sales_restaurantbillitem", "INSERT OR UPDATE OR DELETE"),
    ("sales_rest_split_order_item_check", "sales_restaurantorderitem", "INSERT OR UPDATE OR DELETE"),
    ("sales_rest_split_order_update_check", "sales_restaurantorder", "UPDATE"),
)


def install_triggers(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    with schema_editor.connection.cursor() as cursor:
        for statement in FUNCTIONS:
            cursor.execute(statement)
        for name, table, events, function in ROW_GUARDS:
            cursor.execute(f'DROP TRIGGER IF EXISTS "{name}" ON "{table}"')
            cursor.execute(
                f'CREATE TRIGGER "{name}" BEFORE {events} ON "{table}" '
                f'FOR EACH ROW EXECUTE FUNCTION {function}'
            )
        for name, table, events in CONSTRAINT_TRIGGERS:
            cursor.execute(f'DROP TRIGGER IF EXISTS "{name}" ON "{table}"')
            cursor.execute(
                f'CREATE CONSTRAINT TRIGGER "{name}" AFTER {events} ON "{table}" '
                "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
                "EXECUTE FUNCTION sales_check_restaurant_split_change()"
            )


def remove_triggers(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    with schema_editor.connection.cursor() as cursor:
        for name, table, _events, _function in ROW_GUARDS:
            cursor.execute(f'DROP TRIGGER IF EXISTS "{name}" ON "{table}"')
        for name, table, _events in CONSTRAINT_TRIGGERS:
            cursor.execute(f'DROP TRIGGER IF EXISTS "{name}" ON "{table}"')
        cursor.execute("DROP FUNCTION IF EXISTS sales_check_restaurant_split_change()")
        cursor.execute("DROP FUNCTION IF EXISTS sales_assert_restaurant_split_order(uuid)")
        cursor.execute("DROP FUNCTION IF EXISTS sales_guard_restaurant_order_item_change()")
        cursor.execute("DROP FUNCTION IF EXISTS sales_guard_restaurant_bill_change()")
        cursor.execute("DROP FUNCTION IF EXISTS sales_guard_restaurant_bill_item()")


class Migration(migrations.Migration):
    dependencies = [("sales", "0015_saleitem_unit_allows_fraction")]

    operations = [migrations.RunPython(install_triggers, remove_triggers)]
