import { useState, type ReactNode } from 'react';
import { Box, Button, Card, CardContent, Chip, CircularProgress, IconButton, MenuItem, Stack, TextField, Tooltip, Typography } from '@mui/material';
import AddRounded from '@mui/icons-material/AddRounded';
import ArrowDownwardRounded from '@mui/icons-material/ArrowDownwardRounded';
import ArrowUpwardRounded from '@mui/icons-material/ArrowUpwardRounded';
import CloseRounded from '@mui/icons-material/CloseRounded';
import LowPriorityRounded from '@mui/icons-material/LowPriorityRounded';
import MemoryRounded from '@mui/icons-material/MemoryRounded';
import StarRounded from '@mui/icons-material/StarRounded';
import { useSetLlmFallbackOrder } from '../hooks';
import type { Connector } from '../types';

/** The local AI (llm container) is always tried last: it never takes a rank. */
export const LOCAL_AI = 'local_llm';

export const isAiConnector = (c: Connector) => c.category === 'Artificial Intelligence';

/** Why a ranked AI is passed over when its turn comes, or null when it is tried. */
function skippedReason(c: Connector): string | null {
    if (c.is_default_llm) return 'Default AI, already tried first';
    if (c.status !== 'configured') return 'Not configured: skipped';
    if (c.paused) return 'Paused: skipped';
    return null;
}

function Step({ rank, children, actions }: { rank: string; children: ReactNode; actions?: ReactNode }) {
    return (
        <Box component="li" sx={{ display: 'flex', alignItems: 'center', gap: 1.5, py: 0.75, px: 1.5, borderRadius: 1, bgcolor: 'action.hover' }}>
            <Typography variant="caption" color="text.secondary" sx={{ width: 20, textAlign: 'right', fontWeight: 700 }}>
                {rank}
            </Typography>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexGrow: 1, minWidth: 0 }}>{children}</Box>
            {actions}
        </Box>
    );
}

/**
 * The order in which the AIs write the summaries: the default AI, then the ranked fallbacks, then the local AI.
 * The superuser adds, removes and moves the fallbacks; every change saves the whole order.
 */
export function AiFallbackOrder({ connectors }: { connectors: Connector[] }) {
    const save = useSetLlmFallbackOrder();
    const [toAdd, setToAdd] = useState('');

    const ais = connectors.filter(isAiConnector);
    const defaultAi = ais.find((c) => c.is_default_llm);
    const localAi = ais.find((c) => c.id === LOCAL_AI);
    const ranked = ais
        .filter((c) => c.id !== LOCAL_AI && c.llm_fallback_order != null)
        .sort((a, b) => (a.llm_fallback_order ?? 0) - (b.llm_fallback_order ?? 0));
    const addable = ais.filter((c) => c.id !== LOCAL_AI && c.llm_fallback_order == null && !c.is_default_llm && c.status === 'configured');
    const ids = ranked.map((c) => c.id);
    const busy = save.isPending;

    const move = (index: number, delta: number) => {
        const order = [...ids];
        [order[index], order[index + delta]] = [order[index + delta], order[index]];
        save.mutate(order);
    };
    const add = () => {
        if (!toAdd) return;
        save.mutate([...ids, toAdd], { onSuccess: () => setToAdd('') });
    };

    let rank = 1;
    return (
        <Card component="section" aria-label="AI fallback order" data-testid="ai-fallback-order" sx={{ mb: 3 }}>
            <CardContent>
                <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mb: 0.5 }}>
                    <LowPriorityRounded fontSize="small" color="primary" />
                    <Typography variant="h3" component="h2">
                        AI fallback order
                    </Typography>
                    {busy && <CircularProgress size={16} sx={{ ml: 1 }} />}
                </Box>
                <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
                    The default AI writes the summaries. When it fails or does not answer, the AIs below take over one after the other, in this
                    order. A configured AI that is not in this list is never used as a fallback. The local AI comes last, when none answered.
                </Typography>

                <Stack component="ol" spacing={0.75} sx={{ listStyle: 'none', m: 0, p: 0, mb: 2, maxWidth: 720 }}>
                    <Step rank={String(rank++)}>
                        <StarRounded fontSize="small" color="primary" />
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
                    </Step>

                    {ranked.map((c, index) => {
                        const reason = skippedReason(c);
                        return (
                            <Step
                                key={c.id}
                                rank={String(rank++)}
                                actions={
                                    <Stack direction="row" spacing={0.5}>
                                        <Tooltip title="Move up">
                                            <span>
                                                <IconButton size="small" aria-label={`Move ${c.name} up`} disabled={busy || index === 0} onClick={() => move(index, -1)}>
                                                    <ArrowUpwardRounded fontSize="small" />
                                                </IconButton>
                                            </span>
                                        </Tooltip>
                                        <Tooltip title="Move down">
                                            <span>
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
                                        <Tooltip title="Remove from the fallback order">
                                            <span>
                                                <IconButton
                                                    size="small"
                                                    color="error"
                                                    aria-label={`Remove ${c.name} from the fallback order`}
                                                    disabled={busy}
                                                    onClick={() => save.mutate(ids.filter((id) => id !== c.id))}
                                                >
                                                    <CloseRounded fontSize="small" />
                                                </IconButton>
                                            </span>
                                        </Tooltip>
                                    </Stack>
                                }
                            >
                                <Typography variant="body2" sx={reason ? { color: 'text.secondary', textDecoration: 'line-through' } : undefined}>
                                    {c.name}
                                </Typography>
                                {reason && <Chip size="small" variant="outlined" color="warning" label={reason} />}
                            </Step>
                        );
                    })}

                    <Step rank={String(rank)}>
                        <MemoryRounded fontSize="small" color="action" />
                        <Typography variant="body2" color="text.secondary">
                            {localAi?.name ?? 'Local AI'} <Typography component="span" variant="caption">(always last)</Typography>
                        </Typography>
                        {localAi?.paused && <Chip size="small" variant="outlined" color="warning" label="Paused: skipped" />}
                    </Step>
                </Stack>

                <Stack direction="row" spacing={1} sx={{ alignItems: 'center' }}>
                    <TextField
                        select
                        size="small"
                        label="Add a fallback AI"
                        value={toAdd}
                        disabled={busy || addable.length === 0}
                        onChange={(e) => setToAdd(e.target.value)}
                        helperText={addable.length === 0 ? 'No other configured AI to add' : undefined}
                        sx={{ minWidth: 280 }}
                    >
                        {addable.map((c) => (
                            <MenuItem key={c.id} value={c.id}>
                                {c.name}
                            </MenuItem>
                        ))}
                    </TextField>
                    <Button variant="contained" size="small" startIcon={<AddRounded />} disabled={busy || !toAdd} onClick={add}>
                        Add as fallback #{ranked.length + 1}
                    </Button>
                </Stack>
            </CardContent>
        </Card>
    );
}
