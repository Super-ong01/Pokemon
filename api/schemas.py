"""Pydantic v2 schemas for PokeMarket TH API requests and responses."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class HealthResponse(BaseModel):
    status: str
    database: str


class StatsResponse(BaseModel):
    total_sets: int
    total_cards: int
    cards_by_lang: dict[str, int]
    total_species: int
    active_listings: int
    total_market_prices: int
    deals_below_market: int
    active_escrow_orders: int


class CompareItem(BaseModel):
    card_id: str
    canonical_card_id: str | None = None
    set_code: str
    set_name_en: str | None = None
    card_number: str
    name_en: str | None = None
    name_ja: str | None = None
    name_th: str | None = None
    image_url: str | None = None
    print_lang: str | None = None
    grading: str
    active_count: int
    min_price_thb: float | None = None
    avg_price_thb: float | None = None
    max_price_thb: float | None = None
    market_price_thb: float | None = None
    diff_vs_market_pct: float | None = None


class CompareListResponse(BaseModel):
    items: list[CompareItem]
    total: int
    limit: int
    offset: int


class DealItem(BaseModel):
    listing_id: int
    listing_key: str
    post_id: str
    post_url: str
    seller_name: str | None = None
    seller_user_id: int | None = None
    card_id: str
    canonical_card_id: str | None = None
    set_code: str
    card_number: str
    name_en: str | None = None
    name_ja: str | None = None
    name_th: str | None = None
    image_url: str | None = None
    print_lang: str | None = None
    grading: str
    status: str
    price_type: str
    price_thb: float
    market_price_thb: float
    discount_thb: float
    discount_pct: float | None = None
    updated_at: str


class DealsListResponse(BaseModel):
    items: list[DealItem]
    total: int


class CardSummary(BaseModel):
    card_id: str
    lang: str
    set_code: str
    set_name: str
    set_name_en: str | None = None
    card_number: str
    card_number_int: int | None = None
    name_en: str | None = None
    name_ja: str | None = None
    name_th: str | None = None
    rarity: str | None = None
    image_url: str | None = None
    canonical_card_id: str | None = None


class CardsListResponse(BaseModel):
    items: list[CardSummary]
    total: int
    limit: int
    offset: int


class SpeciesAliasItem(BaseModel):
    lang: str
    alias_name: str
    is_official: bool


class CardSpeciesInfo(BaseModel):
    species_code: str
    dex_number: int | None = None
    entity_kind: str
    name_en: str
    name_ja: str | None = None
    name_romaji: str | None = None
    aliases: list[SpeciesAliasItem]


class CanonicalCardInfo(BaseModel):
    card_id: str
    lang: str
    set_code: str
    set_name_en: str | None = None
    card_number: str
    name_en: str | None = None
    name_ja: str | None = None
    name_th: str | None = None
    rarity: str | None = None
    image_url: str | None = None


class MarketPriceItem(BaseModel):
    price_id: int
    card_id: str
    source_id: int
    source_code: str
    source_name: str
    base_url: str | None = None
    grading: str
    condition: str
    price_original: float
    currency: str
    price_thb: float
    recorded_at: str


class CardListingBrief(BaseModel):
    listing_id: int
    listing_key: str
    post_id: str
    post_url: str
    seller_name: str | None = None
    seller_user_id: int | None = None
    card_id: str | None = None
    raw_name_text: str | None = None
    product_type: str
    print_lang: str | None = None
    grading: str
    price_thb: float | None = None
    price_type: str
    status: str
    buyer_or_bidder_name: str | None = None
    n_bids: int
    evidence_text: str | None = None
    is_active: bool
    updated_at: str


class CardDetailResponse(BaseModel):
    card_id: str
    set_id: int
    lang: str
    set_code: str
    set_name: str
    set_name_en: str | None = None
    set_abbreviation: str | None = None
    release_date: str | None = None
    card_number: str
    card_number_int: int | None = None
    name_en: str | None = None
    name_ja: str | None = None
    name_th: str | None = None
    rarity: str | None = None
    image_url: str | None = None
    canonical_card_id: str | None = None
    canonical_card: CanonicalCardInfo | None = None
    species: list[CardSpeciesInfo]
    market_prices: list[MarketPriceItem]
    listings: list[CardListingBrief]


class SetItem(BaseModel):
    set_id: int
    lang: str
    set_code: str
    set_name: str
    set_name_en: str | None = None
    set_abbreviation: str | None = None
    total_cards: int | None = None
    release_date: str | None = None
    source: str | None = None
    card_count: int


class SetsListResponse(BaseModel):
    items: list[SetItem]
    total: int


class ListingItem(BaseModel):
    listing_id: int
    listing_key: str
    post_id: str
    post_url: str
    seller_name: str | None = None
    seller_user_id: int | None = None
    card_id: str | None = None
    card_name_en: str | None = None
    card_name_th: str | None = None
    set_code: str | None = None
    card_number: str | None = None
    image_url: str | None = None
    raw_name_text: str | None = None
    product_type: str
    print_lang: str | None = None
    grading: str
    price_thb: float | None = None
    price_type: str
    status: str
    buyer_or_bidder_name: str | None = None
    n_bids: int
    updated_at: str


class ListingsListResponse(BaseModel):
    items: list[ListingItem]
    total: int
    limit: int
    offset: int


class PublicUserItem(BaseModel):
    """Public trust directory entry — strictly excludes email and phone PII."""

    user_id: int
    display_name: str
    fb_profile_name: str | None = None
    role: str
    trust_score: float
    is_verified: bool


class UsersListResponse(BaseModel):
    items: list[PublicUserItem]
    total: int


class EscrowOrderItem(BaseModel):
    order_id: int
    listing_id: int
    listing_key: str
    card_id: str | None = None
    card_name_en: str | None = None
    card_name_th: str | None = None
    raw_name_text: str | None = None
    buyer_user_id: int
    buyer_display_name: str
    seller_user_id: int
    seller_display_name: str
    agreed_price_thb: float
    escrow_fee_thb: float
    order_status: str
    payment_gateway: str | None = None
    payment_token: str | None = None
    tracking_number: str | None = None
    buyer_rating: int | None = None
    created_at: str
    updated_at: str


class EscrowListResponse(BaseModel):
    items: list[EscrowOrderItem]
    total: int


class EscrowCreateRequest(BaseModel):
    """Tokenized escrow order creation payload (raw card numbers/CVV rejected)."""

    model_config = ConfigDict(extra="forbid")

    listing_id: int = Field(..., gt=0)
    buyer_user_id: int = Field(..., gt=0)
    seller_user_id: int | None = Field(default=None, gt=0)
    payment_gateway: str = Field(default="promptpay_demo", min_length=1, max_length=32)


class EscrowCreateResponse(BaseModel):
    order_id: int
    listing_id: int
    buyer_user_id: int
    seller_user_id: int
    agreed_price_thb: float
    escrow_fee_thb: float
    order_status: str
    payment_gateway: str | None = None
    payment_token: str
    created_at: str
    updated_at: str


class IngestGroupInput(BaseModel):
    group_id: str = Field(..., min_length=1, max_length=64)
    group_name: str = Field(..., min_length=1, max_length=200)
    group_url: str = Field(..., min_length=1)
    is_active: bool = True


class IngestPostInput(BaseModel):
    post_id: str = Field(..., min_length=1, max_length=64)
    group_id: str = Field(..., min_length=1, max_length=64)
    post_url: str = Field(..., min_length=1)
    post_author: str | None = Field(default=None, max_length=120)
    post_text: str | None = None
    post_type: (
        Literal[
            "sale",
            "f_sale",
            "auction",
            "wanted",
            "price_check",
            "admin_or_rules",
            "unrelated",
            "other",
            "unknown",
        ]
        | None
    ) = None
    price_location: str | None = Field(default=None, max_length=24)
    auction_end_at: str | None = None
    first_seen_at: str | None = None
    last_scraped_at: str | None = None
    n_comments: int = Field(default=0, ge=0)
    is_unavailable: bool = False
    is_pilot: bool = False


class IngestListingInput(BaseModel):
    listing_key: str = Field(..., min_length=1, max_length=64)
    post_id: str = Field(..., min_length=1, max_length=64)
    card_id: str | None = Field(default=None, max_length=40)
    seller_user_id: int | None = Field(default=None, gt=0)
    item_label: str | None = Field(default=None, max_length=40)
    raw_name_text: str | None = Field(default=None, max_length=200)
    product_type: Literal["single_or_unknown", "graded", "sealed", "sealed?", "lot"] = (
        "single_or_unknown"
    )
    print_lang: Literal["EN", "JP", "TH", "CN", "KR"] | None = None
    lang_source: Literal["card", "photo", "text", "guess"] | None = None
    grading: str = Field(default="RAW", min_length=1, max_length=30)
    card_number_raw: str | None = Field(default=None, max_length=24)
    price_thb: float | None = Field(default=None, ge=0)
    price_type: Literal[
        "asking",
        "starting_price",
        "opening_bid",
        "current_bid",
        "final_bid",
        "buy_offer",
    ]
    status: Literal[
        "available",
        "reserved",
        "sold",
        "auction_open",
        "auction_closed",
        "wanted",
    ]
    buyer_or_bidder_name: str | None = Field(default=None, max_length=120)
    n_bids: int = Field(default=0, ge=0)
    extract_source: (
        Literal["post_text", "seller_comment", "auction_item", "post_auction"] | None
    ) = None
    evidence_text: str | None = None
    id_method: str | None = Field(default=None, max_length=20)
    id_score: int | None = None
    id_version: int | None = None
    is_active: bool = True


class IngestBatchRequest(BaseModel):
    groups: list[IngestGroupInput] = Field(default_factory=list)
    posts: list[IngestPostInput] = Field(default_factory=list)
    listings: list[IngestListingInput] = Field(default_factory=list)


class IngestBatchResponse(BaseModel):
    groups_upserted: int
    posts_upserted: int
    listings_upserted: int
    listing_ids: list[int]
