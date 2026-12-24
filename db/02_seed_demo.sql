-- =============================================================================
-- Pokemon Card Marketplace — Standalone Idempotent Demo Seed
-- Re-runnable safely via ON CONFLICT DO NOTHING / WHERE NOT EXISTS guards.
-- Uses real card_ids verified in card_db.json + 1 Thai demo print (th:sv2a-201).
-- All users, emails, phones, and payment_token values are synthetic placeholders.
-- =============================================================================

-- -----------------------------------------------------------------------------
-- 1. card_sets
-- -----------------------------------------------------------------------------
INSERT INTO card_sets (lang, set_code, set_name, set_name_en, set_abbreviation, total_cards, release_date, source)
VALUES
    ('JP', 'SV2a',   'ポケモンカード151',         'Pokemon Card 151',         'SV2a',   165, '2023-06-16', 'tcgdex'),
    ('JP', 'SV4a',   'シャイニートレジャーex',     'Shiny Treasure ex',        'SV4a',   190, '2023-12-01', 'tcgdex'),
    ('JP', 'SV8a',   'テラスタルフェスex',         'Terastal Festival ex',     'SV8a',   187, '2024-12-06', 'tcgdex'),
    ('JP', 'SV8',    '超電ブレイカー',             'Super Electric Breaker',   'SV8',    106, '2024-10-18', 'tcgdex'),
    ('JP', 'SV2D',   'クレイバースト',             'Clay Burst',               'SV2D',    71, '2023-04-14', 'tcgdex'),
    ('EN', 'sv3pt5', '151',                        '151',                      'MEW',    165, '2023-09-22', 'pokemontcg.io'),
    ('EN', 'sv8',    'Surging Sparks',             'Surging Sparks',           'SSP',    191, '2024-11-08', 'pokemontcg.io'),
    ('TH', 'sv2a',   'โปเกมอนการ์ด 151 (ไทย)',     'Pokemon Card 151 (TH)',    'SV2a-TH',165, '2023-08-18', 'th_demo')
ON CONFLICT (lang, set_code) DO NOTHING;

-- -----------------------------------------------------------------------------
-- 2. cards (real JP/EN cards from card_db.json first, then TH print referencing canonical_card_id)
-- -----------------------------------------------------------------------------
INSERT INTO cards (card_id, set_id, card_number, card_number_int, name_en, name_ja, name_th, rarity, image_url, canonical_card_id)
VALUES
    ('ja:SV2a-201', (SELECT set_id FROM card_sets WHERE lang='JP' AND set_code='SV2a'),
     '201', 201, 'Charizard ex', 'リザードンex', 'ลิซาร์ดอนex', 'Special Illustration Rare', 'https://assets.tcgdex.net/ja/SV/SV2a/201/high.webp', NULL),
    ('ja:SV2a-151', (SELECT set_id FROM card_sets WHERE lang='JP' AND set_code='SV2a'),
     '151', 151, 'Mew ex', 'ミュウex', 'มิวex', 'Double Rare', 'https://assets.tcgdex.net/ja/SV/SV2a/151/high.webp', NULL),
    ('ja:SV4a-349', (SELECT set_id FROM card_sets WHERE lang='JP' AND set_code='SV4a'),
     '349', 349, 'Charizard ex', 'リザードンex', 'ลิซาร์ดอนex', 'Special Illustration Rare', 'https://assets.tcgdex.net/ja/SV/SV4a/349/high.webp', NULL),
    ('ja:SV8a-217', (SELECT set_id FROM card_sets WHERE lang='JP' AND set_code='SV8a'),
     '217', 217, 'Umbreon ex', 'ブラッキーex', 'แบล็กกีex', 'Special Illustration Rare', 'https://assets.tcgdex.net/ja/SV/SV8a/217/high.webp', NULL),
    ('ja:SV8-132', (SELECT set_id FROM card_sets WHERE lang='JP' AND set_code='SV8'),
     '132', 132, 'Pikachu ex', 'ピカチュウex', 'พิคาชูex', 'Special Illustration Rare', NULL, NULL),
    ('ja:SV2D-096', (SELECT set_id FROM card_sets WHERE lang='JP' AND set_code='SV2D'),
     '096', 96, 'Iono', 'ナンジャモ', 'นันจาโม', 'Special Illustration Rare', 'https://assets.tcgdex.net/ja/SV/SV2D/096/high.webp', NULL),
    ('en:sv3pt5-199', (SELECT set_id FROM card_sets WHERE lang='EN' AND set_code='sv3pt5'),
     '199', 199, 'Charizard ex', NULL, NULL, 'Special Illustration Rare', 'https://images.pokemontcg.io/sv3pt5/199.png', NULL),
    ('en:sv8-238', (SELECT set_id FROM card_sets WHERE lang='EN' AND set_code='sv8'),
     '238', 238, 'Pikachu ex', NULL, NULL, 'Special Illustration Rare', 'https://images.pokemontcg.io/sv8/238.png', NULL)
ON CONFLICT (card_id) DO NOTHING;

INSERT INTO cards (card_id, set_id, card_number, card_number_int, name_en, name_ja, name_th, rarity, image_url, canonical_card_id)
VALUES
    ('th:sv2a-201', (SELECT set_id FROM card_sets WHERE lang='TH' AND set_code='sv2a'),
     '201/165', 201, 'Charizard ex', 'リザードンex', 'ลิซาร์ดอน ex', 'Special Illustration Rare', 'https://assets.tcgdex.net/ja/SV/SV2a/201/high.webp', 'ja:SV2a-201')
ON CONFLICT (card_id) DO NOTHING;

-- -----------------------------------------------------------------------------
-- 3. pokemon_species & 4. species_aliases & 5. card_species
-- -----------------------------------------------------------------------------
INSERT INTO pokemon_species (species_code, dex_number, entity_kind, name_en, name_ja, name_romaji)
VALUES
    ('p0006', 6,    'pokemon', 'Charizard', 'リザードン', 'Lizardon'),
    ('p0025', 25,   'pokemon', 'Pikachu',   'ピカチュウ', 'Pikachu'),
    ('p0151', 151,  'pokemon', 'Mew',       'ミュウ',     'Mew'),
    ('p0197', 197,  'pokemon', 'Umbreon',   'ブラッキー', 'Blacky'),
    ('t2',    NULL, 'trainer', 'Iono',      'ナンジャモ', 'Nanjamo')
ON CONFLICT (species_code) DO NOTHING;

INSERT INTO species_aliases (species_code, lang, alias_name, is_official)
VALUES
    ('p0006', 'EN', 'Charizard', TRUE),
    ('p0006', 'JP', 'リザードン', TRUE),
    ('p0006', 'TH', 'ลิซาร์ดอน', TRUE),
    ('p0006', 'TH', 'ด้อน', FALSE),
    ('p0006', 'TH', 'ชาริซาร์ด', FALSE),
    ('p0025', 'EN', 'Pikachu', TRUE),
    ('p0025', 'JP', 'ピカチュウ', TRUE),
    ('p0025', 'TH', 'พิคาชู', TRUE),
    ('p0025', 'TH', 'ปิกาจู', FALSE),
    ('p0151', 'EN', 'Mew', TRUE),
    ('p0151', 'JP', 'ミュウ', TRUE),
    ('p0151', 'TH', 'มิว', TRUE),
    ('p0197', 'EN', 'Umbreon', TRUE),
    ('p0197', 'JP', 'ブラッキー', TRUE),
    ('p0197', 'TH', 'แบล็กกี', TRUE),
    ('p0197', 'TH', 'แบล็คกี้', FALSE),
    ('t2',    'EN', 'Iono', TRUE),
    ('t2',    'JP', 'ナンジャモ', TRUE),
    ('t2',    'TH', 'นันจาโม', TRUE)
ON CONFLICT (species_code, lang, alias_name) DO NOTHING;

INSERT INTO card_species (card_id, species_code)
VALUES
    ('ja:SV2a-201',   'p0006'),
    ('ja:SV2a-151',   'p0151'),
    ('ja:SV4a-349',   'p0006'),
    ('ja:SV8a-217',   'p0197'),
    ('ja:SV8-132',    'p0025'),
    ('ja:SV2D-096',   't2'),
    ('en:sv3pt5-199', 'p0006'),
    ('en:sv8-238',    'p0025'),
    ('th:sv2a-201',   'p0006')
ON CONFLICT (card_id, species_code) DO NOTHING;

-- -----------------------------------------------------------------------------
-- 6. market_price_sources & 7. market_prices
-- -----------------------------------------------------------------------------
INSERT INTO market_price_sources (source_code, source_name, base_url, default_currency)
VALUES
    ('tcgcardprice', 'TCGplayer / PriceCharting Ref', 'https://www.tcgplayer.com', 'USD'),
    ('japan_avg',    'Japan Market Average (Pokeca)', 'https://www.pokeca-chart.com', 'JPY')
ON CONFLICT (source_code) DO NOTHING;

INSERT INTO market_prices (card_id, source_id, grading, condition, price_original, currency, price_thb, recorded_at)
VALUES
    ('ja:SV2a-201', (SELECT source_id FROM market_price_sources WHERE source_code='tcgcardprice'),
     'RAW', 'NM', 175.00, 'USD', 5950.00, '2026-12-20 10:00:00+07'),
    ('ja:SV2a-201', (SELECT source_id FROM market_price_sources WHERE source_code='japan_avg'),
     'RAW', 'NM', 25000.00, 'JPY', 5750.00, '2026-12-20 10:00:00+07'),
    ('ja:SV2a-151', (SELECT source_id FROM market_price_sources WHERE source_code='japan_avg'),
     'RAW', 'NM', 2400.00, 'JPY', 550.00, '2026-12-20 10:00:00+07'),
    ('ja:SV4a-349', (SELECT source_id FROM market_price_sources WHERE source_code='japan_avg'),
     'PSA 10', 'NM', 42000.00, 'JPY', 9660.00, '2026-12-20 10:00:00+07'),
    ('ja:SV8a-217', (SELECT source_id FROM market_price_sources WHERE source_code='japan_avg'),
     'RAW', 'NM', 38000.00, 'JPY', 8740.00, '2026-12-20 10:00:00+07'),
    ('ja:SV8-132', (SELECT source_id FROM market_price_sources WHERE source_code='japan_avg'),
     'RAW', 'NM', 32000.00, 'JPY', 7360.00, '2026-12-20 10:00:00+07'),
    ('ja:SV2D-096', (SELECT source_id FROM market_price_sources WHERE source_code='japan_avg'),
     'PSA 10', 'NM', 65000.00, 'JPY', 14950.00, '2026-12-20 10:00:00+07'),
    ('en:sv8-238', (SELECT source_id FROM market_price_sources WHERE source_code='tcgcardprice'),
     'RAW', 'NM', 440.00, 'USD', 14960.00, '2026-12-20 10:00:00+07')
ON CONFLICT (card_id, source_id, grading, condition, recorded_at) DO NOTHING;

-- -----------------------------------------------------------------------------
-- 8. facebook_groups
-- -----------------------------------------------------------------------------
INSERT INTO facebook_groups (group_id, group_name, group_url, is_active)
VALUES
    ('299453794859662',
     'ซื้อขายการ์ดโปเกมอน (Pokemon Card TCG Thailand)',
     'https://www.facebook.com/groups/299453794859662',
     TRUE)
ON CONFLICT (group_id) DO NOTHING;

-- -----------------------------------------------------------------------------
-- 9. fb_posts (6 realistic Thai marketplace posts)
-- -----------------------------------------------------------------------------
INSERT INTO fb_posts (
    post_id, group_id, post_url, post_author, post_text, post_type,
    price_location, auction_end_at, first_seen_at, last_scraped_at, last_full_at,
    n_comments, fb_comment_count, feed_comment_count, img_version, images_hidden_count,
    text_ok, is_unavailable, is_pilot
)
VALUES
    -- 1) Active sale (Charizard ex 151 JP below market + Mew ex JP)
    ('demo_post_1001', '299453794859662',
     'https://www.facebook.com/groups/299453794859662/posts/demo_post_1001/',
     'Somchai TCG',
     'ขาย ลิซาร์ดอน ex SAR sv2a 201/165 JP สภาพสวยคม 5,200 บาท / มิว ex 151/165 JP 490 บาท ส่งฟรี EMS',
     'sale', 'post_text', NULL,
     '2026-12-21 14:10:00+07', '2026-12-22 10:00:00+07', '2026-12-22 10:00:00+07',
     1, 1, 1, 5, 0, TRUE, FALSE, TRUE),

    -- 2) Sold post (Pikachu ex SV8 JP, F-claim + seller confirmed)
    ('demo_post_1002', '299453794859662',
     'https://www.facebook.com/groups/299453794859662/posts/demo_post_1002/',
     'Nattapong Cards',
     'ปล่อย พิคาชู ex SAR SV8 132/106 JP ราคาในเมนต์ครับ',
     'f_sale', 'comments', NULL,
     '2026-12-19 11:00:00+07', '2026-12-20 18:00:00+07', '2026-12-20 18:00:00+07',
     3, 3, 3, 5, 0, TRUE, FALSE, TRUE),

    -- 3) Reserved post (Umbreon ex SV8a JP, buyer F-claimed)
    ('demo_post_1003', '299453794859662',
     'https://www.facebook.com/groups/299453794859662/posts/demo_post_1003/',
     'Somchai TCG',
     'ปล่อย แบล็กกี ex SV8a 217/187 JP ใบดิบ 8,300 บาท ใคร F ทักแชทได้เลยครับ',
     'f_sale', 'post_text', NULL,
     '2026-12-22 09:15:00+07', '2026-12-22 15:00:00+07', '2026-12-22 15:00:00+07',
     2, 2, 2, 5, 0, TRUE, FALSE, FALSE),

    -- 4) Auction post (Charizard ex SV4a PSA 10 with bids in replies)
    ('demo_post_1004', '299453794859662',
     'https://www.facebook.com/groups/299453794859662/posts/demo_post_1004/',
     'Kanya Vault',
     'ประมูล ลิซาร์ดอน ex SAR SV4a 349/190 JP PSA 10 เปิด 7,000 บาท บิดขั้นต่ำ 100 ปิด 25/12/2026 21:00',
     'auction', 'comments', '2026-12-25 21:00:00+07',
     '2026-12-22 12:00:00+07', '2026-12-23 09:30:00+07', '2026-12-23 09:30:00+07',
     3, 3, 3, 5, 0, TRUE, FALSE, TRUE),

    -- 5) Price-in-image / comment-priced post (EN Pikachu ex + unidentified bundle)
    ('demo_post_1005', '299453794859662',
     'https://www.facebook.com/groups/299453794859662/posts/demo_post_1005/',
     'Nattapong Cards',
     'ลงของใหม่ครับ ราคาตามรูปและใต้รูปเลย',
     'sale', 'image', NULL,
     '2026-12-23 08:30:00+07', '2026-12-23 11:00:00+07', '2026-12-23 11:00:00+07',
     2, 2, 2, 5, 0, TRUE, FALSE, FALSE),

    -- 6) Thai print of a JP card + Iono PSA 10
    ('demo_post_1006', '299453794859662',
     'https://www.facebook.com/groups/299453794859662/posts/demo_post_1006/',
     'Somchai TCG',
     'ขาย ลิซาร์ดอน ex การ์ดไทย 151 (201/165 TH) 2,400 บาท และ นันจาโม SV2D 096/071 PSA 10 13,500 บาท',
     'sale', 'post_text', NULL,
     '2026-12-23 13:00:00+07', '2026-12-23 14:00:00+07', '2026-12-23 14:00:00+07',
     0, 0, 0, 5, 0, TRUE, FALSE, FALSE)
ON CONFLICT (post_id) DO NOTHING;

-- -----------------------------------------------------------------------------
-- 10. fb_comments (depth=0 comments first, then depth=1 replies)
-- -----------------------------------------------------------------------------
INSERT INTO fb_comments (
    comment_key, post_id, fb_comment_id, parent_comment_key, kind, depth, ord,
    author, raw_label, comment_text, first_seen_at, last_seen_at
)
VALUES
    ('demo_c_1001_1', 'demo_post_1001', 'fb_c_1001_1', NULL, 'comment', 0, 1,
     'Anan Collector', 'Comment by Anan Collector', 'สนใจลิซาร์ดอนครับ ขอดูรูปหลังการ์ดเพิ่มได้ไหม',
     '2026-12-21 14:25:00+07', '2026-12-22 10:00:00+07'),

    ('demo_c_1002_1', 'demo_post_1002', 'fb_c_1002_1', NULL, 'comment', 0, 1,
     'Nattapong Cards', 'Comment by Nattapong Cards', 'พิคาชู ex SAR SV8 6,900 บาท',
     '2026-12-19 11:02:00+07', '2026-12-20 18:00:00+07'),

    ('demo_c_1003_1', 'demo_post_1003', 'fb_c_1003_1', NULL, 'comment', 0, 1,
     'Somchai TCG', 'Comment by Somchai TCG', 'แบล็กกี ex SV8a 8,300.- ปล่อยราคาดีมากครับ',
     '2026-12-22 09:16:00+07', '2026-12-22 15:00:00+07'),

    ('demo_c_1004_1', 'demo_post_1004', 'fb_c_1004_1', NULL, 'comment', 0, 1,
     'Kanya Vault', 'Comment by Kanya Vault', 'รายการที่ 1 ลิซาร์ดอน ex SV4a PSA 10 เปิด 7,000 บิดใต้รูปนี้',
     '2026-12-22 12:01:00+07', '2026-12-23 09:30:00+07'),

    ('demo_c_1005_1', 'demo_post_1005', 'fb_c_1005_1', NULL, 'comment', 0, 1,
     'Nattapong Cards', 'Comment by Nattapong Cards', '1. Pikachu ex EN sv8 238/191 ราคา 13,900 บาท',
     '2026-12-23 08:32:00+07', '2026-12-23 11:00:00+07'),

    ('demo_c_1005_2', 'demo_post_1005', 'fb_c_1005_2', NULL, 'comment', 0, 2,
     'Nattapong Cards', 'Comment by Nattapong Cards', '2. ซองสุ่มโปรโมญี่ปุ่น ล็อต 5 ซอง 1,200 บาท',
     '2026-12-23 08:33:00+07', '2026-12-23 11:00:00+07')
ON CONFLICT (comment_key) DO NOTHING;

INSERT INTO fb_comments (
    comment_key, post_id, fb_comment_id, parent_comment_key, kind, depth, ord,
    author, raw_label, comment_text, first_seen_at, last_seen_at
)
VALUES
    ('demo_c_1002_2', 'demo_post_1002', 'fb_c_1002_2', 'demo_c_1002_1', 'reply', 1, 2,
     'Anan Collector', 'Reply by Anan Collector', 'F',
     '2026-12-19 11:10:00+07', '2026-12-20 18:00:00+07'),

    ('demo_c_1002_3', 'demo_post_1002', 'fb_c_1002_3', 'demo_c_1002_1', 'reply', 1, 3,
     'Nattapong Cards', 'Reply by Nattapong Cards', 'ปิดการขายครับ ขอบคุณคุณ Anan Collector',
     '2026-12-19 11:15:00+07', '2026-12-20 18:00:00+07'),

    ('demo_c_1003_2', 'demo_post_1003', 'fb_c_1003_2', 'demo_c_1003_1', 'reply', 1, 2,
     'Anan Collector', 'Reply by Anan Collector', 'F ครับ',
     '2026-12-22 09:30:00+07', '2026-12-22 15:00:00+07'),

    ('demo_c_1004_2', 'demo_post_1004', 'fb_c_1004_2', 'demo_c_1004_1', 'reply', 1, 2,
     'Anan Collector', 'Reply by Anan Collector', '7,500',
     '2026-12-22 14:00:00+07', '2026-12-23 09:30:00+07'),

    ('demo_c_1004_3', 'demo_post_1004', 'fb_c_1004_3', 'demo_c_1004_1', 'reply', 1, 3,
     'Somchai TCG', 'Reply by Somchai TCG', '8,500',
     '2026-12-22 19:45:00+07', '2026-12-23 09:30:00+07')
ON CONFLICT (comment_key) DO NOTHING;

-- -----------------------------------------------------------------------------
-- 11. media_assets
-- -----------------------------------------------------------------------------
INSERT INTO media_assets (asset_id, post_id, comment_key, owner_kind, ord, storage_key, source_url, width, height)
VALUES
    ('demo_img_1001_p0', 'demo_post_1001', NULL, 'post', 0,
     'images/demo_post_1001_post_0.jpg', NULL, 1200, 1600),
    ('demo_img_1002_c1', 'demo_post_1002', 'demo_c_1002_1', 'comment', 0,
     'images/demo_post_1002_c1_0.jpg', NULL, 1080, 1440),
    ('demo_img_1003_c1', 'demo_post_1003', 'demo_c_1003_1', 'comment', 0,
     'images/demo_post_1003_c1_0.jpg', NULL, 1080, 1440),
    ('demo_img_1004_c1', 'demo_post_1004', 'demo_c_1004_1', 'comment', 0,
     'images/demo_post_1004_c1_0.jpg', NULL, 1080, 1440),
    ('demo_img_1005_c1', 'demo_post_1005', 'demo_c_1005_1', 'comment', 0,
     'images/demo_post_1005_c1_0.jpg', NULL, 1080, 1440),
    ('demo_img_1005_c2', 'demo_post_1005', 'demo_c_1005_2', 'comment', 0,
     'images/demo_post_1005_c2_0.jpg', NULL, 1080, 1080),
    ('demo_img_1006_p0', 'demo_post_1006', NULL, 'post', 0,
     'images/demo_post_1006_post_0.jpg', NULL, 1200, 1600)
ON CONFLICT (asset_id) DO NOTHING;

-- -----------------------------------------------------------------------------
-- 12. marketplace_users (synthetic demo profiles — zero real PII)
-- -----------------------------------------------------------------------------
INSERT INTO marketplace_users (display_name, fb_profile_name, email, phone, role, trust_score, is_verified)
VALUES
    ('Somchai TCG (Demo)',      'Somchai TCG',     'somchai.demo@example.invalid',    '080-000-0001', 'verified_seller', 4.95, TRUE),
    ('Nattapong Cards (Demo)',  'Nattapong Cards', 'nattapong.demo@example.invalid',  '080-000-0002', 'verified_seller', 4.85, TRUE),
    ('Anan Collector (Demo)',   'Anan Collector',  'anan.demo@example.invalid',       '080-000-0003', 'member',          5.00, FALSE)
ON CONFLICT (email) DO NOTHING;

-- -----------------------------------------------------------------------------
-- 13. card_listings (8 deterministic listings across all 6 posts)
-- -----------------------------------------------------------------------------
INSERT INTO card_listings (
    listing_key, post_id, comment_key, card_id, primary_asset_id, seller_user_id,
    item_label, raw_name_text, product_type, print_lang, lang_source, grading, card_number_raw,
    price_thb, price_type, status, buyer_or_bidder_name, n_bids,
    extract_source, evidence_text, grid_slot, id_method, id_score, id_version, is_active
)
VALUES
    -- 1. Active deal below market (ja:SV2a-201 at 5,200 vs ~5,850 market avg)
    ('demo_list_1001_a', 'demo_post_1001', NULL, 'ja:SV2a-201', 'demo_img_1001_p0',
     (SELECT user_id FROM marketplace_users WHERE email='somchai.demo@example.invalid'),
     '#1', 'ลิซาร์ดอน ex SAR sv2a 201/165 JP', 'single_or_unknown', 'JP', 'card', 'RAW', '201/165',
     5200.00, 'asking', 'available', NULL, 0,
     'post_text', 'ขาย ลิซาร์ดอน ex SAR sv2a 201/165 JP สภาพสวยคม 5,200 บาท', NULL, 'number', 100, 1, TRUE),

    -- 2. Active deal below market (ja:SV2a-151 at 490 vs 550 market)
    ('demo_list_1001_b', 'demo_post_1001', NULL, 'ja:SV2a-151', 'demo_img_1001_p0',
     (SELECT user_id FROM marketplace_users WHERE email='somchai.demo@example.invalid'),
     '#2', 'มิว ex 151/165 JP', 'single_or_unknown', 'JP', 'card', 'RAW', '151/165',
     490.00, 'asking', 'available', NULL, 0,
     'post_text', 'มิว ex 151/165 JP 490 บาท ส่งฟรี EMS', NULL, 'number', 100, 1, TRUE),

    -- 3. Sold listing (ja:SV8-132 sold to Anan Collector)
    ('demo_list_1002_a', 'demo_post_1002', 'demo_c_1002_1', 'ja:SV8-132', 'demo_img_1002_c1',
     (SELECT user_id FROM marketplace_users WHERE email='nattapong.demo@example.invalid'),
     '', 'พิคาชู ex SAR SV8', 'single_or_unknown', 'JP', 'photo', 'RAW', '132/106',
     6900.00, 'asking', 'sold', 'Anan Collector', 0,
     'seller_comment', 'พิคาชู ex SAR SV8 6,900 บาท', NULL, 'image', 78, 1, FALSE),

    -- 4. Reserved listing (ja:SV8a-217 F-claimed)
    ('demo_list_1003_a', 'demo_post_1003', 'demo_c_1003_1', 'ja:SV8a-217', 'demo_img_1003_c1',
     (SELECT user_id FROM marketplace_users WHERE email='somchai.demo@example.invalid'),
     '', 'แบล็กกี ex SV8a 217/187 JP', 'single_or_unknown', 'JP', 'card', 'RAW', '217/187',
     8300.00, 'asking', 'reserved', 'Anan Collector', 0,
     'seller_comment', 'แบล็กกี ex SV8a 8,300.-', NULL, 'number', 100, 1, TRUE),

    -- 5. Open auction below market (ja:SV4a-349 PSA 10 current_bid 8,500 vs 9,660 market)
    ('demo_list_1004_a', 'demo_post_1004', 'demo_c_1004_1', 'ja:SV4a-349', 'demo_img_1004_c1',
     NULL,
     'รายการที่ 1', 'ลิซาร์ดอน ex SAR SV4a PSA 10', 'graded', 'JP', 'card', 'PSA 10', '349/190',
     8500.00, 'current_bid', 'auction_open', 'Somchai TCG', 2,
     'auction_item', '8,500', NULL, 'number', 100, 1, TRUE),

    -- 6. Active EN listing below market (en:sv8-238 at 13,900 vs 14,960 market)
    ('demo_list_1005_a', 'demo_post_1005', 'demo_c_1005_1', 'en:sv8-238', 'demo_img_1005_c1',
     (SELECT user_id FROM marketplace_users WHERE email='nattapong.demo@example.invalid'),
     '1', 'Pikachu ex EN sv8 238/191', 'single_or_unknown', 'EN', 'card', 'RAW', '238/191',
     13900.00, 'asking', 'available', NULL, 0,
     'seller_comment', '1. Pikachu ex EN sv8 238/191 ราคา 13,900 บาท', NULL, 'number', 100, 1, TRUE),

    -- 7. Unidentified sealed lot listing (card_id IS NULL for coverage analytics)
    ('demo_list_1005_b', 'demo_post_1005', 'demo_c_1005_2', NULL, 'demo_img_1005_c2',
     (SELECT user_id FROM marketplace_users WHERE email='nattapong.demo@example.invalid'),
     '2', 'ซองสุ่มโปรโมญี่ปุ่น ล็อต 5 ซอง', 'lot', 'JP', 'text', 'RAW', NULL,
     1200.00, 'asking', 'available', NULL, 0,
     'seller_comment', '2. ซองสุ่มโปรโมญี่ปุ่น ล็อต 5 ซอง 1,200 บาท', NULL, NULL, NULL, 1, TRUE),

    -- 8. Thai print of JP card (th:sv2a-201 with canonical_card_id -> ja:SV2a-201) + Iono PSA 10? Wait: 8 listings total!
    ('demo_list_1006_a', 'demo_post_1006', NULL, 'th:sv2a-201', 'demo_img_1006_p0',
     (SELECT user_id FROM marketplace_users WHERE email='somchai.demo@example.invalid'),
     '#1', 'ลิซาร์ดอน ex การ์ดไทย 151 (201/165 TH)', 'single_or_unknown', 'TH', 'text', 'RAW', '201/165',
     2400.00, 'asking', 'available', NULL, 0,
     'post_text', 'ขาย ลิซาร์ดอน ex การ์ดไทย 151 (201/165 TH) 2,400 บาท', NULL, 'number', 100, 1, TRUE)
ON CONFLICT (listing_key) DO NOTHING;

-- -----------------------------------------------------------------------------
-- 14. escrow_orders (2 orders using dummy payment_token placeholders only)
-- -----------------------------------------------------------------------------
INSERT INTO escrow_orders (
    listing_id, buyer_user_id, seller_user_id, agreed_price_thb, escrow_fee_thb,
    order_status, payment_gateway, payment_token, tracking_number, buyer_rating
)
SELECT
    (SELECT listing_id FROM card_listings WHERE listing_key='demo_list_1002_a'),
    (SELECT user_id FROM marketplace_users WHERE email='anan.demo@example.invalid'),
    (SELECT user_id FROM marketplace_users WHERE email='nattapong.demo@example.invalid'),
    6900.00, 138.00,
    'completed', 'promptpay_demo', 'tok_demo_promptpay_0001', 'THP1234567890DEMO', 5
WHERE NOT EXISTS (
    SELECT 1 FROM escrow_orders
    WHERE listing_id = (SELECT listing_id FROM card_listings WHERE listing_key='demo_list_1002_a')
      AND order_status = 'completed'
);

INSERT INTO escrow_orders (
    listing_id, buyer_user_id, seller_user_id, agreed_price_thb, escrow_fee_thb,
    order_status, payment_gateway, payment_token, tracking_number, buyer_rating
)
VALUES (
    (SELECT listing_id FROM card_listings WHERE listing_key='demo_list_1003_a'),
    (SELECT user_id FROM marketplace_users WHERE email='anan.demo@example.invalid'),
    (SELECT user_id FROM marketplace_users WHERE email='somchai.demo@example.invalid'),
    8300.00, 166.00,
    'paid_in_escrow', 'omise_demo', 'tok_demo_omise_0002', NULL, NULL
)
ON CONFLICT DO NOTHING;
