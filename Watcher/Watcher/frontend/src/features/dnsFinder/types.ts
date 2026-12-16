import type { LastEvent } from '../timeline/components/LastActor';

export type ThreatSource = 'dnstwist' | 'certstream_keyword' | 'subdomain_takeover';
export type ThreatStatus = 'pending' | 'suspected' | 'confirmed' | 'resolved' | 'false_positive';

/** The TheHive ticket of an alert (`/alert/thehive_check/`), and whether an alert can be created for it. */
export interface TheHiveCheck {
    id: number;
    ticket: { type: 'alert' | 'case'; id: string; url: string | null } | null;
    can_create: boolean;
    reason: string | null;
    /** The title and severity (1 low to 4 critical) of the alert that would be created. */
    preview?: { title: string; severity: number } | null;
}

/** What the server did in TheHive after a status change. */
export interface TheHiveOutcome {
    action: 'commented' | 'created' | 'none' | 'failed' | 'skipped';
    message: string;
    /** The page of the ticket in TheHive. */
    url?: string | null;
}

/** One item of the threats feed (`/api/dns_finder/threats_monitored/`). */
/** What the certificate of a detected domain says (Certificate Transparency); what the feed did not carry is empty. */
export interface CertificateDetails {
    issuer?: string | null;
    not_before?: string | null;
    not_after?: string | null;
    validity_days?: number | null;
    serial_number?: string | null;
    fingerprint?: string | null;
    wildcard?: boolean | null;
    san_list?: string[] | null;
    san_count?: number | null;
    ct_log?: string | null;
    seen?: string | null;
}

export interface Threat {
    /** Alert id. */
    id: number;
    source: ThreatSource;
    domain_name: string;
    corporate_dns: string | null;
    corporate_keyword: string | null;
    status: ThreatStatus;
    comments: string | null;
    created_at: string;
    misp_event_uuid: unknown;
    technical_details: {
        fuzzer: string | null;
        issuer: string | null;
        san_list: string[] | null;
        /** The certificate seen last, and the one it replaced. */
        cert_info?: { current: CertificateDetails | null; previous: CertificateDetails | null } | null;
        provider: string | null;
        cname_target: string | null;
        http_status_code: number | null;
        last_checked_at: string | null;
        /** What Suspicious (the phishing analysis platform) already judged about this domain; only Dangerous or Suspicious. */
        suspicious_verdict?: 'Dangerous' | 'Suspicious' | null;
        suspicious_analyzed_at?: string | null;
        dns_twisted_id: number;
    };
    /** Already in Website Monitoring / Legitimate Domains. */
    monitored: boolean;
    legitimate: boolean;
}

/** `open` = pending, suspected or confirmed. */
export type StatusFilter = ThreatStatus | 'open' | 'all';
export type Period = '' | 'today' | '7d' | '30d';

export interface ThreatFilters {
    status: StatusFilter;
    source: ThreatSource | '';
    search: string;
    /** Watched asset: `d:<domain>` or `k:<keyword>`. */
    asset: string;
    period: Period;
}

export type AssetKind = 'domain' | 'keyword';

/** A watched corporate domain or keyword, with its threat counters. */
export interface Asset {
    id: number;
    name: string;
    created_at: string;
    last_event: LastEvent | null;
    threats_count: number;
    open_threats_count: number;
    /** Domains only: open subdomain takeover risks. */
    takeover_count?: number;
    last_threat_at: string | null;
}

export interface Page<T> {
    count: number;
    next: string | null;
    previous: string | null;
    results: T[];
}

export interface ListQuery {
    page: number;
    pageSize: number;
    ordering: string;
}

export interface DnsStatistics {
    openAlerts: number;
    confirmedAlerts: number;
    openTakeover: number;
    totalAlerts: number;
    newToday: number;
    newThisWeek: number;
    totalDnsMonitored: number;
    totalKeywords: number;
    byStatus: Partial<Record<ThreatStatus, number>>;
    bySource: Partial<Record<ThreatSource, number>>;
    perDay: ({ date: string } & Record<ThreatSource, number>)[];
    topIssuers: { name: string; count: number }[];
    topFuzzers: { name: string; count: number }[];
}
