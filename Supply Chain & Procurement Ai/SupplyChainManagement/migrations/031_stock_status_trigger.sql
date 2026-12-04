-- Migration 031: Inventory Stock Status Changed Trigger (blocked / qc_hold increases)
-- Separated from 030_event_outbox.sql so it can be applied cleanly after evaluation sweeps finish.

CREATE OR REPLACE FUNCTION scm.fn_trg_inventory_stock_status_update() RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = scm, public
AS $$
DECLARE
    v_key TEXT;
BEGIN
    IF (COALESCE(NEW.blocked, 0) > COALESCE(OLD.blocked, 0))
       OR (COALESCE(NEW.qc_hold, 0) > COALESCE(OLD.qc_hold, 0)) THEN
        v_key := 'stock_status_changed:' || NEW.stock_id || ':' || txid_current()::text
                 || ':b=' || COALESCE(NEW.blocked, 0)::text || ':q=' || COALESCE(NEW.qc_hold, 0)::text;
        PERFORM scm.fn_enqueue_order_event(
            'stock_status_changed',
            NULL,
            'dataset',
            NEW.material_id,
            NEW.plant_id,
            v_key
        );
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_inventory_stock_status_after_update ON scm.inventory_stock;
CREATE TRIGGER trg_inventory_stock_status_after_update
    AFTER UPDATE ON scm.inventory_stock
    FOR EACH ROW
    EXECUTE FUNCTION scm.fn_trg_inventory_stock_status_update();
