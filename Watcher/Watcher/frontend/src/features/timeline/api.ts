import { api } from '../../api/client';
import type { ActivitySummary, FeedFilters, FeedPage, HistoryTarget, MyActivitySummary, TimelineEvent } from './types';

export const fetchHistory = ({ contentType, objectId }: HistoryTarget) =>
    api
        .get<TimelineEvent[] | { results: TimelineEvent[] }>('/api/timeline/events/', {
            params: { content_type: contentType, object_id: objectId },
        })
        .then((res) => (Array.isArray(res.data) ? res.data : res.data.results));

/** The steps of the setup guide the signed-in person did themselves (they created something of that kind). */
export const fetchSetupProgress = () => api.get<Record<string, boolean>>('/api/timeline/events/progress/').then((res) => res.data);

export const FEED_PAGE_SIZE = 50;
/** The next pages are bigger: a burst of thousands of events is read to its end before it shows. */
export const NEXT_PAGE_SIZE = 100;

/**
 * Only the `cursor` value is taken from DRF's absolute `next` URL: behind Traefik its host is the internal
 * `watcher:9002`, which the browser cannot reach.
 */
export const nextCursor = (page: FeedPage) => (page.next ? new URL(page.next).searchParams.get('cursor') : null);

export const fetchFeed = (filters: FeedFilters, cursor: string | null) =>
    api
        .get<FeedPage>('/api/timeline/events/feed/', {
            params: {
                actor: filters.actor,
                period: filters.period || undefined,
                module: filters.module || undefined,
                action: filters.actions.join(',') || undefined,
                search: filters.search.trim() || undefined,
                page_size: cursor ? NEXT_PAGE_SIZE : FEED_PAGE_SIZE,
                cursor: cursor ?? undefined,
            },
        })
        .then((res) => res.data);

export const fetchSummary = () => api.get<ActivitySummary>('/api/timeline/events/summary/').then((res) => res.data);

export const fetchMySummary = () =>
    api.get<MyActivitySummary>('/api/timeline/events/summary/', { params: { actor: 'me' } }).then((res) => res.data);
