-- Демо: остатки, рекламные объекты и журнал хранятся в PostgreSQL.
CREATE TABLE IF NOT EXISTS demo_inventory (
    sku text PRIMARY KEY,
    ad_id text UNIQUE NOT NULL,
    revision bigint NOT NULL DEFAULT 1,
    total integer NOT NULL CHECK (total >= 0),
    reserved integer NOT NULL CHECK (reserved >= 0 AND reserved <= total),
    sale_price numeric(14,2) CHECK (sale_price >= 0),
    purchase_price numeric(14,2) CHECK (purchase_price >= 0),
    fees numeric(14,2) CHECK (fees >= 0),
    delivery numeric(14,2) CHECK (delivery >= 0),
    ad_cost numeric(14,2) CHECK (ad_cost >= 0),
    other_cost numeric(14,2) CHECK (other_cost >= 0),
    read_error boolean NOT NULL DEFAULT false
);
CREATE TABLE IF NOT EXISTS demo_ad (
    ad_id text PRIMARY KEY REFERENCES demo_inventory(ad_id),
    active boolean NOT NULL DEFAULT true
);
CREATE TABLE IF NOT EXISTS guard_state (
    sku text PRIMARY KEY REFERENCES demo_inventory(sku),
    zeros integer NOT NULL DEFAULT 0 CHECK (zeros BETWEEN 0 AND 2),
    last_seen timestamptz,
    paused_by_guard boolean NOT NULL DEFAULT false,
    approved_revision bigint,
    last_notice text
);
CREATE TABLE IF NOT EXISTS decision_log (
    id bigserial PRIMARY KEY,
    sku text NOT NULL REFERENCES demo_inventory(sku),
    revision bigint NOT NULL,
    observed_at timestamptz NOT NULL,
    available integer,
    margin_pct numeric,
    zero_streak integer NOT NULL,
    action text NOT NULL,
    reason text NOT NULL,
    ad_active boolean NOT NULL
);
CREATE TABLE IF NOT EXISTS notify_outbox (
    id bigserial PRIMARY KEY,
    message text NOT NULL,
    sent_at timestamptz
);
CREATE TABLE IF NOT EXISTS bot_cursor (
    id integer PRIMARY KEY CHECK (id = 1),
    update_offset bigint NOT NULL DEFAULT 0
);
INSERT INTO bot_cursor(id) VALUES (1) ON CONFLICT DO NOTHING;
-- Пример условных данных. Никаких обращений к реальному рекламному кабинету.
INSERT INTO demo_inventory(sku,ad_id,total,reserved,sale_price,purchase_price,fees,delivery,ad_cost,other_cost)
VALUES ('DEMO-001','AD-DEMO-001',5,0,1000,300,100,50,100,0),
       ('DEMO-002','AD-DEMO-002',3,0,1500,600,100,100,100,0)
ON CONFLICT DO NOTHING;
INSERT INTO demo_ad(ad_id) SELECT ad_id FROM demo_inventory ON CONFLICT DO NOTHING;
INSERT INTO guard_state(sku) SELECT sku FROM demo_inventory ON CONFLICT DO NOTHING;
