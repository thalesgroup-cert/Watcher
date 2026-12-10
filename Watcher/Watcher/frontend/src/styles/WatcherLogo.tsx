import { Box } from '@mui/material';
import { useThemeMode } from './ThemeModeProvider';
import { THEMES } from './themes';

/** A Santa hat, drawn to sit on the top left of the round logo: the red cap leaning to the right, a white band and a pompom. */
function SantaHat() {
    return (
        <svg viewBox="0 0 100 80" aria-hidden="true" className="santa-hat" style={{ display: 'block', width: '100%', height: '100%', overflow: 'visible' }}>
            <path d="M14 58 C 18 30, 38 10, 70 12 C 64 24, 70 44, 90 56 Z" fill="#E5484D" />
            <path d="M52 16 C 50 30, 56 46, 76 57 L 90 56 C 70 44, 64 24, 70 12 C 63 11, 57 12, 52 16 Z" fill="#B8323A" opacity="0.55" />
            <rect x="8" y="52" width="88" height="17" rx="8.5" fill="#F7FBFF" />
            <path d="M12 62 Q 52 70 92 62" fill="none" stroke="#C9DCEB" strokeWidth="2" strokeLinecap="round" />
            <circle cx="72" cy="11" r="9.5" fill="#F7FBFF" />
            <circle cx="69" cy="8" r="3" fill="#FFFFFF" />
        </svg>
    );
}

/**
 * The round Watcher logo. In the Christmas theme it wears a Santa hat that jolts when the snow globe is shaken; in every
 * other theme it is the plain image.
 */
export function WatcherLogo({ size }: { size: number }) {
    const { themeName } = useThemeMode();
    const hat = !!THEMES[themeName].snow;
    return (
        <Box component="span" sx={{ position: 'relative', display: 'inline-flex', width: size, height: size, flexShrink: 0 }}>
            <img src="/static/img/round-logo-fav.png" width={size} height={size} alt="" />
            {hat && (
                <Box component="span" aria-hidden sx={{ position: 'absolute', left: `${size * -0.12}px`, top: `${size * -0.34}px`, width: size * 0.78, height: size * 0.62, pointerEvents: 'none', transform: 'rotate(-14deg)' }}>
                    <SantaHat />
                </Box>
            )}
        </Box>
    );
}