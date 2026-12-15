import { type ReactNode, useState } from 'react';
import { Box, Button, Chip, Dialog, DialogActions, DialogContent, DialogTitle, Stack, TextField, Typography } from '@mui/material';
import AddAlertOutlined from '@mui/icons-material/AddAlertOutlined';
import { fonts } from '../../../styles/theme';
import { statusMeta } from '../catalog';
import type { TheHiveCheck, Threat, ThreatSource, ThreatStatus } from '../types';

/** What the analyst is asked about: one alert, or the alerts of a selection that have no TheHive ticket. */
export type TheHivePromptState =
    | { kind: 'one'; threat: Threat; status: ThreatStatus; preview: TheHiveCheck['preview'] }
    | { kind: 'many'; status: ThreatStatus; ids: number[]; creating: number; commenting: number };

interface TheHivePromptProps {
    prompt: TheHivePromptState | null;
    pending: boolean;
    /** true: create the TheHive alert(s) with the status change; false: change the status only (also Esc or a click outside). */
    onAnswer: (create: boolean, note: string) => void;
}

const SOURCE_LABELS: Record<ThreatSource, string> = {
    dnstwist: 'Look-alike',
    certstream_keyword: 'Certificate',
    subdomain_takeover: 'Subdomain takeover',
};
const SEVERITIES = ['', 'Low', 'Medium', 'High', 'Critical'];
export const NOTE_MAX = 500;

function Detail({ label, children }: { label: string; children: ReactNode }) {
    return (
        <Box>
            <Typography variant="overline" color="text.secondary" sx={{ lineHeight: 1.6, display: 'block' }}>
                {label}
            </Typography>
            <Box sx={{ overflowWrap: 'anywhere' }}>{children}</Box>
        </Box>
    );
}

const StatusValue = ({ status }: { status: ThreatStatus }) => {
    const meta = statusMeta(status);
    return <Chip size="small" label={meta.label} color={meta.color} />;
};

function PromptForm({ prompt, pending, onAnswer }: { prompt: TheHivePromptState; pending: boolean; onAnswer: TheHivePromptProps['onAnswer'] }) {
    const [note, setNote] = useState('');
    const many = prompt.kind === 'many';
    const count = prompt.kind === 'many' ? prompt.creating : 1;
    return (
        <form
            onSubmit={(e) => {
                e.preventDefault();
                onAnswer(true, note.trim());
            }}
        >
            <DialogTitle id="thehive-prompt-title">
                <Stack direction="row" spacing={1.5} sx={{ alignItems: 'center' }}>
                    <Box sx={{ width: 28, height: 28, display: 'grid', placeItems: 'center', color: 'primary.main' }}>
                        <AddAlertOutlined />
                    </Box>
                    <span>{many ? `Create TheHive alerts for ${count} alert${count === 1 ? '' : 's'}?` : 'Create a TheHive alert for this alert?'}</span>
                </Stack>
            </DialogTitle>
            <DialogContent>
                <Stack spacing={2.5} sx={{ pt: 1 }}>
                    {prompt.kind === 'many' ? (
                        <>
                            <Typography variant="body2" color="text.secondary">
                                {prompt.creating} of {prompt.ids.length} selected alerts {prompt.creating === 1 ? 'has' : 'have'} no TheHive ticket. The others get a comment.
                            </Typography>
                            <Detail label="New status">
                                <StatusValue status={prompt.status} />
                            </Detail>
                            <Detail label="TheHive alerts created">
                                <Typography variant="body2">{prompt.creating}</Typography>
                            </Detail>
                            <Detail label="Tickets commented">
                                <Typography variant="body2">{prompt.commenting}</Typography>
                            </Detail>
                        </>
                    ) : (
                        <>
                            <Typography variant="body2" color="text.secondary">
                                No TheHive ticket exists for {prompt.threat.domain_name}. The alert below is created together with the status change. Nothing is sent to Slack, Citadel or by email.
                            </Typography>
                            <Detail label="Domain">
                                <Typography sx={{ fontFamily: fonts.mono, fontSize: 13, fontWeight: 600 }}>{prompt.threat.domain_name}</Typography>
                            </Detail>
                            <Stack direction="row" spacing={4}>
                                <Detail label="New status">
                                    <StatusValue status={prompt.status} />
                                </Detail>
                                <Detail label="Source">
                                    <Typography variant="body2">{SOURCE_LABELS[prompt.threat.source]}</Typography>
                                </Detail>
                                {prompt.preview && (
                                    <Detail label="Severity">
                                        <Typography variant="body2">{SEVERITIES[prompt.preview.severity] ?? prompt.preview.severity}</Typography>
                                    </Detail>
                                )}
                            </Stack>
                            {prompt.preview && (
                                <Detail label="TheHive alert title">
                                    <Typography sx={{ fontFamily: fonts.mono, fontSize: 12 }}>{prompt.preview.title}</Typography>
                                </Detail>
                            )}
                        </>
                    )}
                    <TextField
                        label="Why? (optional)"
                        value={note}
                        onChange={(e) => setNote(e.target.value.slice(0, NOTE_MAX))}
                        // Enter adds a line here: Ctrl+Enter creates the alert
                        onKeyDown={(e) => {
                            if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
                                e.preventDefault();
                                if (!pending) onAnswer(true, note.trim());
                            }
                        }}
                        disabled={pending}
                        multiline
                        minRows={2}
                        maxRows={5}
                        fullWidth
                        helperText={`Added to the TheHive alert and to the activity. ${note.length}/${NOTE_MAX}`}
                        slotProps={{ htmlInput: { maxLength: NOTE_MAX } }}
                    />
                </Stack>
            </DialogContent>
            <DialogActions>
                <Button color="inherit" disabled={pending} onClick={() => onAnswer(false, '')}>
                    No
                </Button>
                {/* Enter answers Create: the focus starts here, not on No */}
                <Button type="submit" variant="contained" disabled={pending} autoFocus>
                    {pending ? 'Creating…' : 'Create'}
                </Button>
            </DialogActions>
        </form>
    );
}

/** The TheHive question after suspected or confirmed, laid out like the MISP export: what is sent, then No or Create. */
export function TheHivePrompt({ prompt, pending, onAnswer }: TheHivePromptProps) {
    return (
        <Dialog open={prompt !== null} onClose={() => !pending && onAnswer(false, '')} maxWidth="sm" fullWidth aria-labelledby="thehive-prompt-title">
            {/* Remounted on each opening, as the MISP export is. */}
            {prompt && <PromptForm prompt={prompt} pending={pending} onAnswer={onAnswer} />}
        </Dialog>
    );
}
