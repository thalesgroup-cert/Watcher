import { Box, ToggleButton, ToggleButtonGroup, Typography } from '@mui/material';
import { INSIGHT_WINDOWS } from '../lib/insightsWindow';

const dayLabel = (iso: string) => {
    const [y, m, d] = iso.split('-').map(Number);
    return new Date(y, m - 1, d).toLocaleDateString('en-GB', { day: 'numeric', month: 'short' });
};

/** The window of the Insights charts (7, 30 or 90 days) and the dates it covers. */
export function WindowPicker({ days, onChange, dates }: { days: number; onChange: (days: number) => void; dates?: string[] }) {
    return (
        <Box data-testid="insights-window" sx={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 1.5 }}>
            <ToggleButtonGroup size="small" exclusive value={days} onChange={(_, value: number | null) => value && onChange(value)} aria-label="Period of the charts">
                {INSIGHT_WINDOWS.map((d) => (
                    <ToggleButton key={d} value={d} sx={{ px: 1.5 }}>
                        {d} days
                    </ToggleButton>
                ))}
            </ToggleButtonGroup>
            {dates && dates.length > 0 && (
                <Typography variant="caption" color="text.secondary" data-testid="insights-window-dates">
                    {dayLabel(dates[0])} to {dayLabel(dates[dates.length - 1])}
                </Typography>
            )}
        </Box>
    );
}
