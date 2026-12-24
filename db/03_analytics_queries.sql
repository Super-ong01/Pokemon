-- =============================================================================
-- Pokemon Card Marketplace — Core Analytics & Operations SQL Queries (8 Queries)
-- =============================================================================

-- -----------------------------------------------------------------------------
-- Query 1: Marketplace Price Comparison vs. Latest Reference Market Prices
-- Compares active FB marketplace min/avg/max THB prices against market prices.
-- -----------------------------------------------------------------------------
SELECT
    card_id,
    set_code,
    set_name_en,
    card_number,
    name_en,
    name_th,
    print_lang,
    grading,
    active_count,
    min_price_thb,
    avg_price_thb,
    max_price_thb,
    market_price_thb,
    diff_vs_market_pct
FROM v_card_price_comparison
ORDER BY active_count DESC, diff_vs_market_pct ASC NULLS LAST;

-- -----------------------------------------------------------------------------
-- Query 2: Active Deals Priced Strictly Below Reference Market Price
-- Surfaces bargain opportunities ordered by highest discount percentage.
-- -----------------------------------------------------------------------------
SELECT
    listing_id,
    seller_name,
    card_id,
    set_code,
    card_number,
    name_en,
    name_th,
    print_lang,
    grading,
    status,
    price_thb,
    market_price_thb,
    discount_thb,
    discount_pct,
    post_url
FROM v_active_deals_below_market
ORDER BY discount_pct DESC, price_thb ASC
LIMIT 25;

-- -----------------------------------------------------------------------------
-- Query 3: Thai Nickname / Alias Search Across Species & Active Listings
-- Example: searching Thai nickname 'ด้อน' (Charizard) or 'แบล็คกี้' (Umbreon).
-- -----------------------------------------------------------------------------
SELECT DISTINCT
    sa.alias_name AS matched_alias,
    ps.species_code,
    ps.name_en AS species_en,
    c.card_id,
    cs.set_code,
    c.card_number,
    cl.listing_id,
    cl.print_lang,
    cl.grading,
    cl.status,
    cl.price_thb,
    fp.post_author AS seller_name,
    fp.post_url
FROM species_aliases sa
JOIN pokemon_species ps ON ps.species_code = sa.species_code
JOIN card_species csp ON csp.species_code = ps.species_code
JOIN cards c ON c.card_id = csp.card_id
JOIN card_sets cs ON cs.set_id = c.set_id
JOIN card_listings cl ON cl.card_id = c.card_id
JOIN fb_posts fp ON fp.post_id = cl.post_id
WHERE LOWER(sa.alias_name) IN ('ด้อน', 'แบล็คกี้')
  AND cl.is_active
ORDER BY cl.price_thb ASC NULLS LAST;

-- -----------------------------------------------------------------------------
-- Query 4: Auction Summary (Open & Closed Auctions with Current/Final Bids)
-- Tracks bid counts, top bidder, auction end time, and seller post details.
-- -----------------------------------------------------------------------------
SELECT
    fp.post_id,
    fp.post_author AS seller_name,
    fp.auction_end_at,
    cl.listing_id,
    cl.item_label,
    COALESCE(c.name_en, cl.raw_name_text) AS card_or_item_name,
    cl.grading,
    cl.status,
    cl.price_type,
    cl.price_thb AS current_or_final_bid_thb,
    cl.buyer_or_bidder_name AS top_bidder,
    cl.n_bids,
    fp.post_url
FROM card_listings cl
JOIN fb_posts fp ON fp.post_id = cl.post_id
LEFT JOIN cards c ON c.card_id = cl.card_id
WHERE fp.post_type = 'auction'
ORDER BY (cl.status = 'auction_open') DESC, fp.auction_end_at ASC NULLS LAST, cl.n_bids DESC;

-- -----------------------------------------------------------------------------
-- Query 5: Scraper Recheck Queue (Open Listings Prioritized for Freshness)
-- Uses ix_posts_recheck and ix_listings_open_post to find stale open posts.
-- -----------------------------------------------------------------------------
SELECT
    fp.post_id,
    fp.group_id,
    fp.post_type,
    fp.first_seen_at,
    fp.last_scraped_at,
    COUNT(cl.listing_id) AS open_listing_count,
    MIN(cl.price_thb) AS lowest_open_price_thb,
    fp.post_url
FROM fb_posts fp
JOIN card_listings cl ON cl.post_id = fp.post_id
WHERE NOT fp.is_unavailable
  AND cl.is_active
  AND cl.status IN ('available', 'auction_open')
GROUP BY fp.post_id, fp.group_id, fp.post_type, fp.first_seen_at, fp.last_scraped_at, fp.post_url
ORDER BY fp.first_seen_at DESC, fp.last_scraped_at ASC NULLS FIRST
LIMIT 50;

-- -----------------------------------------------------------------------------
-- Query 6: Seller & Escrow Trust Summary
-- Aggregates completed escrow orders, GMV, average buyer rating, and trust score.
-- -----------------------------------------------------------------------------
SELECT
    mu.user_id,
    mu.display_name,
    mu.role,
    mu.is_verified,
    mu.trust_score,
    COUNT(DISTINCT cl.listing_id) AS linked_listings,
    COUNT(eo.order_id) FILTER (WHERE eo.order_status = 'completed') AS completed_orders,
    COUNT(eo.order_id) FILTER (WHERE eo.order_status IN ('paid_in_escrow','shipped','delivered')) AS active_escrow_orders,
    COALESCE(SUM(eo.agreed_price_thb) FILTER (WHERE eo.order_status = 'completed'), 0) AS completed_gmv_thb,
    ROUND(AVG(eo.buyer_rating) FILTER (WHERE eo.buyer_rating IS NOT NULL), 2) AS avg_buyer_rating
FROM marketplace_users mu
LEFT JOIN card_listings cl ON cl.seller_user_id = mu.user_id
LEFT JOIN escrow_orders eo ON eo.seller_user_id = mu.user_id
GROUP BY mu.user_id, mu.display_name, mu.role, mu.is_verified, mu.trust_score
ORDER BY completed_gmv_thb DESC, mu.trust_score DESC;

-- -----------------------------------------------------------------------------
-- Query 7: Multi-Group / Cross-Post Deduplication Check
-- Finds potential duplicate offers (same card_id + seller + price across posts).
-- -----------------------------------------------------------------------------
SELECT
    cl.card_id,
    fp.post_author AS seller_name,
    cl.grading,
    cl.price_thb,
    COUNT(DISTINCT fp.group_id) AS group_count,
    COUNT(DISTINCT cl.post_id) AS post_count,
    ARRAY_AGG(DISTINCT cl.post_id ORDER BY cl.post_id) AS post_ids
FROM card_listings cl
JOIN fb_posts fp ON fp.post_id = cl.post_id
WHERE cl.card_id IS NOT NULL
  AND cl.is_active
  AND cl.status IN ('available', 'auction_open')
GROUP BY cl.card_id, fp.post_author, cl.grading, cl.price_thb
HAVING COUNT(DISTINCT cl.post_id) > 1
ORDER BY post_count DESC, cl.price_thb DESC;

-- -----------------------------------------------------------------------------
-- Query 8: Unidentified Listing Coverage & Identification Method Breakdown
-- Measures OCR/number/image identification coverage by product_type & source.
-- -----------------------------------------------------------------------------
SELECT
    cl.product_type,
    COALESCE(cl.extract_source, 'unknown') AS extract_source,
    COALESCE(cl.id_method, 'unidentified') AS id_method,
    COUNT(*) AS listing_count,
    COUNT(*) FILTER (WHERE cl.card_id IS NOT NULL) AS identified_count,
    ROUND(
        100.0 * COUNT(*) FILTER (WHERE cl.card_id IS NOT NULL) / NULLIF(COUNT(*), 0),
        2
    ) AS identified_pct
FROM card_listings cl
GROUP BY cl.product_type, COALESCE(cl.extract_source, 'unknown'), COALESCE(cl.id_method, 'unidentified')
ORDER BY listing_count DESC, cl.product_type;
