import { useQuery } from '@tanstack/react-query';
import { Link as RouterLink } from 'react-router';
import { Box, Chip, Link, Typography } from '@mui/material';
import Phishing from '@mui/icons-material/Phishing';
import { api } from '../../api/client';
import { SectionCard } from './HomeBlocks';

export interface PhishingSummary {
    /** false: the Suspicious connector is off, the block is not shown. */
    enabled: boolean;
    /** false: Suspicious did not answer. */
    available?: boolean;
    days?: number;
    messages?: number;
    previous_messages?: number;
    dangerous?: number;
    previous_dangerous?: number;
    dangerous_share?: number | null;
    active_campaigns?: number;
    campaigns_total?: number;
    campaigns?: { name: string; messages: number; dangerous: number; last_seen: string | null; active: boolean }[];
}

/** The phishing reported to Suspicious this week (counts only). Asked apart from the Overview: Suspicious may be slow or away. */
export function usePhishing(signedIn: boolean) {
    return useQuery({
        queryKey: ['overview', 'phishing', signedIn],
        queryFn: () => api.get<PhishingSummary>('/api/overview/phishing/').then((res) => res.data),
        enabled: signedIn,
        staleTime: 5 * 60_000,
        retry: false,
    });
}

const count = (value = 0) => value.toLocaleString('en-GB');
/** Hours, then days: a campaign lasts days, a clock time would not say which day. */
const seen = (iso: string) => {
    const hours = (Date.now() - new Date(iso).getTime()) / 3_600_000;
    return hours < 1 ? 'last seen less than an hour ago' : hours < 48 ? `last seen ${Math.round(hours)} h ago` : `last seen ${Math.round(hours / 24)} days ago`;
};
const delta = (now = 0, before = 0) => (now === before ? 'same as the week before' : `${now > before ? '+' : '−'}${count(Math.abs(now - before))} vs the week before`);

function Figure({ id, value, label, note }: { id: string; value: string; label: string; note?: string }) {
    return (
        <Box data-testid={`phishing-${id}`} sx={{ minWidth: 0 }}>
            <Typography sx={{ fontSize: 26, fontWeight: 700, lineHeight: 1.1 }}>{value}</Typography>
            <Typography variant="body2" sx={{ fontWeight: 600 }}>
                {label}
            </Typography>
            {note && (
                <Typography variant="caption" color="text.secondary">
                    {note}
                </Typography>
            )}
        </Box>
    );
}

/** The block "Phishing reported": mails, the share judged dangerous, the campaigns going on. Nothing when the connector is off. */
export function PhishingCard({ data }: { data: PhishingSummary | undefined }) {
    // Off: the people who set the connectors are told how to switch it on, the others see nothing
    if (!data?.enabled) {
        return (
            <SectionCard icon={<Phishing />} title="Phishing reported" testId="home-phishing">
                <Typography data-testid="phishing-off" variant="body2" color="text.secondary">
                    Suspicious is not connected yet. Set its address and token in the{' '}
                    <Link component={RouterLink} to="/connectors">
                        Suspicious connector
                    </Link>{' '}
                    to see here the phishing reported to it.
                </Typography>
            </SectionCard>
        );
    }
    const campaigns = data.campaigns ?? [];
    return (
        <SectionCard icon={<Phishing />} title="Phishing reported" testId="home-phishing">
            {!data.available ? (
                <Typography data-testid="phishing-away" variant="body2" color="text.secondary">
                    Suspicious did not answer. It is asked again in a few minutes.
                </Typography>
            ) : (
                <>
                    <Box sx={{ display: 'grid', gap: 2, gridTemplateColumns: { xs: 'repeat(2, minmax(0, 1fr))', md: 'repeat(4, minmax(0, 1fr))' } }}>
                        <Figure id="messages" value={count(data.messages)} label="Mails reported" note={`last ${data.days ?? 7} days, ${delta(data.messages, data.previous_messages)}`} />
                        <Figure id="dangerous" value={count(data.dangerous)} label="Judged dangerous" note={delta(data.dangerous, data.previous_dangerous)} />
                        <Figure id="share" value={data.dangerous_share == null ? '–' : `${Math.round(data.dangerous_share * 100)} %`} label="Dangerous share" />
                        <Figure id="active" value={count(data.active_campaigns)} label="Campaigns going on" note={`${count(data.campaigns_total)} in the period`} />
                    </Box>
                    {campaigns.length > 0 && (
                        <Box component="ul" sx={{ listStyle: 'none', m: 0, mt: 1.5, p: 0 }}>
                            {campaigns.map((campaign) => (
                                <Box component="li" key={campaign.name} data-testid="phishing-campaign" sx={{ display: 'flex', alignItems: 'center', gap: 1.25, py: 0.8, borderTop: 1, borderColor: 'divider' }}>
                                    <Typography variant="body2" sx={{ flexGrow: 1, minWidth: 0, fontWeight: 600 }} noWrap title={campaign.name}>
                                        {campaign.name}
                                    </Typography>
                                    {campaign.active && <Chip size="small" color="warning" label="Going on" />}
                                    <Typography variant="caption" color="text.secondary" noWrap>
                                        {count(campaign.messages)} mails, {count(campaign.dangerous)} dangerous{campaign.last_seen ? `, ${seen(campaign.last_seen)}` : ''}
                                    </Typography>
                                </Box>
                            ))}
                        </Box>
                    )}
                </>
            )}
        </SectionCard>
    );
}
