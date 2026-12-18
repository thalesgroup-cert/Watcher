// Relative dates, in English like the rest of the interface.
const relative = new Intl.RelativeTimeFormat('en', { numeric: 'auto' });

/** "27 Oct 2026, 14:03": day, then 24-hour time, in English whatever the browser language. */
export const formatDateTime = (iso: string) => {
    const date = new Date(iso);
    // A date the server did not send, or sent badly, is a dash: it must not break the page that shows it
    return Number.isFinite(date.getTime()) ? date.toLocaleString('en-GB', { dateStyle: 'medium', timeStyle: 'short' }) : '-';
};

/** The exact moment, then how long ago: "27 Oct 2026, 14:03 (2 hours ago)". */
export const dateAgo = (iso: string) => `${formatDateTime(iso)} (${since(iso)})`;

/** A day, past or to come: "16 Dec 2026 (3 days ago)", "16 Mar 2027 (in 3 months)". */
export function dayAgo(iso: string, now = Date.now()): string {
    const date = new Date(iso);
    if (!Number.isFinite(date.getTime())) return '-';
    const days = Math.round((date.getTime() - now) / 86_400_000);
    const when = Math.abs(days) < 120 ? relative.format(days, 'day') : relative.format(Math.round(days / 30.44), 'month');
    return `${date.toLocaleDateString('en-GB', { dateStyle: 'medium', timeZone: 'UTC' })} (${when})`;
}

/** "12 minutes ago", "3 hours ago", "yesterday", "5 days ago", then months. */
export function since(iso: string, now = Date.now()): string {
    const elapsed = now - new Date(iso).getTime();
    if (!Number.isFinite(elapsed)) return '-';
    const minutes = Math.round(elapsed / 60_000);
    if (minutes < 1) return 'just now';
    if (minutes < 60) return relative.format(-minutes, 'minute');
    if (minutes < 24 * 60) return relative.format(-Math.round(minutes / 60), 'hour');
    const days = Math.round(minutes / (24 * 60));
    if (days < 60) return relative.format(-days, 'day');
    return relative.format(-Math.round(days / 30.44), 'month');
}
