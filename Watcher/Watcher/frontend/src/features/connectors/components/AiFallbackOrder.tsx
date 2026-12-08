import { useState, type ReactNode } from 'react';
import { Box, Card, CardContent, Chip, CircularProgress, Collapse, IconButton, Stack, Tooltip, Typography } from '@mui/material';
import ArrowDownwardRounded from '@mui/icons-material/ArrowDownwardRounded';
import ArrowUpwardRounded from '@mui/icons-material/ArrowUpwardRounded';
import ExpandLess from '@mui/icons-material/ExpandLess';
import ExpandMore from '@mui/icons-material/ExpandMore';
import InfoOutlined from '@mui/icons-material/InfoOutlined';
import LowPriorityRounded from '@mui/icons-material/LowPriorityRounded';
import StarRounded from '@mui/icons-material/StarRounded';
import { useSetDefaultLlm, useSetLlmFallbackOrder } from '../hooks';
import type { Connector } from '../types';

export const LOCAL_AI = 'local_llm';

export const AI_CATEGORY = 'Artificial Intelligence';

export const isAiConnector = (c: Connector) => c.category === AI_CATEGORY;

const LOGO_BASE = '/static/frontend/images/connectors/';

const OPEN_KEY = 'watcher.connectors.fallbackOrderOpen';

const readOpen = () => {
    try {
        return localStorage.getItem(OPEN_KEY) !== 'no';
    } catch {
        return true;
    }
};

function AiLogo({ connector, dimmed = false }: { connector: Connector; dimmed?: boolean }) {
    const [failed, setFailed] = useState(false);
    if (failed) return null;
    return (
        <Box
            component="img"
            src={`${LOGO_BASE}${connector.id}.png`}
            alt=""
            onError={() => setFailed(true)}
            sx={{ width: 18, height: 18, objectFit: 'contain', flexShrink: 0, opacity: dimmed ? 0.5 : 1 }}
        />
    );
}

function skippedReason(c: Connector): string | null {
    if (c.status !== 'configured') return 'Not configured: skipped';
    if (c.paused) return 'Paused: skipped';
    return null;
}

function Step({ rank, children, actions }: { rank: string; children: ReactNode; actions?: ReactNode }) {
    return (
        <Box component="li" sx={{ display: 'flex', alignItems: 'center', gap: 1.5, py: 0.25, px: 1.5, borderRadius: 1, bgcolor: 'action.hover' }}>
            <Typography variant="caption" color="text.secondary" sx={{ width: 20, textAlign: 'right', fontWeight: 700 }}>
                {rank}
            </Typography>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexGrow: 1, minWidth: 0 }}>{children}</Box>
            {actions}
        </Box>
    );
}

export function AiFallbackOrder({ connectors }: { connectors: Connector[] }) {
    const save = useSetLlmFallbackOrder();
    const setDefault = useSetDefaultLlm();
    const [open, setOpen] = useState(readOpen);
    const toggle = () =>
        setOpen((wasOpen) => {
            try {
                localStorage.setItem(OPEN_KEY, wasOpen ? 'no' : 'yes');
            } catch {
                /* storage unavailable: the choice lasts until the page is left */
            }
            return !wasOpen;
        });

    const ais = connectors.filter(isAiConnector);
    const defaultAi = ais.find((c) => c.is_default_llm);
    const localAi = ais.find((c) => c.id === LOCAL_AI);
    const ranked = ais
        .filter((c) => c.id !== LOCAL_AI && c.llm_fallback_order != null)
        .sort((a, b) => (a.llm_fallback_order ?? 0) - (b.llm_fallback_order ?? 0));
    const ids = ranked.map((c) => c.id);
        const busy = save.isPending || setDefault.isPending;
    const defaultSkipped = defaultAi ? skippedReason(defaultAi) : null;

    const move = (index: number, delta: number) => {
        const order = [...ids];
        [order[index], order[index + delta]] = [order[index + delta], order[index]];
        save.mutate(order);
    };
    const promote = (c: Connector) => setDefault.mutate({ id: c.id, isDefault: true });

    const chain = [...new Set([defaultAi?.name, ...ranked.filter((c) => !skippedReason(c)).map((c) => c.name), localAi?.name ?? 'Local AI'])]
        .filter(Boolean)
        .join(' → ');

    let rank = 1;
    return (
        <Card component="section" aria-label="AI fallback order" data-testid="ai-fallback-order" sx={{ width: 'fit-content', minWidth: 420, maxWidth: '100%' }}>
            <CardContent sx={{ py: 1.5, '&:last-child': { pb: 1.5 } }}>
                <Box onClick={toggle} sx={{ display: 'flex', alignItems: 'center', gap: 1, cursor: 'pointer' }}>
                    <LowPriorityRounded fontSize="small" color="primary" />
                    <Typography variant="subtitle1" component="h2" sx={{ fontWeight: 700 }}>
                        AI fallback order
                    </Typography>
                        <Tooltip title="If the default AI fails, the AIs below take over in this order. An AI joins the list once its test succeeds, and leaves it when it is paused or its settings change. The local AI always comes last.">
                        <InfoOutlined fontSize="small" color="action" onClick={(e) => e.stopPropagation()} />
                    </Tooltip>
                    {busy && <CircularProgress size={16} sx={{ ml: 1 }} />}
                    <Box sx={{ flexGrow: 1 }} />
                    {!open && (
                        <Typography variant="body2" color="text.secondary" noWrap sx={{ minWidth: 0 }}>
                            {chain}
                        </Typography>
                    )}
                    <IconButton
                        size="small"
                        aria-label={open ? 'Fold the AI fallback order' : 'Unfold the AI fallback order'}
                        aria-expanded={open}
                        aria-controls="ai-fallback-order-content"
                        data-testid="ai-fallback-order-toggle"
                    >
                        {open ? <ExpandLess /> : <ExpandMore />}
                    </IconButton>
                </Box>

                <Collapse in={open} id="ai-fallback-order-content">
                    <Stack component="ol" spacing={0.5} sx={{ listStyle: 'none', m: 0, p: 0, mt: 1 }}>
                        <Step
                            rank={String(rank++)}
                            actions={
                                defaultAi &&
                                ranked.length > 0 && (
                                    <Tooltip title={`Make ${ranked[0].name} the default AI`}>
                                        <span>
                                            <IconButton
                                                size="small"
                                                aria-label={`Swap ${defaultAi.name} with ${ranked[0].name}`}
                                                disabled={busy || !!skippedReason(ranked[0])}
                                                onClick={() => promote(ranked[0])}
                                            >
                                                <ArrowDownwardRounded fontSize="small" />
                                            </IconButton>
                                        </span>
                                    </Tooltip>
                                )
                            }
                        >
                            <StarRounded fontSize="small" color="primary" />
                            {defaultAi && <AiLogo connector={defaultAi} />}
                            {defaultAi ? (
                                <Typography variant="body2">
                                    <strong>{defaultAi.name}</strong>{' '}
                                    <Typography component="span" variant="body2" color="text.secondary">
                                        (default AI)
                                    </Typography>
                                </Typography>
                            ) : (
                                <Typography variant="body2" color="text.secondary" sx={{ fontStyle: 'italic' }}>
                                    No default AI: switch "Default AI" on a card
                                </Typography>
                            )}
                            {defaultSkipped && <Chip size="small" variant="outlined" color="warning" label={defaultSkipped} />}
                        </Step>

                        {ranked.length === 0 && (
                            <Typography component="li" variant="body2" color="text.secondary" sx={{ px: 1.5, py: 0.25, fontStyle: 'italic' }}>
                                No fallback AI yet: an AI is added here once its test succeeds on its card.
                            </Typography>
                        )}

                        {ranked.map((c, index) => {
                            const reason = skippedReason(c);
                            return (
                                <Step
                                    key={c.id}
                                    rank={String(rank++)}
                                    actions={
                                        <Stack direction="row" spacing={0.5}>
                                            <Tooltip title={index === 0 ? 'Make it the default AI' : 'Move up'}>
                                                <span>
                                                    <IconButton
                                                        size="small"
                                                        aria-label={index === 0 ? `Make ${c.name} the default AI` : `Move ${c.name} up`}
                                                        disabled={busy || (index === 0 && !!reason)}
                                                        onClick={() => (index === 0 ? promote(c) : move(index, -1))}
                                                    >
                                                        <ArrowUpwardRounded fontSize="small" />
                                                    </IconButton>
                                                </span>
                                            </Tooltip>
                                            <Tooltip title="Move down">
                                                <span style={index === ranked.length - 1 ? { visibility: 'hidden' } : undefined}>
                                                    <IconButton
                                                        size="small"
                                                        aria-label={`Move ${c.name} down`}
                                                        disabled={busy || index === ranked.length - 1}
                                                        onClick={() => move(index, 1)}
                                                    >
                                                        <ArrowDownwardRounded fontSize="small" />
                                                    </IconButton>
                                                </span>
                                            </Tooltip>
                                        </Stack>
                                    }
                                >
                                    <AiLogo connector={c} dimmed={!!reason} />
                                    <Typography variant="body2" sx={reason ? { color: 'text.secondary', textDecoration: 'line-through' } : undefined}>
                                        {c.name}
                                    </Typography>
                                    {reason && <Chip size="small" variant="outlined" color="warning" label={reason} />}
                                </Step>
                            );
                        })}

                        <Step rank={String(rank)}>
                            {localAi && <AiLogo connector={localAi} />}
                            <Typography variant="body2" color="text.secondary">
                                {localAi?.name ?? 'Local AI'} <Typography component="span" variant="caption">(always last)</Typography>
                            </Typography>
                            {localAi?.paused && <Chip size="small" variant="outlined" color="warning" label="Paused: skipped" />}
                        </Step>
                    </Stack>
                </Collapse>
            </CardContent>
        </Card>
    );
}