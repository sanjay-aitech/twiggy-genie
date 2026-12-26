ALTER TABLE public.carts
    ADD COLUMN IF NOT EXISTS additional_allergens JSON NOT NULL DEFAULT '[]'::json;
ALTER TABLE public.carts
    ADD COLUMN IF NOT EXISTS requested_budget INTEGER;

ALTER TABLE public.orders
    ADD COLUMN IF NOT EXISTS delivery_address TEXT;
ALTER TABLE public.orders
    ADD COLUMN IF NOT EXISTS eta_minutes INTEGER;
