import type {
  CardDetailResponse,
  CardSet,
  CatalogCard,
  DealItem,
  EscrowCreateRequest,
  EscrowOrder,
  HealthResponse,
  ListResponse,
  ListingItem,
  PaginatedResponse,
  PriceComparisonItem,
  PublicUser,
  StatsResponse,
} from './types';

export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
  }
}

function buildQuery(params: Record<string, string | number | undefined | null>): string {
  const sp = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== '') {
      sp.set(key, String(value));
    }
  }
  const qs = sp.toString();
  return qs ? `?${qs}` : '';
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    ...init,
    headers: {
      Accept: 'application/json',
      ...(init?.body ? { 'Content-Type': 'application/json' } : {}),
      ...init?.headers,
    },
  });

  if (!response.ok) {
    let detail = `HTTP ${response.status} ${response.statusText}`;
    try {
      const payload = (await response.json()) as { detail?: unknown; message?: unknown };
      if (typeof payload.detail === 'string' && payload.detail.trim()) {
        detail = payload.detail;
      } else if (typeof payload.message === 'string' && payload.message.trim()) {
        detail = payload.message;
      }
    } catch {
      // Non-JSON error response; keep status text fallback
    }
    throw new ApiError(response.status, detail);
  }

  return (await response.json()) as T;
}

function unwrapList<T>(data: T[] | { items: T[] }): T[] {
  return Array.isArray(data) ? data : data.items;
}

export const api = {
  getHealth: (): Promise<HealthResponse> => requestJson<HealthResponse>('/api/health'),

  getStats: (): Promise<StatsResponse> => requestJson<StatsResponse>('/api/stats'),

  getCompare: (params: {
    q?: string;
    lang?: string;
    grading?: string;
    sort?: 'diff_asc' | 'price_asc' | 'active_desc';
    limit?: number;
    offset?: number;
  }): Promise<PaginatedResponse<PriceComparisonItem>> =>
    requestJson<PaginatedResponse<PriceComparisonItem>>(`/api/compare${buildQuery(params)}`),

  getDeals: (params: {
    lang?: string;
    grading?: string;
    min_discount?: number;
    limit?: number;
  }): Promise<ListResponse<DealItem>> =>
    requestJson<ListResponse<DealItem>>(`/api/deals${buildQuery(params)}`),

  getCards: (params: {
    q?: string;
    lang?: string;
    set_code?: string;
    rarity?: string;
    limit?: number;
    offset?: number;
  }): Promise<PaginatedResponse<CatalogCard>> =>
    requestJson<PaginatedResponse<CatalogCard>>(`/api/cards${buildQuery(params)}`),

  getCardDetail: (cardId: string): Promise<CardDetailResponse> =>
    requestJson<CardDetailResponse>(`/api/cards/${encodeURIComponent(cardId)}`),

  getSets: async (params: {
    lang?: string;
    q?: string;
    limit?: number;
  } = {}): Promise<CardSet[]> => {
    const res = await requestJson<CardSet[] | { items: CardSet[] }>(
      `/api/sets${buildQuery(params)}`
    );
    return unwrapList(res);
  },

  getListings: (params: {
    status?: string;
    lang?: string;
    grading?: string;
    q?: string;
    limit?: number;
    offset?: number;
  }): Promise<PaginatedResponse<ListingItem>> =>
    requestJson<PaginatedResponse<ListingItem>>(`/api/listings${buildQuery(params)}`),

  getUsers: async (): Promise<PublicUser[]> => {
    const res = await requestJson<PublicUser[] | { items: PublicUser[] }>('/api/users');
    return unwrapList(res);
  },

  getEscrowOrders: async (): Promise<EscrowOrder[]> => {
    const res = await requestJson<EscrowOrder[] | { items: EscrowOrder[] }>('/api/escrow');
    return unwrapList(res);
  },

  createEscrow: (payload: EscrowCreateRequest): Promise<EscrowOrder> =>
    requestJson<EscrowOrder>('/api/escrow', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
};
