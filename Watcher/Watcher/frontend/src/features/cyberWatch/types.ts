import type { LastEvent } from '../timeline/components/LastActor';

/** `CVEAlert.severity`; empty while cve.circl.lu has no CVSS score for it yet. */
export type Severity = 'CRITICAL' | 'HIGH' | 'MEDIUM' | 'LOW' | '';
/** Severity filter value: "NONE" stands for the CVEs not scored yet. */
export type SeverityFilter = Exclude<Severity, ''> | 'NONE';
export type Scope = 'cve' | 'ransomware' | 'both';
export type HitType = 'cve' | 'ransomware_victim';
export type ArchiveState = 'active' | 'archived' | 'all';
export type Period = '' | 'today' | '7d' | '30d';

/** A CVE reference as cve.circl.lu gives it (OSV: {url, type}), or a bare URL. */
export type Reference = string | { url: string; type?: string };

/** One CVSS score of a CVE with its vector (the 3.x score first, then 4.0). */
export interface CvssMetric {
    version: string;
    score: number | null;
    severity: string;
    vector: string;
}

export interface Cve {
    id: number;
    cve_id: string;
    description: string;
    cvss_score: number | null;
    severity: Severity;
    published: string | null;
    references: Reference[];
    fetched_at: string;
    is_archived: boolean;
    /** Watch rule hits still to review. */
    hits_count: number;
    /** In the CISA catalogue of the vulnerabilities exploited in the wild, since (a date) and to fix by (a date). */
    exploited: boolean;
    kev_added: string | null;
    kev_due: string | null;
    /** Ransomware groups are known to use it. */
    kev_ransomware: boolean;
    /** EPSS: the probability (0 to 1) that it is exploited in the next 30 days, and the share of the CVEs it beats. */
    epss: number | null;
    epss_percentile: number | null;
    /** What the enrichment adds (the full record of the source, the CISA catalogue). Empty until the CVE is enriched. */
    title?: string;
    cvss_metrics?: CvssMetric[];
    cwes?: string[];
    vendors?: string[];
    products?: string[];
    aliases?: string[];
    /** CISA's SSVC reading: exploitation (none, poc, active), automatable, technical_impact. */
    ssvc?: { exploitation?: string; automatable?: string; technical_impact?: string };
    remediation?: string;
    source_updated?: string | null;
    kev_name?: string;
    kev_action?: string;
    kev_notes?: string;
    enriched_at?: string | null;
}

export interface Victim {
    id: number;
    group: number;
    group_name: string;
    victim_name: string;
    /** ISO code (sometimes empty). */
    country: string;
    sector: string;
    attacked_at: string | null;
    url: string;
    description?: string;
    domain?: string;
    data_size?: string;
    fetched_at: string;
    is_archived: boolean;
    hits_count: number;
}

export interface Group {
    id: number;
    name: string;
    description: string;
    source: string;
    first_seen: string | null;
    aliases?: string[];
    tools?: string[];
    techniques?: string[];
    victim_count: number;
    last_attack_at: string | null;
}

export interface Rule {
    id: number;
    name: string;
    keywords: string[];
    exceptions: string[];
    scope: Scope;
    is_active: boolean;
    created_at: string;
    hits_count: number;
    open_hits_count: number;
    last_hit_at: string | null;
    last_event: LastEvent | null;
}

export type RuleInput = Pick<Rule, 'name' | 'keywords' | 'exceptions' | 'scope' | 'is_active'>;

export interface CveTarget {
    kind: 'cve';
    id: number;
    cve_id: string;
    severity: Severity;
    cvss_score: number | null;
    published: string | null;
    is_archived: boolean;
}

export interface VictimTarget {
    kind: 'victim';
    id: number;
    victim_name: string;
    group_id: number;
    group_name: string;
    country: string;
    sector: string;
    attacked_at: string | null;
    url: string;
    is_archived: boolean;
}

/** What a watch rule matched (`WatchRuleHit`), with the CVE or victim it points at when it still exists. */
export interface Match {
    id: number;
    rule: number;
    rule_name: string;
    rule_scope: Scope;
    hit_type: HitType;
    /** CVE id, or "group::victim". */
    object_id: string;
    hit_display: string;
    /** The keywords of the rule that matched it, in the order of the rule. */
    matched_keywords: string[];
    hit_at: string;
    is_archived: boolean;
    target: CveTarget | VictimTarget | null;
}

export interface PreviewSample {
    id: number;
    label: string;
    detail: string;
    keyword: string;
    severity?: Severity;
    country?: string;
    date: string | null;
}

export interface RulePreview {
    cves: number;
    victims: number;
    cveSamples: PreviewSample[];
    victimSamples: PreviewSample[];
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

export interface MatchFilters {
    status: ArchiveState;
    search: string;
    type: '' | HitType;
    rule: string;
    period: Period;
    /** The least EPSS (0 to 1, as text) and a text in the vendors and products of the CVE behind the match. */
    epss: string;
    product: string;
}

export interface CveFilters {
    status: ArchiveState;
    search: string;
    severity: SeverityFilter[];
    period: Period;
    matched: '' | 'yes' | 'no';
    /** Exploited in the wild (CISA catalogue). */
    exploited: '' | 'yes';
    /** The least EPSS (0 to 1, as text) and a text in the vendors and products. */
    epss: string;
    product: string;
    /** The CVEs (the default), the other advisories of the source (OSV, GHSA, Debian...), or both. */
    kind: 'cve' | 'advisory' | 'all';
}

export interface VictimFilters {
    status: ArchiveState;
    search: string;
    group: string;
    country: string;
    sector: string;
    period: Period;
    matched: '' | 'yes' | 'no';
}

interface Day {
    date: string;
    count: number;
}

export interface CyberStatistics {
    cves: {
        total: number;
        critical7d: number;
        newToday: number;
        new7d: number;
        archived: number;
        /** Active CVEs a watch rule matched. */
        matched: number;
        /** Active CVEs of the CISA catalogue of the vulnerabilities exploited in the wild. */
        exploited: number;
        /** The other advisories of the source (OSV, GHSA, Debian...): they are not counted in the CVEs. */
        advisories: number;
        bySeverity: Partial<Record<SeverityFilter, number>>;
        perDay: Day[];
    };
    victims: {
        total: number;
        newToday: number;
        new7d: number;
        archived: number;
        matched: number;
        groups: number;
        activeGroups7d: number;
        perDay: Day[];
        topGroups: { id: number; name: string; count: number }[];
        topSectors: { name: string; count: number }[];
        topCountries: { name: string; count: number }[];
        /** Every group that has victims, every sector, and how many victims have no sector or no country (for the filters). */
        byGroup: { id: number; name: string; count: number }[];
        bySector: { name: string; count: number }[];
        unknown: { sector: number; country: number };
        /** The groups with at least one victim, among all those the sources know (`groups`). */
        groupsWithVictims: number;
        /** Every country (ISO code), for the world map. */
        byCountry: CountryCount[];
        /** Only the victims that a watch rule matched. */
        byCountryMatched?: CountryCount[];
    };
    hits: {
        open: number;
        openCve: number;
        openVictims: number;
        new7d: number;
        archived: number;
        perDay: (Day & { cve?: number; ransomware_victim?: number })[];
    };
    /** Only for users who can see the watch rules. */
    rules?: {
        total: number;
        active: number;
        byRule: { id: number; name: string; open: number; total: number; active: boolean }[];
    };
}

/** Victims of one country (ISO code), all of them and those of the last 30 and 7 days. */
export interface CountryCount {
    name: string;
    count: number;
    d30?: number;
    d7?: number;
}
