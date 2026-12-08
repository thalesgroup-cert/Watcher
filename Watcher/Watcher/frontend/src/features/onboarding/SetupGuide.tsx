import { useEffect } from 'react';
import { useNavigate } from 'react-router';
import { Box, Button, Card, CardContent, IconButton, LinearProgress, Stack, Tooltip, Typography } from '@mui/material';
import CheckCircle from '@mui/icons-material/CheckCircle';
import Close from '@mui/icons-material/Close';
import RadioButtonUncheckedOutlined from '@mui/icons-material/RadioButtonUncheckedOutlined';
import { hasAnyPermission, selectUser, useAuthStore } from '../auth/store';
import type { User } from '../auth/types';
import { useConnectors, useNotifications } from '../connectors/hooks';
import { useOnboarding, useSetupProgress } from './hooks';

interface Task {
    id: string;
    label: string;
    hint: string;
    to: string;
    /** undefined while it is still loading. */
    done: boolean | undefined;
    superuserOnly?: boolean;
    /** The permission to add what the step asks for: without it the person cannot do the step. */
    needs?: string;
}

const ADD_PERMISSIONS = [
    'common.add_legitimatedomain',
    'dns_finder.add_dnsmonitored',
    'dns_finder.add_keywordmonitored',
    'site_monitoring.add_site',
    'data_leak.add_keyword',
    'cyber_watch.add_watchrule',
];

/** False for an account that can add nothing (no group, read-only group): the guide has nothing to teach it. */
export const canSetUp = (user: User | null) => hasAnyPermission(user, ...ADD_PERMISSIONS);

/**
 * The first steps to get Watcher watching an organisation. The steps that create something are ticked from what this person
 * created (the others may have done them already: each person discovers the tool), and stay ticked once seen. The two steps
 * of the administrators are settings of the instance. Hidden per account.
 */
export function SetupGuide() {
    const navigate = useNavigate();
    const user = useAuthStore(selectUser);
    const isSuperuser = !!user?.is_superuser;
    const allowed = canSetUp(user);
    const { ready, dismissed, setDismissed, doneSteps, rememberSteps } = useOnboarding();
    const connectors = useConnectors(isSuperuser);
    const notifications = useNotifications(isSuperuser);
    const progress = useSetupProgress(ready && !dismissed && allowed);

    // What the journal shows is kept in the profile, so that purging the journal does not undo it
    const seen = Object.entries(progress.data ?? {}).filter(([, made]) => made).map(([id]) => id);
    const toRemember = seen.filter((id) => !doneSteps.includes(id));
    useEffect(() => {
        if (ready && toRemember.length > 0) rememberSteps(toRemember);
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [ready, toRemember.join(',')]);

    if (!ready || dismissed || !allowed) return null;

    const mine = (id: string) => (doneSteps.includes(id) || progress.data?.[id] ? true : progress.data === undefined ? undefined : false);
    const all: Task[] = [
        {
            id: 'connector',
            label: 'Configure a connector',
            hint: 'TheHive, MISP, Slack, Citadel or email: where Watcher sends what it finds.',
            to: '/connectors',
            done: connectors.data?.some((c) => c.status === 'configured'),
            superuserOnly: true,
        },
        {
            id: 'domain',
            label: 'Add your first legitimate domain',
            hint: 'The domains you own, so Watcher does not raise alerts about yourself.',
            to: '/legitimate_domains',
            done: mine('domain'),
            needs: 'common.add_legitimatedomain',
        },
        {
            id: 'dns-domain',
            label: 'Watch your first domain for look-alikes',
            hint: 'Watcher generates the typosquatted variants and looks for them.',
            to: '/dns_finder',
            done: mine('dns-domain'),
            needs: 'dns_finder.add_dnsmonitored',
        },
        {
            id: 'dns-keyword',
            label: 'Add your first certificate keyword',
            hint: 'Get an alert when a certificate is issued for a domain containing it.',
            to: '/dns_finder',
            done: mine('dns-keyword'),
            needs: 'dns_finder.add_keywordmonitored',
        },
        {
            id: 'site',
            label: 'Monitor your first suspicious website',
            hint: 'Checked every 15 minutes for changes of IP, mail server and content.',
            to: '/website_monitoring?dialog=add',
            done: mine('site'),
            needs: 'site_monitoring.add_site',
        },
        {
            id: 'leak',
            label: 'Add your first data leak pattern',
            hint: 'Searched on paste sites, code hosts and forums.',
            to: '/data_leak?dialog=add',
            done: mine('leak'),
            needs: 'data_leak.add_keyword',
        },
        {
            id: 'rule',
            label: 'Create your first Cyber Watch rule',
            hint: 'A keyword, such as a product you run, to match against new CVEs and ransomware victims.',
            to: '/cyber_watch?tab=rules&dialog=add-rule',
            done: mine('rule'),
            needs: 'cyber_watch.add_watchrule',
        },
        {
            id: 'notifications',
            label: 'Choose what gets notified',
            hint: 'Which notifications go out on which channel.',
            to: '/connectors?tab=notifications',
            done: notifications.data?.some((t) => Object.values(t.channels).some((c) => c?.enabled)),
            superuserOnly: true,
        },
    ];
    const tasks = all.filter((t) => (isSuperuser || !t.superuserOnly) && (!t.needs || hasAnyPermission(user, t.needs)));
    const loading = tasks.some((t) => t.done === undefined);
    const doneCount = tasks.filter((t) => t.done).length;
    const complete = !loading && doneCount === tasks.length;

    return (
        <Card component="section" aria-label="Setup guide" data-tour="setup-guide">
            <CardContent>
                <Stack direction="row" sx={{ alignItems: 'flex-start', justifyContent: 'space-between', gap: 1 }}>
                    <Box sx={{ minWidth: 0 }}>
                        <Typography variant="h3" component="h2">
                            {complete ? 'Watcher is set up' : 'Get Watcher set up'}
                        </Typography>
                        <Typography variant="body2" color="text.secondary">
                            {complete
                                ? 'Every step is done. You can hide this guide.'
                                : 'A few steps so Watcher starts watching your organisation. They tick themselves as you go.'}
                        </Typography>
                    </Box>
                    <Tooltip title="Hide the guide">
                        <IconButton size="small" aria-label="Hide the setup guide" onClick={() => setDismissed(true)}>
                            <Close fontSize="small" />
                        </IconButton>
                    </Tooltip>
                </Stack>
                <Stack direction="row" spacing={1.5} sx={{ alignItems: 'center', my: 2 }}>
                    <LinearProgress
                        variant="determinate"
                        value={tasks.length ? (doneCount / tasks.length) * 100 : 0}
                        sx={{ flexGrow: 1, height: 8, borderRadius: 4 }}
                        aria-label="Setup progress"
                    />
                    <Typography variant="body2" sx={{ fontWeight: 600, whiteSpace: 'nowrap' }}>
                        {loading ? '…' : `${doneCount}/${tasks.length}`}
                    </Typography>
                </Stack>
                <Box
                    component="ul"
                    sx={{ listStyle: 'none', m: 0, p: 0, display: 'grid', gap: 0.5, gridTemplateColumns: { xs: '1fr', lg: 'repeat(2, 1fr)' } }}
                >
                    {tasks.map((t) => (
                        <Stack key={t.id} component="li" direction="row" spacing={1.25} sx={{ alignItems: 'center', py: 0.75 }}>
                            {t.done ? (
                                <CheckCircle color="success" fontSize="small" aria-label="Done" />
                            ) : (
                                <RadioButtonUncheckedOutlined fontSize="small" sx={{ color: 'text.disabled' }} aria-label="To do" />
                            )}
                            <Box sx={{ minWidth: 0, flexGrow: 1 }}>
                                <Typography
                                    variant="body2"
                                    sx={{ fontWeight: 500, textDecoration: t.done ? 'line-through' : 'none', color: t.done ? 'text.secondary' : 'text.primary' }}
                                >
                                    {t.label}
                                </Typography>
                                {!t.done && (
                                    <Typography variant="caption" color="text.secondary">
                                        {t.hint}
                                    </Typography>
                                )}
                            </Box>
                            {!t.done && (
                                <Button size="small" onClick={() => void navigate(t.to)} sx={{ flexShrink: 0 }}>
                                    Go
                                </Button>
                            )}
                        </Stack>
                    ))}
                </Box>
            </CardContent>
        </Card>
    );
}
