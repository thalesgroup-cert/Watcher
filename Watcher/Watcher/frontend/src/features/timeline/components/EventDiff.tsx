import { Box, Chip, Typography } from '@mui/material';
import { STATUSES } from '../../dnsFinder/catalog';
import { fieldLabel } from '../catalog';
import { formatValue } from '../format';
import type { TimelineEvent } from '../types';

const isEmpty = (value: unknown) => value === null || value === undefined || value === '' || (Array.isArray(value) && value.length === 0);

function Value({ value, kind, status }: { value: unknown; kind: 'old' | 'new'; status?: boolean }) {
    const meta = status ? STATUSES.find((st) => st.value === value) : undefined;
    if (meta) return <Chip size="small" label={meta.label} color={meta.color} sx={{ height: 20, fontSize: 12, ...(kind === 'old' ? { opacity: 0.7 } : {}) }} />;
    if (isEmpty(value)) {
        return (
            <Typography sx={{ fontSize: 12, color: 'text.disabled', fontStyle: 'italic' }} component="span">
                empty
            </Typography>
        );
    }
    return (
        <Typography
            component="span"
            sx={{
                fontSize: 12,
                overflowWrap: 'anywhere',
                color: kind === 'old' ? 'error.main' : 'success.main',
                textDecoration: kind === 'old' ? 'line-through' : 'none',
            }}
        >
            {formatValue(value)}
        </Typography>
    );
}

/** Field-by-field, before and after. */
export function EventDiff({ diff, contentType }: { diff: TimelineEvent['diff']; contentType?: string }) {
    return (
        <Box data-testid="event-diff" sx={{ display: 'flex', flexDirection: 'column', gap: 0.75, p: 1.25, borderRadius: 1.5, bgcolor: 'action.hover' }}>
            {Object.entries(diff).map(([field, change]) => {
                // The statuses of a DNS alert wear the colour of the table; any other value is plain text
                const status = field === 'status' && contentType === 'dns_finder.alert';
                return (
                    <Box key={field} sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', columnGap: 0.75, rowGap: 0.25 }}>
                        <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 600 }}>
                            {fieldLabel(field, contentType)}:
                        </Typography>{' '}
                        <Value value={change?.old} kind="old" status={status} />{' '}
                        <Typography variant="caption" color="text.disabled" aria-label="to">
                            →
                        </Typography>{' '}
                        <Value value={change?.new} kind="new" status={status} />
                    </Box>
                );
            })}
        </Box>
    );
}
