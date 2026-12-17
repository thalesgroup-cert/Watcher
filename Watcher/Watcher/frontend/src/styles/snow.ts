import { keyframes } from '@mui/material';

// The snow of the Christmas theme: flakes drawn as radial gradients on a tile, and a tile that falls by exactly its own
// height, so the loop has no seam. Only `transform` moves (compositor, no repaint), nothing is created or removed at
// run time, and the still version (Calm, reduced motion) is the same picture without the animation.

type Flake = readonly [x: number, y: number, radius: number, alpha: number];

const dot = ([x, y, r, a]: Flake) => `radial-gradient(circle at ${x}px ${y}px, rgba(255,255,255,${a}) 0, rgba(255,255,255,${a}) ${(r * 0.55).toFixed(2)}px, transparent ${r}px)`;

const tile = (flakes: readonly Flake[]) => flakes.map(dot).join(', ');

// Positions are fixed by hand, spread so that no two tiles side by side make a line or a grid.
const FINE: readonly Flake[] = [[12, 20, 1.6, 0.7], [58, 6, 1.2, 0.5], [97, 51, 1.8, 0.75], [141, 18, 1.3, 0.55], [30, 77, 1.4, 0.6], [73, 112, 1.9, 0.8], [118, 88, 1.2, 0.5], [150, 140, 1.7, 0.7], [44, 148, 1.3, 0.55], [8, 119, 1.1, 0.45]];
const BOLD: readonly Flake[] = [[40, 30, 2.6, 0.8], [170, 66, 2.1, 0.65], [96, 140, 2.9, 0.85], [205, 190, 2.2, 0.7], [24, 205, 2.4, 0.75], [140, 12, 2.0, 0.6]];

// The backdrop: three depths, the far one fine and slow, the near one big and quick.
const FAR: readonly Flake[] = [[20, 30, 1.2, 0.5], [90, 80, 1.0, 0.4], [150, 20, 1.3, 0.55], [200, 120, 1.0, 0.4], [60, 160, 1.2, 0.5], [130, 190, 1.1, 0.45], [230, 60, 1.2, 0.5], [250, 210, 1.0, 0.4]];
const MID: readonly Flake[] = [[50, 40, 1.9, 0.65], [180, 100, 2.1, 0.7], [300, 30, 1.8, 0.6], [120, 220, 2.2, 0.75], [260, 260, 1.9, 0.65], [20, 300, 2.0, 0.7], [340, 170, 1.8, 0.6]];
const NEAR: readonly Flake[] = [[70, 60, 3.4, 0.7], [260, 190, 3.0, 0.6], [150, 330, 3.6, 0.75], [400, 90, 3.1, 0.65], [340, 380, 3.3, 0.7], [30, 250, 2.9, 0.6]];

export interface SnowLayer {
    className: string;
    size: number;
    flakes: readonly Flake[];
    seconds: number;
    /** Sideways sway in px, each layer on its own rhythm. */
    sway: number;
    swaySeconds: number;
}

export const BACKDROP_LAYERS: readonly SnowLayer[] = [
    { className: 'snow-far', size: 260, flakes: FAR, seconds: 34, sway: 14, swaySeconds: 11 },
    { className: 'snow-mid', size: 360, flakes: MID, seconds: 22, sway: 22, swaySeconds: 8 },
    { className: 'snow-near', size: 460, flakes: NEAR, seconds: 14, sway: 30, swaySeconds: 6 },
];

const fall = (size: number) => keyframes`
    from { transform: translate3d(0, 0, 0); }
    to { transform: translate3d(0, ${size}px, 0); }
`;
const swayBy = (px: number) => keyframes`
    from { translate: ${-px}px 0; }
    to { translate: ${px}px 0; }
`;

export function backdropLayerSx(layer: SnowLayer, moving: boolean) {
    const { size, flakes, seconds, sway, swaySeconds } = layer;
    return {
        position: 'absolute',
        left: -sway,
        right: -sway,
        top: -size,
        bottom: 0,
        backgroundImage: tile(flakes),
        backgroundSize: `${size}px ${size}px`,
        ...(moving && {
            willChange: 'transform',
            animation: `${fall(size)} ${seconds}s linear infinite, ${swayBy(sway)} ${swaySeconds}s ease-in-out infinite alternate`,
        }),
    } as const;
}

export const SNOW_MIN = 2;
export const SNOW_MAX = 14;
const H = 'var(--snow-h, 9px)';

const CAP = {
    backgroundImage: [
        'radial-gradient(ellipse 50% 100% at 50% 0, #F4FAFF 92%, transparent 100%)',
        'radial-gradient(ellipse 50% 100% at 50% 0, #DDEBF7 92%, transparent 100%)',
        'linear-gradient(#F4FAFF, #F4FAFF)',
    ].join(', '),
    backgroundSize: `30px ${H}, 23px calc(${H} * 0.7), 100% calc(${H} * 0.25)`,
    backgroundPosition: '0 0, 13px 0, 0 0',
    backgroundRepeat: 'repeat-x, repeat-x, no-repeat',
} as const;

const CARD_FLAKES = [
    { pseudo: '&::before', size: 160, flakes: FINE, seconds: 9 },
    { pseudo: '&::after', size: 220, flakes: BOLD, seconds: 15 },
] as const;

export function snowCardSx(falling: boolean) {
    const layers = Object.fromEntries(
        CARD_FLAKES.map(({ pseudo, size, flakes, seconds }) => [
            pseudo,
            {
                content: '""',
                position: 'absolute',
                left: 0,
                right: 0,
                top: -size,
                bottom: 0,
                pointerEvents: 'none',
                backgroundImage: tile(flakes),
                backgroundSize: `${size}px ${size}px`,
                opacity: 0.55,
                ...(falling && {
                    willChange: 'transform',
                    animation: `${fall(size)} ${seconds}s linear infinite`,
                    '@media (prefers-reduced-motion: reduce)': { animation: 'none' },
                }),
            },
        ]),
    );
    return {
        position: 'relative',
        ...CAP,
        ...layers,
    } as const;
}

const BURST: readonly Flake[] = [[40, 50, 3.2, 0.85], [170, 20, 2.6, 0.75], [300, 110, 3.6, 0.9], [90, 190, 2.8, 0.8], [250, 260, 3.4, 0.85], [20, 330, 3.0, 0.8], [350, 380, 2.7, 0.75], [160, 440, 3.5, 0.9], [420, 200, 3.1, 0.8], [480, 330, 2.9, 0.8], [520, 60, 3.3, 0.85], [560, 480, 2.6, 0.75]];
const BURST_SIZE = 600;

const burst = keyframes`
    0% { opacity: 0; transform: translate3d(0, 0, 0); }
    12% { opacity: 1; }
    80% { opacity: 1; }
    100% { opacity: 0; transform: translate3d(0, ${BURST_SIZE * 2}px, 0); }
`;

export const burstSx = {
    display: 'none',
    position: 'absolute',
    left: 0,
    right: 0,
    top: -BURST_SIZE * 2,
    bottom: 0,
    backgroundImage: tile(BURST),
    backgroundSize: `${BURST_SIZE}px ${BURST_SIZE}px`,
    willChange: 'transform, opacity',
} as const;

export const burstActiveSx = { display: 'block', animation: `${burst} 2.6s cubic-bezier(0.3, 0.1, 0.6, 1) forwards` } as const;

export const groundSx = {
    position: 'absolute',
    left: 0,
    right: 0,
    bottom: 0,
    height: `calc(${H} * 1.9)`,
    opacity: 0.92,
    backgroundImage: [
        'radial-gradient(ellipse 50% 100% at 50% 100%, #F4FAFF 92%, transparent 100%)',
        'radial-gradient(ellipse 50% 100% at 50% 100%, #DDEBF7 92%, transparent 100%)',
        'linear-gradient(#F4FAFF, #F4FAFF)',
    ].join(', '),
    backgroundSize: '72px 100%, 51px 72%, 100% 34%',
    backgroundPosition: '0 100%, 31px 100%, 0 100%',
    backgroundRepeat: 'repeat-x, repeat-x, no-repeat',
} as const;

export const snowGlobalStyles = {
    '@keyframes snow-shake': {
        '0%, 100%': { transform: 'none' },
        '10%': { transform: 'translate(-3px, 1px) rotate(-0.45deg)' },
        '22%': { transform: 'translate(3px, -2px) rotate(0.45deg)' },
        '34%': { transform: 'translate(-3px, 2px) rotate(-0.35deg)' },
        '46%': { transform: 'translate(2px, -1px) rotate(0.3deg)' },
        '60%': { transform: 'translate(-1px, 1px) rotate(-0.15deg)' },
        '78%': { transform: 'translate(1px, 0) rotate(0.08deg)' },
    },
    '@keyframes snow-hat-shake': {
        '0%, 100%': { transform: 'rotate(0deg)' },
        '15%': { transform: 'rotate(-9deg)' },
        '35%': { transform: 'rotate(8deg)' },
        '55%': { transform: 'rotate(-5deg)' },
        '75%': { transform: 'rotate(3deg)' },
    },
    'html[data-snow-shake="true"] .MuiCard-root': { animation: 'snow-shake 0.9s ease-in-out' },
    'html[data-snow-shake="true"] .santa-hat': { animation: 'snow-hat-shake 0.9s ease-in-out', transformOrigin: '30% 90%' },
    '@media (prefers-reduced-motion: reduce)': {
        'html[data-snow-shake="true"] .MuiCard-root, html[data-snow-shake="true"] .santa-hat': { animation: 'none' },
    },
} as const;