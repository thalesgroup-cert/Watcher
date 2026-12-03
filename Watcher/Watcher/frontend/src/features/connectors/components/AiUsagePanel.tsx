import { Box, Skeleton, Typography } from '@mui/material';
import { BarChart } from '@mui/x-charts/BarChart';
import { countSeries, useSeriesColor } from '../../../ui/charts';
import { WindowPicker } from '../../../ui/WindowPicker';
import { useInsightsWindow } from '../../../lib/insightsWindow';
import { useAiUsage } from '../hooks';

const dayLabel = (iso: string) => {
    const [y, m, d] = iso.split('-').map(Number);
    return new Date(y, m - 1, d).toLocaleDateString('en-GB', { day: 'numeric', month: 'short' });
};
const compact = (n: number) => new Intl.NumberFormat('en-GB', { notation: 'compact', maximumFractionDigits: 1 }).format(n);
const dollars = (n: number) => (n === 0 ? '$0' : n < 0.01 ? '< $0.01' : `$${n.toFixed(2)}`);

const Tile = ({ label, value, hint }: { label: string; value: string; hint?: string }) => (
    <Box sx={{ border: 1, borderColor: 'divider', borderRadius: 1.5, px: 1.5, py: 1, minWidth: 0 }}>
        <Typography variant="caption" color="text.secondary">
            {label}
        </Typography>
        <Typography sx={{ fontWeight: 700, fontSize: 20, lineHeight: 1.2 }}>{value}</Typography>
        {hint && (
            <Typography variant="caption" color="text.secondary">
                {hint}
            </Typography>
        )}
    </Box>
);

/** What an AI connector used: calls, tokens and an estimate of the cost, over 7, 30 or 90 days. */
export function AiUsagePanel({ id }: { id: string }) {
    const [days, setDays] = useInsightsWindow();
    const { data } = useAiUsage(id, days);
    const color = useSeriesColor(0);
    return (
        <Box data-testid="ai-usage" sx={{ mt: 2 }}>
            <Typography variant="overline" color="text.secondary" component="h3" sx={{ display: 'block', mb: 0.5 }}>
                Usage
            </Typography>
            <WindowPicker days={days} onChange={setDays} dates={data?.perDay.map((d) => d.date)} />
            {!data ? (
                <Skeleton variant="rounded" height={150} sx={{ mt: 1.5 }} />
            ) : (
                <>
                    <Box sx={{ display: 'grid', gap: 1, gridTemplateColumns: { xs: 'repeat(2, minmax(0, 1fr))', sm: 'repeat(4, minmax(0, 1fr))' }, mt: 1.5 }}>
                        <Tile label="Calls" value={data.calls.toLocaleString('en-GB')} hint={data.failed ? `${data.failed} failed` : undefined} />
                        <Tile label="Tokens in" value={compact(data.promptTokens)} />
                        <Tile label="Tokens out" value={compact(data.completionTokens)} />
                        <Tile label="Estimated cost" value={dollars(data.cost)} hint="LiteLLM price list" />
                    </Box>
                    {data.calls === 0 ? (
                        <Typography variant="body2" color="text.secondary" sx={{ mt: 1.5 }}>
                            No call in the last {days} days.
                        </Typography>
                    ) : (
                        <Box sx={{ height: 150, mt: 1 }} data-testid="ai-usage-chart">
                            <BarChart
                                xAxis={[{ scaleType: 'band', data: data.perDay.map((d) => dayLabel(d.date)), categoryGapRatio: 0.35 }]}
                                yAxis={[{ tickMinStep: 1, width: 32 }]}
                                series={countSeries([{ data: data.perDay.map((d) => d.calls), label: 'Calls', color }])}
                                hideLegend
                                borderRadius={3}
                                grid={{ horizontal: true }}
                                margin={{ left: 0, right: 8, top: 8, bottom: 0 }}
                                sx={{ '& .MuiChartsGrid-line': { strokeDasharray: '2 4', opacity: 0.6 } }}
                            />
                        </Box>
                    )}
                </>
            )}
        </Box>
    );
}
