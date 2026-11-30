import type { TourId } from '../onboarding/tours';

export const DEFAULT_DOCS_URL = 'https://thalesgroup-cert.github.io/Watcher/';

/** What the Help menu knows of each page: its title and its tour. */
export const HELP_PAGES: Record<string, { title: string; tour?: TourId }> = {
    '/': { title: 'Overview', tour: 'overview' },
    '/threats_watcher': { title: 'Threats Watcher', tour: 'threatsWatcher' },
    '/cyber_watch': { title: 'Cyber Watch', tour: 'cyberWatch' },
    '/data_leak': { title: 'Data Leak', tour: 'dataLeak' },
    '/dns_finder': { title: 'DNS Threats', tour: 'dnsFinder' },
    '/website_monitoring': { title: 'Website Monitoring', tour: 'siteMonitoring' },
    '/legitimate_domains': { title: 'Legitimate Domains', tour: 'legitimateDomains' },
    '/connectors': { title: 'Connectors', tour: 'connectors' },
    '/activity': { title: 'Activity', tour: 'activity' },
    '/profile': { title: 'My profile' },
};

/** The mail to the support: who writes, from which page. */
export const supportMailto = (email: string, title: string) => {
    const body = [`Page: ${window.location.href}`, '', 'What happened:'].map(encodeURIComponent).join('%0A');
    return `mailto:${email}?subject=${encodeURIComponent(`Watcher: ${title}`)}&body=${body}`;
};
