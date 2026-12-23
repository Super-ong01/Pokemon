export type LangCode = 'EN' | 'JP' | 'TH' | 'CN' | 'KR';

export interface HealthResponse {
  status: string;
  database: string;
}

export interface StatsResponse {
  total_sets: number;
  total_cards: number;
  cards_by_lang: Record<string, number>;
  total_species: number;
  active_listings: number;
  total_market_prices: number;
  deals_below_market: number;
  active_escrow_orders: number;
}

export interface PaginatedResponse<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

export interface ListResponse<T> {
  items: T[];
  total: number;
}

export interface PriceComparisonItem {
  card_id: string;
  canonical_card_id: string | null;
  set_code: string;
  set_name_en: string | null;
  card_number: string;
  name_en: string | null;
  name_ja: string | null;
  name_th: string | null;
  print_lang: string | null;
  grading: string;
  active_count: number;
  min_price_thb: number;
  avg_price_thb: number;
  max_price_thb: number;
  market_price_thb: number | null;
  diff_vs_market_pct: number | null;
  image_url?: string | null;
}

export interface DealItem {
  listing_id: number;
  listing_key: string;
  post_id: string;
  post_url: string;
  seller_name: string | null;
  seller_user_id?: number | null;
  card_id: string;
  canonical_card_id: string | null;
  set_code: string;
  card_number: string;
  name_en: string | null;
  name_ja: string | null;
  name_th: string | null;
  print_lang: string | null;
  grading: string;
  status: string;
  price_type: string;
  price_thb: number;
  market_price_thb: number;
  discount_thb: number;
  discount_pct: number;
  updated_at: string;
  image_url?: string | null;
  raw_name_text?: string | null;
}

export interface CatalogCard {
  card_id: string;
  set_id: number;
  lang: string;
  set_code: string;
  set_name: string;
  set_name_en: string | null;
  card_number: string;
  card_number_int: number | null;
  name_en: string | null;
  name_ja: string | null;
  name_th: string | null;
  rarity: string | null;
  image_url: string | null;
  canonical_card_id: string | null;
}

export interface CardSet {
  set_id: number;
  lang: string;
  set_code: string;
  set_name: string;
  set_name_en: string | null;
  set_abbreviation: string | null;
  total_cards: number | null;
  release_date: string | null;
  source: string | null;
  card_count?: number;
}

export interface SpeciesAlias {
  alias_id?: number;
  lang: string;
  alias_name: string;
  is_official: boolean;
}

export interface CardSpeciesInfo {
  species_code: string;
  dex_number: number | null;
  entity_kind: 'pokemon' | 'trainer' | string;
  name_en: string;
  name_ja: string | null;
  name_romaji: string | null;
  aliases: Array<SpeciesAlias | string>;
}

export interface MarketPriceItem {
  price_id: number;
  source_id: number;
  source_code: string;
  source_name: string;
  base_url?: string | null;
  grading: string;
  condition: string;
  price_original: number;
  currency: string;
  price_thb: number;
  recorded_at: string;
}

export interface ListingItem {
  listing_id: number;
  listing_key: string;
  post_id: string;
  post_url: string;
  seller_name: string | null;
  post_author?: string | null;
  seller_user_id: number | null;
  card_id: string | null;
  card_name_en?: string | null;
  card_name_th?: string | null;
  set_code?: string | null;
  card_number?: string | null;
  image_url?: string | null;
  raw_name_text: string | null;
  product_type: string;
  print_lang: string | null;
  grading: string;
  price_thb: number | null;
  price_type: string;
  status: string;
  buyer_or_bidder_name: string | null;
  n_bids: number;
  updated_at: string;
}

export interface CardDetailResponse {
  card_id: string;
  set_id?: number;
  lang?: string;
  set_code?: string;
  set_name?: string;
  set_name_en?: string | null;
  card_number: string;
  card_number_int?: number | null;
  name_en: string | null;
  name_ja: string | null;
  name_th: string | null;
  rarity: string | null;
  image_url: string | null;
  canonical_card_id: string | null;
  set?: CardSet | null;
  canonical_card?: CatalogCard | null;
  species: CardSpeciesInfo[];
  market_prices: MarketPriceItem[];
  listings: ListingItem[];
}

export interface PublicUser {
  user_id: number;
  display_name: string;
  fb_profile_name: string | null;
  role: 'member' | 'verified_seller' | 'admin' | string;
  trust_score: number;
  is_verified: boolean;
}

export interface EscrowOrder {
  order_id: number;
  listing_id: number;
  buyer_user_id: number;
  seller_user_id: number;
  buyer_display_name?: string | null;
  seller_display_name?: string | null;
  buyer_name?: string | null;
  seller_name?: string | null;
  agreed_price_thb: number;
  escrow_fee_thb: number;
  order_status: string;
  payment_gateway: string | null;
  payment_token: string | null;
  tracking_number: string | null;
  buyer_rating: number | null;
  created_at: string;
  updated_at: string;
  listing_key?: string | null;
  card_id?: string | null;
  raw_name_text?: string | null;
  card_name_en?: string | null;
  card_name_th?: string | null;
  set_code?: string | null;
  card_number?: string | null;
}

export interface EscrowCreateRequest {
  listing_id: number;
  buyer_user_id: number;
  payment_gateway: string;
}

export interface EscrowTargetListing {
  listing_id: number;
  title: string;
  price_thb: number;
  seller_name: string | null;
  seller_user_id: number | null;
  grading: string;
  status: string;
}
