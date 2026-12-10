import { useEffect, type RefObject } from 'react';
import { SNOW_MAX, SNOW_MIN } from './snow';

/** The page is shaken once the snow has piled up: it takes this long to go from a dusting to the full height. */
const GROW_MS = 75_000;
/** The snow is updated this often: a repaint of the cards each time, so not too quick. */
const TICK_MS = 2_000;
/** How long the cap takes to fall at a shake, then how long until the snow starts piling up again. */
const FALL_MS = 700;
const REST_MS = 3_200;
const JOLT_MS = 1_000;

/** Any code (or the console) can shake the snow: `window.dispatchEvent(new Event('watcher:snow-shake'))`. */
export const SNOW_SHAKE_EVENT = 'watcher:snow-shake';

const toPx = (level: number) => `${(SNOW_MIN + level * (SNOW_MAX - SNOW_MIN)).toFixed(2)}px`;

/**
 * The snow globe of the Christmas theme. `--snow-h` (on the page) is the height of the snow lying on the cards and on
 * the ground: it grows a little every two seconds, then the page is shaken, the snow falls, and it starts again.
 * Without motion (Calm, or a system that asks for less) the snow stays at half height and nothing is shaken.
 */
export function useSnowGlobe(backdrop: RefObject<HTMLElement | null>, enabled: boolean, moving: boolean) {
    useEffect(() => {
        if (!enabled) return undefined;
        const root = document.documentElement;
        const node = backdrop.current;
        const set = (level: number) => root.style.setProperty('--snow-h', toPx(level));

        if (!moving) {
            set(0.5);
            return () => root.style.removeProperty('--snow-h');
        }

        let level = 0.1; // a light dusting at the start
        let shaking = false;
        let frame = 0;
        const timers: number[] = [];
        set(level);

        const shake = () => {
            if (shaking || document.hidden) return;
            shaking = true;
            root.setAttribute('data-snow-shake', 'true');
            node?.setAttribute('data-shake', 'true');
            // The snow on the edges falls, faster and faster
            const from = level;
            const start = performance.now();
            const fall = (now: number) => {
                const k = Math.min(1, (now - start) / FALL_MS);
                set(from * (1 - k * k));
                if (k < 1) frame = requestAnimationFrame(fall);
            };
            frame = requestAnimationFrame(fall);
            timers.push(window.setTimeout(() => root.removeAttribute('data-snow-shake'), JOLT_MS));
            timers.push(
                window.setTimeout(() => {
                    node?.removeAttribute('data-shake');
                    level = 0;
                    set(level);
                    shaking = false;
                }, REST_MS),
            );
        };

        const tick = window.setInterval(() => {
            if (shaking || document.hidden) return;
            level = Math.min(1, level + TICK_MS / GROW_MS);
            set(level);
            if (level >= 1) shake();
        }, TICK_MS);

        window.addEventListener(SNOW_SHAKE_EVENT, shake);
        return () => {
            window.removeEventListener(SNOW_SHAKE_EVENT, shake);
            window.clearInterval(tick);
            timers.forEach((t) => window.clearTimeout(t));
            if (frame) cancelAnimationFrame(frame);
            root.removeAttribute('data-snow-shake');
            node?.removeAttribute('data-shake');
            root.style.removeProperty('--snow-h');
        };
    }, [backdrop, enabled, moving]);
}