import { Alert, Box, Checkbox, CircularProgress, FormControlLabel, Stack, Switch, Typography } from '@mui/material';
import { getErrorMessage } from '../../../api/client';
import { useMySubscriptions, useSaveMySubscription } from '../hooks';
import type { MySubscription } from '../types';

function ModuleRow({ item, pending, onSave }: { item: MySubscription; pending: boolean; onSave: (change: { email?: boolean; flags?: Record<string, boolean> }) => void }) {
    return (
        <Box data-testid={`my-notifications-${item.module}`} sx={{ border: 1, borderColor: 'divider', borderRadius: 2, p: 2 }}>
            <Stack direction="row" sx={{ alignItems: 'center', gap: 2, flexWrap: 'wrap' }}>
                <Box sx={{ flexGrow: 1, minWidth: 0 }}>
                    <Typography sx={{ fontWeight: 700 }}>{item.label}</Typography>
                    <Typography variant="body2" color="text.secondary">
                        {item.available ? 'The alerts of this module, by e-mail.' : 'No e-mail is sent for this module for now.'}
                    </Typography>
                </Box>
                <FormControlLabel
                    control={
                        <Switch
                            checked={item.email}
                            disabled={pending || (!item.available && !item.email)}
                            onChange={(e) => onSave({ email: e.target.checked })}
                            slotProps={{ input: { 'aria-label': `E-mail from ${item.label}` } }}
                        />
                    }
                    label="E-mail"
                />
            </Stack>
            {item.email && item.flags.length > 0 && (
                <Stack direction="row" sx={{ flexWrap: 'wrap', columnGap: 2, mt: 1 }} role="group" aria-label={`Kinds of alert of ${item.label}`}>
                    {item.flags.map((f) => (
                        <FormControlLabel
                            key={f.name}
                            control={<Checkbox size="small" checked={f.value} disabled={pending} onChange={(e) => onSave({ flags: { [f.name]: e.target.checked } })} />}
                            label={<Typography variant="body2">{f.label}</Typography>}
                        />
                    ))}
                </Stack>
            )}
        </Box>
    );
}

/** For a user without the administration: which modules write to them by e-mail, and which kinds of alert. */
export function MyNotifications() {
    const { data = [], isLoading, error } = useMySubscriptions();
    const save = useSaveMySubscription();
    if (isLoading) return <CircularProgress size={24} />;
    return (
        <>
            {error && <Alert severity="error">{getErrorMessage(error, 'Failed to load your notifications.')}</Alert>}
            <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
                Choose what Watcher sends you by e-mail. It only changes your own mail: the channels of the whole instance are set by the administrators.
            </Typography>
            <Stack spacing={1.5} sx={{ maxWidth: 760 }}>
                {data.map((item) => (
                    <ModuleRow key={item.module} item={item} pending={save.isPending && save.variables?.module === item.module} onSave={(change) => save.mutate({ module: item.module, ...change })} />
                ))}
            </Stack>
        </>
    );
}
