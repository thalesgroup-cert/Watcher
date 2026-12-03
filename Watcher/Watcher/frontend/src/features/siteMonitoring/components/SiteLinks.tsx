import { useState } from 'react';
import { Box, Button, ButtonBase, Chip, Stack, Typography } from '@mui/material';
import Add from '@mui/icons-material/Add';
import LanguageOutlined from '@mui/icons-material/LanguageOutlined';
import { useUrlParams } from '../../../lib/useUrlParams';
import { hasAnyPermission, selectUser, useAuthStore } from '../../auth/store';
import { useSites, usePages } from '../hooks';
import type { MonitoredPage } from '../types';
import { PageFormDialog } from './PagesTab';

const hostOf = (url: string) => {
    try {
        return new URL(url).hostname.toLowerCase();
    } catch {
        return '';
    }
};
const belongsTo = (page: MonitoredPage, domain: string) => {
    const host = hostOf(page.url);
    const name = domain.toLowerCase();
    return host === name || host.endsWith(`.${name}`);
};
const LIST = { page: 1, pageSize: 50, ordering: '-created_at' };

/** In the drawer of a website: its monitored pages (same domain), and the way to add one with the address filled in. */
export function SitePages({ domain }: { domain: string }) {
    const { update } = useUrlParams();
    const canAdd = hasAnyPermission(useAuthStore(selectUser), 'site_monitoring.add_monitoredpage');
    const [adding, setAdding] = useState(false);
    const { data } = usePages(domain, '', LIST);
    const pages = (data?.results ?? []).filter((p) => belongsTo(p, domain));
    return (
        <Box data-testid="site-pages">
            {pages.length === 0 ? (
                <Typography variant="body2" color="text.secondary">
                    No page of this website is monitored.
                </Typography>
            ) : (
                <Stack component="ul" sx={{ listStyle: 'none', m: 0, p: 0, gap: 0.5 }}>
                    {pages.map((p) => (
                        <li key={p.id}>
                            <ButtonBase
                                onClick={() => update({ tab: 'pages', webpage: p.id, site: null })}
                                sx={{ width: '100%', justifyContent: 'flex-start', gap: 1, px: 1, py: 0.75, borderRadius: 1, textAlign: 'left', '&:hover': { bgcolor: 'action.hover' } }}
                            >
                                <Chip size="small" color={p.is_active ? 'success' : 'default'} variant="outlined" label={p.is_active ? 'Active' : 'Paused'} />
                                <Typography variant="body2" noWrap sx={{ minWidth: 0 }}>
                                    {p.name || p.url}
                                </Typography>
                            </ButtonBase>
                        </li>
                    ))}
                </Stack>
            )}
            {canAdd && (
                <Button size="small" startIcon={<Add />} onClick={() => setAdding(true)} sx={{ mt: 1 }}>
                    Monitor a page of this website
                </Button>
            )}
            <PageFormDialog
                open={adding}
                page={null}
                initialUrl={`https://${domain}/`}
                onClose={() => setAdding(false)}
                onSaved={(p) => update({ tab: 'pages', webpage: p.id, site: null })}
            />
        </Box>
    );
}

const NO_FILTERS = { search: '', legitimacy: [], web: '' as const, expiry: '' as const, action: '' as const };

/** In the drawer of a page: the monitored website of the same domain, when there is one. */
export function PageSite({ url }: { url: string }) {
    const { update } = useUrlParams();
    const host = hostOf(url);
    const { data } = useSites({ ...NO_FILTERS, search: host }, { page: 1, pageSize: 20, ordering: 'domain_name' });
    const site = (data?.results ?? []).find((s) => host === s.domain_name.toLowerCase() || host.endsWith(`.${s.domain_name.toLowerCase()}`));
    if (!site) return null;
    return (
        <Button
            size="small"
            startIcon={<LanguageOutlined />}
            onClick={() => update({ tab: null, webpage: null, site: site.id })}
            data-testid="page-site-link"
            sx={{ mt: 0.5, alignSelf: 'flex-start' }}
        >
            Website monitored: {site.domain_name}
        </Button>
    );
}
