-- =============================================================================
-- Pokemon Card Marketplace & Price Comparison Platform — PostgreSQL Schema
-- Normalized 14-table 3NF/BCNF DDL (PostgreSQL 16+ compatible, no superuser extensions)
-- =============================================================================

-- -----------------------------------------------------------------------------
-- 1. card_sets
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS card_sets (
    set_id           SERIAL PRIMARY KEY,
    lang             VARCHAR(5) NOT NULL CHECK (lang IN ('EN','JP','TH','CN','KR')),
    set_code         VARCHAR(32) NOT NULL,
    set_name         VARCHAR(120) NOT NULL,
    set_name_en      VARCHAR(120),
    set_abbreviation VARCHAR(32),
    total_cards      INTEGER CHECK (total_cards IS NULL OR total_cards > 0),
    release_date     DATE,
    source           VARCHAR(40),
    UNIQUE (lang, set_code)
);

-- -----------------------------------------------------------------------------
-- 2. cards (NO cards.lang — derived via set_id; NO UNIQUE(set_id, card_number))
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cards (
    card_id           VARCHAR(40) PRIMARY KEY,
    set_id            INTEGER NOT NULL REFERENCES card_sets(set_id) ON DELETE RESTRICT,
    card_number       VARCHAR(24) NOT NULL,
    card_number_int   INTEGER,
    name_en           VARCHAR(120),
    name_ja           VARCHAR(120),
    name_th           VARCHAR(120),
    rarity            VARCHAR(40),
    image_url         TEXT,
    canonical_card_id VARCHAR(40) REFERENCES cards(card_id) ON DELETE SET NULL,
    CHECK (COALESCE(name_en, name_ja, name_th) IS NOT NULL)
);

-- -----------------------------------------------------------------------------
-- 3. pokemon_species
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS pokemon_species (
    species_code VARCHAR(10) PRIMARY KEY,
    dex_number   INTEGER UNIQUE,
    entity_kind  VARCHAR(10) NOT NULL CHECK (entity_kind IN ('pokemon','trainer')),
    name_en      VARCHAR(80) NOT NULL,
    name_ja      VARCHAR(80),
    name_romaji  VARCHAR(80),
    CHECK ((entity_kind = 'pokemon' AND dex_number IS NOT NULL)
        OR (entity_kind = 'trainer' AND dex_number IS NULL))
);

-- -----------------------------------------------------------------------------
-- 4. species_aliases
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS species_aliases (
    alias_id     SERIAL PRIMARY KEY,
    species_code VARCHAR(10) NOT NULL REFERENCES pokemon_species(species_code) ON DELETE CASCADE,
    lang         VARCHAR(5) NOT NULL CHECK (lang IN ('EN','JP','TH','RM')),
    alias_name   VARCHAR(80) NOT NULL,
    is_official  BOOLEAN NOT NULL DEFAULT FALSE,
    UNIQUE (species_code, lang, alias_name)
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_official_species_alias
    ON species_aliases (species_code, lang)
    WHERE is_official;

-- -----------------------------------------------------------------------------
-- 5. card_species
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS card_species (
    card_id      VARCHAR(40) NOT NULL REFERENCES cards(card_id) ON DELETE CASCADE,
    species_code VARCHAR(10) NOT NULL REFERENCES pokemon_species(species_code) ON DELETE CASCADE,
    PRIMARY KEY (card_id, species_code)
);

-- -----------------------------------------------------------------------------
-- 6. market_price_sources
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS market_price_sources (
    source_id        SERIAL PRIMARY KEY,
    source_code      VARCHAR(32) UNIQUE NOT NULL,
    source_name      VARCHAR(80) NOT NULL,
    base_url         TEXT,
    default_currency CHAR(3) NOT NULL CHECK (default_currency ~ '^[A-Z]{3}$')
);

-- -----------------------------------------------------------------------------
-- 7. market_prices
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS market_prices (
    price_id       BIGSERIAL PRIMARY KEY,
    card_id        VARCHAR(40) NOT NULL REFERENCES cards(card_id) ON DELETE CASCADE,
    source_id      INTEGER NOT NULL REFERENCES market_price_sources(source_id) ON DELETE RESTRICT,
    grading        VARCHAR(30) NOT NULL DEFAULT 'RAW',
    condition      VARCHAR(20) NOT NULL DEFAULT 'NM',
    price_original NUMERIC(12,2) NOT NULL CHECK (price_original > 0),
    currency       CHAR(3) NOT NULL CHECK (currency ~ '^[A-Z]{3}$'),
    price_thb      NUMERIC(12,2) NOT NULL CHECK (price_thb > 0),
    recorded_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (card_id, source_id, grading, condition, recorded_at)
);

-- -----------------------------------------------------------------------------
-- 8. facebook_groups
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS facebook_groups (
    group_id   VARCHAR(64) PRIMARY KEY,
    group_name VARCHAR(200) NOT NULL,
    group_url  TEXT UNIQUE NOT NULL,
    is_active  BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- -----------------------------------------------------------------------------
-- 9. fb_posts
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS fb_posts (
    post_id             VARCHAR(64) PRIMARY KEY,
    group_id            VARCHAR(64) NOT NULL REFERENCES facebook_groups(group_id) ON DELETE RESTRICT,
    post_url            TEXT NOT NULL,
    post_author         VARCHAR(120),
    post_text           TEXT,
    post_type           VARCHAR(24) CHECK (post_type IS NULL OR post_type IN (
                            'sale','f_sale','auction','wanted','price_check',
                            'admin_or_rules','unrelated','other','unknown'
                        )),
    price_location      VARCHAR(24),
    auction_end_at      TIMESTAMPTZ,
    first_seen_at       TIMESTAMPTZ NOT NULL,
    last_scraped_at     TIMESTAMPTZ,
    last_full_at        TIMESTAMPTZ,
    n_comments          INTEGER NOT NULL DEFAULT 0 CHECK (n_comments >= 0),
    fb_comment_count    INTEGER,
    feed_comment_count  INTEGER,
    img_version         SMALLINT NOT NULL DEFAULT 0,
    images_hidden_count SMALLINT NOT NULL DEFAULT 0,
    text_ok             BOOLEAN NOT NULL DEFAULT TRUE,
    is_unavailable      BOOLEAN NOT NULL DEFAULT FALSE,
    is_pilot            BOOLEAN NOT NULL DEFAULT FALSE
);

-- -----------------------------------------------------------------------------
-- 10. fb_comments
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS fb_comments (
    comment_key        VARCHAR(64) PRIMARY KEY,
    post_id            VARCHAR(64) NOT NULL REFERENCES fb_posts(post_id) ON DELETE CASCADE,
    fb_comment_id      VARCHAR(64),
    parent_comment_key VARCHAR(64),
    kind               VARCHAR(10) NOT NULL CHECK (kind IN ('comment','reply')),
    depth              SMALLINT NOT NULL DEFAULT 0 CHECK (depth >= 0),
    ord                INTEGER NOT NULL,
    author             VARCHAR(120),
    raw_label          TEXT,
    comment_text       TEXT,
    first_seen_at      TIMESTAMPTZ NOT NULL,
    last_seen_at       TIMESTAMPTZ NOT NULL,
    UNIQUE (post_id, comment_key),
    FOREIGN KEY (post_id, parent_comment_key)
        REFERENCES fb_comments(post_id, comment_key) ON DELETE SET NULL
);

-- -----------------------------------------------------------------------------
-- 11. media_assets
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS media_assets (
    asset_id    VARCHAR(64) PRIMARY KEY,
    post_id     VARCHAR(64) NOT NULL REFERENCES fb_posts(post_id) ON DELETE CASCADE,
    comment_key VARCHAR(64),
    owner_kind  VARCHAR(10) NOT NULL CHECK (owner_kind IN ('post','comment')),
    ord         INTEGER NOT NULL DEFAULT 0,
    storage_key TEXT NOT NULL,
    source_url  TEXT,
    width       INTEGER CHECK (width IS NULL OR width > 0),
    height      INTEGER CHECK (height IS NULL OR height > 0),
    UNIQUE (post_id, asset_id),
    CHECK ((owner_kind = 'post' AND comment_key IS NULL)
        OR (owner_kind = 'comment' AND comment_key IS NOT NULL)),
    FOREIGN KEY (post_id, comment_key)
        REFERENCES fb_comments(post_id, comment_key) ON DELETE CASCADE
);

-- -----------------------------------------------------------------------------
-- 12. marketplace_users (defined BEFORE card_listings)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS marketplace_users (
    user_id         SERIAL PRIMARY KEY,
    display_name    VARCHAR(120) NOT NULL,
    fb_profile_name VARCHAR(120),
    email           VARCHAR(160) UNIQUE,
    phone           VARCHAR(20),
    role            VARCHAR(20) NOT NULL DEFAULT 'member'
                        CHECK (role IN ('member','verified_seller','admin')),
    trust_score     NUMERIC(3,2) NOT NULL DEFAULT 5.00
                        CHECK (trust_score BETWEEN 0 AND 5),
    is_verified     BOOLEAN NOT NULL DEFAULT FALSE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- -----------------------------------------------------------------------------
-- 13. card_listings (NO seller_name — join fb_posts.post_author; NO UNIQUE(post_id, item_index))
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS card_listings (
    listing_id           BIGSERIAL PRIMARY KEY,
    listing_key          VARCHAR(64) UNIQUE NOT NULL,
    post_id              VARCHAR(64) NOT NULL REFERENCES fb_posts(post_id) ON DELETE CASCADE,
    comment_key          VARCHAR(64),
    card_id              VARCHAR(40) REFERENCES cards(card_id) ON DELETE SET NULL,
    primary_asset_id     VARCHAR(64),
    seller_user_id       INTEGER REFERENCES marketplace_users(user_id) ON DELETE SET NULL,
    item_label           VARCHAR(40),
    raw_name_text        VARCHAR(200),
    product_type         VARCHAR(24) NOT NULL DEFAULT 'single_or_unknown'
                             CHECK (product_type IN ('single_or_unknown','graded','sealed','sealed?','lot')),
    print_lang           VARCHAR(5) CHECK (print_lang IS NULL OR print_lang IN ('EN','JP','TH','CN','KR')),
    lang_source          VARCHAR(10) CHECK (lang_source IS NULL OR lang_source IN ('card','photo','text','guess')),
    grading              VARCHAR(30) NOT NULL DEFAULT 'RAW',
    card_number_raw      VARCHAR(24),
    price_thb            NUMERIC(12,2) CHECK (price_thb IS NULL OR price_thb >= 0),
    price_type           VARCHAR(20) NOT NULL CHECK (price_type IN (
                             'asking','starting_price','opening_bid','current_bid','final_bid','buy_offer'
                         )),
    status               VARCHAR(20) NOT NULL CHECK (status IN (
                             'available','reserved','sold','auction_open','auction_closed','wanted'
                         )),
    buyer_or_bidder_name VARCHAR(120),
    n_bids               INTEGER NOT NULL DEFAULT 0 CHECK (n_bids >= 0),
    extract_source       VARCHAR(24) CHECK (extract_source IS NULL OR extract_source IN (
                             'post_text','seller_comment','auction_item','post_auction'
                         )),
    evidence_text        TEXT,
    grid_slot            VARCHAR(16),
    crop_focus           JSONB,
    id_method            VARCHAR(20),
    id_score             INTEGER,
    id_version           SMALLINT,
    is_active            BOOLEAN NOT NULL DEFAULT TRUE,
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    FOREIGN KEY (post_id, comment_key)
        REFERENCES fb_comments(post_id, comment_key) ON DELETE SET NULL,
    FOREIGN KEY (post_id, primary_asset_id)
        REFERENCES media_assets(post_id, asset_id) ON DELETE SET NULL
);

-- -----------------------------------------------------------------------------
-- 14. escrow_orders
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS escrow_orders (
    order_id         BIGSERIAL PRIMARY KEY,
    listing_id       BIGINT NOT NULL REFERENCES card_listings(listing_id) ON DELETE RESTRICT,
    buyer_user_id    INTEGER NOT NULL REFERENCES marketplace_users(user_id) ON DELETE RESTRICT,
    seller_user_id   INTEGER NOT NULL REFERENCES marketplace_users(user_id) ON DELETE RESTRICT,
    agreed_price_thb NUMERIC(12,2) NOT NULL CHECK (agreed_price_thb > 0),
    escrow_fee_thb   NUMERIC(10,2) NOT NULL DEFAULT 0 CHECK (escrow_fee_thb >= 0),
    order_status     VARCHAR(24) NOT NULL DEFAULT 'pending_payment' CHECK (order_status IN (
                         'pending_payment','paid_in_escrow','shipped','delivered',
                         'completed','disputed','cancelled','refunded'
                     )),
    payment_gateway  VARCHAR(32),
    payment_token    VARCHAR(120),
    tracking_number  VARCHAR(64),
    buyer_rating     SMALLINT CHECK (buyer_rating IS NULL OR buyer_rating BETWEEN 1 AND 5),
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CHECK (buyer_user_id <> seller_user_id)
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_escrow_active_listing
    ON escrow_orders (listing_id)
    WHERE order_status NOT IN ('cancelled', 'refunded');

-- =============================================================================
-- Performance Indexes (15 required named indexes)
-- =============================================================================
CREATE INDEX IF NOT EXISTS ix_cards_set_num
    ON cards (set_id, card_number_int);

CREATE INDEX IF NOT EXISTS ix_cards_canonical
    ON cards (canonical_card_id)
    WHERE canonical_card_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_cards_name_en_lower
    ON cards (LOWER(name_en));

CREATE INDEX IF NOT EXISTS ix_cards_name_th_lower
    ON cards (LOWER(name_th));

CREATE INDEX IF NOT EXISTS ix_species_aliases_lower
    ON species_aliases (LOWER(alias_name));

CREATE INDEX IF NOT EXISTS ix_card_species_species
    ON card_species (species_code);

CREATE INDEX IF NOT EXISTS ix_market_prices_latest
    ON market_prices (card_id, source_id, grading, recorded_at DESC);

CREATE INDEX IF NOT EXISTS ix_posts_recheck
    ON fb_posts (first_seen_at DESC, last_scraped_at)
    WHERE NOT is_unavailable;

CREATE INDEX IF NOT EXISTS ix_comments_post_ord
    ON fb_comments (post_id, ord);

CREATE INDEX IF NOT EXISTS ix_media_post
    ON media_assets (post_id, ord);

CREATE INDEX IF NOT EXISTS ix_media_comment
    ON media_assets (post_id, comment_key)
    WHERE comment_key IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_listings_compare
    ON card_listings (card_id, print_lang, grading, status, price_thb)
    WHERE card_id IS NOT NULL AND is_active;

CREATE INDEX IF NOT EXISTS ix_listings_open_post
    ON card_listings (post_id)
    WHERE status IN ('available','auction_open') AND is_active;

CREATE INDEX IF NOT EXISTS ix_escrow_buyer
    ON escrow_orders (buyer_user_id, order_status);

CREATE INDEX IF NOT EXISTS ix_escrow_seller
    ON escrow_orders (seller_user_id, order_status);

-- =============================================================================
-- Analytical Views (3 required views)
-- =============================================================================

-- 1. Latest market price per (card_id, source_id, grading)
CREATE OR REPLACE VIEW v_latest_market_prices AS
SELECT DISTINCT ON (mp.card_id, mp.source_id, mp.grading)
    mp.price_id,
    mp.card_id,
    mp.source_id,
    mps.source_code,
    mps.source_name,
    mp.grading,
    mp.condition,
    mp.price_original,
    mp.currency,
    mp.price_thb,
    mp.recorded_at
FROM market_prices mp
JOIN market_price_sources mps ON mps.source_id = mp.source_id
ORDER BY mp.card_id, mp.source_id, mp.grading, mp.recorded_at DESC;

-- 2. Marketplace vs. reference market price comparison grouped by (card_id, print_lang, grading)
CREATE OR REPLACE VIEW v_card_price_comparison AS
WITH market_ref AS (
    SELECT
        card_id,
        grading,
        ROUND(AVG(price_thb), 2) AS market_price_thb
    FROM v_latest_market_prices
    GROUP BY card_id, grading
)
SELECT
    c.card_id,
    c.canonical_card_id,
    cs.set_code,
    cs.set_name_en,
    c.card_number,
    c.name_en,
    c.name_ja,
    c.name_th,
    cl.print_lang,
    cl.grading,
    COUNT(cl.listing_id) AS active_count,
    MIN(cl.price_thb) AS min_price_thb,
    ROUND(AVG(cl.price_thb), 2) AS avg_price_thb,
    MAX(cl.price_thb) AS max_price_thb,
    COALESCE(mr_direct.market_price_thb, mr_canon.market_price_thb) AS market_price_thb,
    ROUND(
        ((AVG(cl.price_thb) - COALESCE(mr_direct.market_price_thb, mr_canon.market_price_thb))
         / NULLIF(COALESCE(mr_direct.market_price_thb, mr_canon.market_price_thb), 0)) * 100,
        2
    ) AS diff_vs_market_pct
FROM card_listings cl
JOIN cards c ON c.card_id = cl.card_id
JOIN card_sets cs ON cs.set_id = c.set_id
LEFT JOIN market_ref mr_direct
    ON mr_direct.card_id = c.card_id AND mr_direct.grading = cl.grading
LEFT JOIN market_ref mr_canon
    ON mr_canon.card_id = c.canonical_card_id AND mr_canon.grading = cl.grading
WHERE cl.card_id IS NOT NULL
  AND cl.is_active
  AND cl.status IN ('available', 'auction_open')
  AND cl.price_thb IS NOT NULL
GROUP BY
    c.card_id,
    c.canonical_card_id,
    cs.set_code,
    cs.set_name_en,
    c.card_number,
    c.name_en,
    c.name_ja,
    c.name_th,
    cl.print_lang,
    cl.grading,
    COALESCE(mr_direct.market_price_thb, mr_canon.market_price_thb);

-- 3. Active listings priced strictly below reference market price
CREATE OR REPLACE VIEW v_active_deals_below_market AS
WITH market_ref AS (
    SELECT
        card_id,
        grading,
        ROUND(AVG(price_thb), 2) AS market_price_thb
    FROM v_latest_market_prices
    GROUP BY card_id, grading
)
SELECT
    cl.listing_id,
    cl.listing_key,
    cl.post_id,
    fp.post_url,
    fp.post_author AS seller_name,
    c.card_id,
    c.canonical_card_id,
    cs.set_code,
    c.card_number,
    c.name_en,
    c.name_ja,
    c.name_th,
    cl.print_lang,
    cl.grading,
    cl.status,
    cl.price_type,
    cl.price_thb,
    COALESCE(mr_direct.market_price_thb, mr_canon.market_price_thb) AS market_price_thb,
    (COALESCE(mr_direct.market_price_thb, mr_canon.market_price_thb) - cl.price_thb) AS discount_thb,
    ROUND(
        ((COALESCE(mr_direct.market_price_thb, mr_canon.market_price_thb) - cl.price_thb)
         / NULLIF(COALESCE(mr_direct.market_price_thb, mr_canon.market_price_thb), 0)) * 100,
        2
    ) AS discount_pct,
    cl.updated_at
FROM card_listings cl
JOIN fb_posts fp ON fp.post_id = cl.post_id
JOIN cards c ON c.card_id = cl.card_id
JOIN card_sets cs ON cs.set_id = c.set_id
LEFT JOIN market_ref mr_direct
    ON mr_direct.card_id = c.card_id AND mr_direct.grading = cl.grading
LEFT JOIN market_ref mr_canon
    ON mr_canon.card_id = c.canonical_card_id AND mr_canon.grading = cl.grading
WHERE cl.is_active
  AND cl.status IN ('available', 'auction_open')
  AND cl.price_thb IS NOT NULL
  AND COALESCE(mr_direct.market_price_thb, mr_canon.market_price_thb) IS NOT NULL
  AND cl.price_thb < COALESCE(mr_direct.market_price_thb, mr_canon.market_price_thb)
ORDER BY discount_pct DESC, cl.price_thb ASC;
