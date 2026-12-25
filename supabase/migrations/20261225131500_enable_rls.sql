ALTER TABLE public.users ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.users FROM anon, authenticated;

ALTER TABLE public.profiles ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.profiles FROM anon, authenticated;

ALTER TABLE public.tokens ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.tokens FROM anon, authenticated;

ALTER TABLE public.restaurants ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.restaurants FROM anon, authenticated;

ALTER TABLE public.dishes ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.dishes FROM anon, authenticated;

ALTER TABLE public.carts ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.carts FROM anon, authenticated;

ALTER TABLE public.cart_items ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.cart_items FROM anon, authenticated;

ALTER TABLE public.confirmations ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.confirmations FROM anon, authenticated;

ALTER TABLE public.orders ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.orders FROM anon, authenticated;

ALTER TABLE public.order_events ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.order_events FROM anon, authenticated;
