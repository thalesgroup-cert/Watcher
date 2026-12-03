import { useUrlParams } from './useUrlParams';

export const INSIGHT_WINDOWS = [7, 30, 90] as const;
export const DEFAULT_WINDOW = 30;

/** The window of the Insights charts in days, kept in the address (?idays=): 7, 30 or 90. */
export function useInsightsWindow(): [number, (days: number) => void] {
    const { params, update } = useUrlParams();
    const asked = Number(params.get('idays'));
    const days = (INSIGHT_WINDOWS as readonly number[]).includes(asked) ? asked : DEFAULT_WINDOW;
    return [days, (value) => update({ idays: value === DEFAULT_WINDOW ? null : value })];
}

/** The query of a statistics request: nothing for the default window, so that the pages share one request. */
export const windowParams = (days: number) => (days === DEFAULT_WINDOW ? undefined : { days });
