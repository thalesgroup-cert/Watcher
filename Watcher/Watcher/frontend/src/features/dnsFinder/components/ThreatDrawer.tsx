import { type ReactNode, useState } from 'react';
import {
    Alert as MuiAlert,
    Box,
    Button,
    Chip,
    Divider,
    IconButton,
    ListItemText,
    Menu,
    MenuItem,
    Skeleton,
    Stack,
    ToggleButton,
    ToggleButtonGroup,
    Tooltip,
    Typography,
} from '@mui/material';
import { alpha } from '@mui/material/styles';
import ChevronLeft from '@mui/icons-material/ChevronLeft';
import ChevronRight from '@mui/icons-material/ChevronRight';
import Close from '@mui/icons-material/Close';
import EditOutlined from '@mui/icons-material/EditOutlined';
import IosShareOutlined from '@mui/icons-material/IosShareOutlined';
import { getErrorMessage } from '../../../api/client';
import { fonts } from '../../../styles/theme';
import { CopyValue } from '../../../ui/CopyValue';
import { SideDrawer } from '../../../ui/SideDrawer';
import { parseEventUuids } from '../../misp/MispExportDialog';
import { ObjectHistory } from '../../timeline/components/ObjectHistory';
import { dateAgo } from '../../timeline/format';
import { sourceMeta, STATUSES } from '../catalog';
import { certificateRows } from './certificateRows';
import { TheHiveLink } from '../../../ui/TheHiveLink';
import { ALERT_TYPE, TWISTED_TYPE, useTheHiveTicket, useThreat } from '../hooks';
import type { TheHiveCheck, Threat, ThreatStatus } from '../types';

export type ExportTarget = 'misp' | 'legitimate' | 'site';

function Section({ title, children }: { title: string; children: ReactNode }) {
    return (
        <Box component="section" sx={{ px: 2.5, py: 2 }}>
            <Typography variant="overline" color="text.secondary" component="h3" sx={{ display: 'block', mb: 1 }}>
                {title}
            </Typography>
            {children}
        </Box>
    );
}

/** Rows of a label and a value, the empty ones hidden; a string is the heading of a group, hidden when its rows are. */
function Details({ rows }: { rows: ([string, ReactNode] | string)[] }) {
    const filled = rows.filter((row) => typeof row === 'string' || (row[1] !== null && row[1] !== undefined && row[1] !== '' && row[1] !== false));
    const shown = filled.filter((row, i) => typeof row !== 'string' || (i + 1 < filled.length && typeof filled[i + 1] !== 'string'));
    return (
        <Box component="dl" sx={{ display: 'grid', gridTemplateColumns: 'max-content 1fr', columnGap: 2, rowGap: 1, m: 0 }}>
            {shown.map((row) => {
                if (typeof row === 'string') {
                    return (
                        <Typography key={row} component="dt" variant="caption" color="text.secondary" sx={{ gridColumn: '1 / -1', mt: 1, fontWeight: 600, textTransform: 'uppercase', letterSpacing: 0.4 }}>
                            {row}
                        </Typography>
                    );
                }
                const [label, value] = row;
                return (
                    <Box key={label} sx={{ display: 'contents' }}>
                        <Typography component="dt" variant="body2" color="text.secondary">
                            {label}
                        </Typography>
                        <Typography component="dd" variant="body2" sx={{ m: 0, minWidth: 0, overflowWrap: 'anywhere' }}>
                            {value}
                        </Typography>
                    </Box>
                );
            })}
        </Box>
    );
}

interface ThreatDrawerProps {
    open: boolean;
    id: number | null;
    initial?: Threat;
    onClose: () => void;
    previous?: Threat;
    next?: Threat;
    onNavigate: (threat: Threat) => void;
    /** Omitted when the user cannot change alerts. */
    onSetStatus?: (threat: Threat, status: ThreatStatus) => void;
    /** Opens the TheHive question for an alert that is suspected or confirmed and has no ticket. */
    onSendTheHive?: (threat: Threat, preview: TheHiveCheck['preview'], hasTicket: boolean) => void;
    onEdit?: (threat: Threat) => void;
    /** Export targets the user may use. */
    exports: ExportTarget[];
    onExport: (threat: Threat, target: ExportTarget) => void;
    pending: boolean;
    onAssetClick: (threat: Threat) => void;
}

/** One detected domain: what was found, why, what to do with it, and its history (alert + domain merged). */
export function ThreatDrawer({ open, id, initial, onClose, previous, next, onNavigate, onSetStatus, onSendTheHive, onEdit, exports, onExport, pending, onAssetClick }: ThreatDrawerProps) {
    const { data: threat, error } = useThreat(id, initial);
    const [menu, setMenu] = useState<HTMLElement | null>(null);
    const d = threat?.technical_details;
    // Asked when the sheet opens, and only by someone who can change the alert (the same right as the check)
    const { data: hive } = useTheHiveTicket(id, open && !!onSetStatus);
    const hiveOff = !hive || (!hive.ticket && /\boff\b/.test(hive.reason ?? ''));
    const uuids = parseEventUuids(threat?.misp_event_uuid);
    const pick = (target: ExportTarget) => {
        setMenu(null);
        if (threat) onExport(threat, target);
    };

    // The TheHive entry of the Export menu: open the ticket, send the alert, or say what to do first
    const sendable = threat?.status === 'suspected' || threat?.status === 'confirmed';
    const ticketLabel = hive?.ticket ? `${hive.ticket.type === 'case' ? 'Case' : 'Alert'} ${hive.ticket.id.replace(/^~/, '#')}` : '';
    let hiveEntry: { primary: string; secondary?: string; hint?: string; disabled?: boolean; onClick?: () => void } | null = null;
    if (threat && !hiveOff && hive && onSendTheHive) {
        const ticket = !!hive.ticket;
        hiveEntry = sendable && (ticket || hive.can_create)
            ? {
                primary: 'To TheHive',
                secondary: ticket ? `Already in TheHive (${ticketLabel}), comment it again` : 'Create the alert, the status stays',
                onClick: () => { setMenu(null); onSendTheHive(threat, hive.preview, ticket); },
            }
            : { primary: 'To TheHive', disabled: true, hint: 'Set Suspected or Confirmed first' };
    }

    return (
        <SideDrawer open={open} onClose={onClose} labelledBy="threat-drawer-title" width={600}>
            <Stack direction="row" spacing={1} sx={{ alignItems: 'center', px: 2.5, py: 2 }}>
                <Box sx={{ minWidth: 0, flexGrow: 1 }}>
                    <Typography variant="overline" color="text.secondary" sx={{ lineHeight: 1.4, display: 'block' }}>
                        {threat ? `${sourceMeta(threat.source).label} - #${threat.id}` : 'DNS threat'}
                    </Typography>
                    <CopyValue value={threat?.domain_name} label="Domain">
                        <Typography id="threat-drawer-title" variant="h3" component="h2" noWrap title={threat?.domain_name}>
                            {threat?.domain_name ?? <Skeleton width={220} />}
                        </Typography>
                    </CopyValue>
                </Box>
                <Tooltip title="Previous threat">
                    <span>
                        <IconButton aria-label="Previous threat" disabled={!previous} onClick={() => previous && onNavigate(previous)}>
                            <ChevronLeft />
                        </IconButton>
                    </span>
                </Tooltip>
                <Tooltip title="Next threat">
                    <span>
                        <IconButton aria-label="Next threat" disabled={!next} onClick={() => next && onNavigate(next)}>
                            <ChevronRight />
                        </IconButton>
                    </span>
                </Tooltip>
                <IconButton aria-label="Close details" onClick={onClose} edge="end">
                    <Close />
                </IconButton>
            </Stack>
            {threat && (
                <Stack spacing={1.5} sx={{ px: 2.5, pb: 2 }}>
                    <ToggleButtonGroup
                        size="small"
                        exclusive
                        value={threat.status}
                        disabled={!onSetStatus || pending}
                        onChange={(_, v: ThreatStatus | null) => v && onSetStatus?.(threat, v)}
                        aria-label="Status"
                        sx={{ flexWrap: 'wrap' }}
                    >
                        {STATUSES.map((s) => (
                            <ToggleButton
                                key={s.value}
                                value={s.value}
                                sx={(theme) => {
                                    // The colour of the status chip of the table: a dot on each choice, the whole choice once selected
                                    const main = s.color === 'default' ? theme.palette.text.secondary : theme.palette[s.color].main;
                                    return {
                                        px: 1.25,
                                        fontSize: 12,
                                        gap: 0.75,
                                        '&::before': { content: '""', width: 8, height: 8, borderRadius: '50%', bgcolor: main },
                                        '&.Mui-selected, &.Mui-selected:hover': { color: main, bgcolor: alpha(main, 0.18), borderColor: main },
                                    };
                                }}
                            >
                                {s.label}
                            </ToggleButton>
                        ))}
                    </ToggleButtonGroup>
                    <Stack direction="row" spacing={1}>
                        {onEdit && (
                            <Button size="small" variant="outlined" startIcon={<EditOutlined />} onClick={() => onEdit(threat)}>
                                Edit
                            </Button>
                        )}
                        {(exports.length > 0 || hiveEntry) && (
                            <>
                                <Button size="small" variant="outlined" startIcon={<IosShareOutlined />} onClick={(e) => setMenu(e.currentTarget)} aria-haspopup="menu">
                                    Export
                                </Button>
                                <Menu anchorEl={menu} open={menu !== null} onClose={() => setMenu(null)}>
                                    {hiveEntry && (
                                        <Tooltip title={hiveEntry.hint} disableHoverListener={!hiveEntry.hint} placement="left">
                                            <span>
                                                <MenuItem disabled={hiveEntry.disabled} onClick={hiveEntry.onClick} data-testid="export-thehive">
                                                    <ListItemText primary={hiveEntry.primary} secondary={hiveEntry.secondary} />
                                                </MenuItem>
                                            </span>
                                        </Tooltip>
                                    )}
                                    {exports.includes('misp') && (
                                        <MenuItem onClick={() => pick('misp')}>
                                            <ListItemText primary="To MISP" secondary={uuids.length ? `Already in ${uuids.length} event${uuids.length === 1 ? '' : 's'}` : 'Share the indicator'} />
                                        </MenuItem>
                                    )}
                                    {exports.includes('site') && (
                                        <MenuItem disabled={threat.monitored} onClick={() => pick('site')}>
                                            <ListItemText primary="To Website Monitoring" secondary={threat.monitored ? 'Already monitored' : 'Watch it, then resolve the threat'} />
                                        </MenuItem>
                                    )}
                                    {exports.includes('legitimate') && (
                                        <MenuItem disabled={threat.legitimate} onClick={() => pick('legitimate')}>
                                            <ListItemText primary="To Legitimate Domains" secondary={threat.legitimate ? 'Already legitimate' : 'It is ours, then resolve the threat'} />
                                        </MenuItem>
                                    )}
                                </Menu>
                            </>
                        )}
                        {threat.monitored && <Chip size="small" variant="outlined" label="In Website Monitoring" />}
                        {threat.legitimate && <Chip size="small" variant="outlined" color="success" label="Legitimate" />}
                    </Stack>
                </Stack>
            )}
            <Divider />

            <Box sx={{ flexGrow: 1, overflowY: 'auto' }}>
                {error && !threat ? (
                    <MuiAlert severity="error" sx={{ m: 2.5 }}>
                        {getErrorMessage(error, 'Failed to load the threat.')}
                    </MuiAlert>
                ) : !threat || !d ? (
                    <Box sx={{ p: 2.5 }}>
                        <Skeleton height={80} />
                    </Box>
                ) : (
                    <>
                        <Section title="Detection">
                            <Details
                                rows={[
                                    ['Why', sourceMeta(threat.source).description],
                                    [
                                        threat.corporate_dns ? 'Monitored domain' : 'Keyword',
                                        (threat.corporate_dns || threat.corporate_keyword) && (
                                            <Chip size="small" variant="outlined" label={threat.corporate_dns ?? threat.corporate_keyword} onClick={() => onAssetClick(threat)} />
                                        ),
                                    ],
                                    ['Technique', d.fuzzer],
                                    ['Provider', d.provider],
                                    ['CNAME target', d.cname_target && <CopyValue value={d.cname_target} label="CNAME target"><Box component="span" sx={{ fontFamily: fonts.mono, fontSize: 12 }}>{d.cname_target}</Box></CopyValue>],
                                    ['HTTP status', d.http_status_code],
                                    [
                                        'Suspicious',
                                        d.suspicious_verdict && (
                                            <Box component="span" data-testid="threat-suspicious">
                                                Seen in a reported phishing, judged <b>{d.suspicious_verdict}</b>
                                                {d.suspicious_analyzed_at ? ` (${dateAgo(d.suspicious_analyzed_at)})` : ''}
                                            </Box>
                                        ),
                                    ],
                                    ['Last checked', d.last_checked_at && dateAgo(d.last_checked_at)],
                                    ['Detected', dateAgo(threat.created_at)],
                                    [
                                        'TheHive',
                                        !hiveOff && hive && (
                                            <Box component="span" data-testid="thehive-indicator" sx={{ display: 'inline-flex', alignItems: 'center', gap: 1 }}>
                                                {hive.ticket ? (
                                                    <TheHiveLink
                                                        url={hive.ticket.url ?? ''}
                                                        label={hive.ticket.url ? undefined : `${hive.ticket.type === 'case' ? 'Case' : 'Alert'} ${hive.ticket.id.replace(/^~/, '#')}`}
                                                    />
                                                ) : (
                                                    <Chip size="small" label="Not sent" />
                                                )}
                                            </Box>
                                        ),
                                    ],
                                    [
                                        'MISP events',
                                        uuids.length > 0 && (
                                            <Box component="span" sx={{ fontFamily: fonts.mono, fontSize: 12, whiteSpace: 'pre-line' }}>
                                                {[...uuids].reverse().join('\n')}
                                            </Box>
                                        ),
                                    ],
                                    ...certificateRows(threat),
                                ]}
                            />
                        </Section>
                        {threat.comments && (
                            <Section title="Comments">
                                <Typography variant="body2" sx={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', borderLeft: 3, borderColor: 'divider', pl: 1.5 }}>
                                    {threat.comments}
                                </Typography>
                            </Section>
                        )}
                        <Divider />
                        <Section title="History">
                            <ObjectHistory
                                targets={[
                                    { contentType: ALERT_TYPE, objectId: threat.id },
                                    { contentType: TWISTED_TYPE, objectId: d.dns_twisted_id },
                                ]}
                                enabled={open}
                            />
                        </Section>
                    </>
                )}
            </Box>
        </SideDrawer>
    );
}
