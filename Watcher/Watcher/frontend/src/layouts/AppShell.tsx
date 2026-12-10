import { useEffect, useMemo, useRef, useState, type MouseEvent, type ReactElement, type ReactNode } from 'react';
import { NavLink, useLocation, useNavigate } from 'react-router';
import {
    alpha,
    createTheme,
    ThemeProvider,
    AppBar,
    Badge,
    Box,
    ButtonBase,
    Divider,
    Drawer,
    Fab,
    IconButton,
    ListItemIcon,
    Menu,
    MenuItem,
    Stack,
    Toolbar,
    Tooltip,
    Typography,
    useMediaQuery,
    useTheme,
} from '@mui/material';
import ApiOutlined from '@mui/icons-material/ApiOutlined';
import DnsOutlined from '@mui/icons-material/DnsOutlined';
import EmailOutlined from '@mui/icons-material/EmailOutlined';
import ExploreOutlined from '@mui/icons-material/ExploreOutlined';
import HelpOutlineOutlined from '@mui/icons-material/HelpOutlineOutlined';
import HistoryOutlined from '@mui/icons-material/HistoryOutlined';
import InfoOutlined from '@mui/icons-material/InfoOutlined';
import KeyboardArrowUp from '@mui/icons-material/KeyboardArrowUp';
import LockOutlined from '@mui/icons-material/LockOutlined';
import LoginOutlined from '@mui/icons-material/LoginOutlined';
import LogoutOutlined from '@mui/icons-material/LogoutOutlined';
import MenuRounded from '@mui/icons-material/MenuRounded';
import MonitorHeartOutlined from '@mui/icons-material/MonitorHeartOutlined';
import NotesOutlined from '@mui/icons-material/NotesOutlined';
import NotificationsNoneOutlined from '@mui/icons-material/NotificationsNoneOutlined';
import NotificationsOutlined from '@mui/icons-material/NotificationsOutlined';
import PowerOutlined from '@mui/icons-material/PowerOutlined';
import PushPinOutlined from '@mui/icons-material/PushPinOutlined';
import SearchRounded from '@mui/icons-material/SearchRounded';
import SecurityOutlined from '@mui/icons-material/SecurityOutlined';
import SpaceDashboardOutlined from '@mui/icons-material/SpaceDashboardOutlined';
import TravelExploreOutlined from '@mui/icons-material/TravelExploreOutlined';
import VerifiedUserOutlined from '@mui/icons-material/VerifiedUserOutlined';
import WhatshotOutlined from '@mui/icons-material/WhatshotOutlined';
import UserAvatar, { displayName } from '../components/common/UserAvatar';
import { useLogout, useProfile } from '../features/auth/hooks';
import { LOCKED_MODULES } from '../features/visitor/lockedModules';
import { useInstanceConfig } from '../features/config/useInstanceConfig';
import { HELP_PAGES, supportMailto } from '../features/help/pages';
import { useTourStarter } from '../features/onboarding/TourButton';
import { selectIsAuthenticated, selectUser, useAuthStore } from '../features/auth/store';
import { PendingActionsDialog } from '../features/pendingActions/PendingActionsDialog';
import { usePendingCount } from '../features/pendingActions/hooks';
import { SearchDialog } from '../features/search/SearchDialog';
import { THEMES } from '../styles/themes';
import { useThemeMode } from '../styles/ThemeModeProvider';
import { WatcherLogo } from '../styles/WatcherLogo';
import { ExternalLinkDialog } from '../ui/ExternalLink';
import { INSPECTOR_GAP, useInspectorWidth } from '../ui/SideDrawer';

const SHORT = '@media (max-height: 800px)';
export const RAIL_WIDTH = 72;
export const SIDEBAR_WIDTH = 248;
const PIN_KEY = 'watcher.sidebar.pinned';
/** Narrowest list worth keeping beside a docked inspector; below, the inspector floats over the list instead. */
const MIN_LIST_WIDTH = 960;

function useWindowWidth() {
    const [width, setWidth] = useState(() => window.innerWidth);
    useEffect(() => {
        const onResize = () => setWidth(window.innerWidth);
        window.addEventListener('resize', onResize);
        return () => window.removeEventListener('resize', onResize);
    }, []);
    return width;
}

interface NavEntry {
    to: string;
    label: string;
    icon: ReactElement;
    /** Shown to visitors who are not signed in (the other pages ask to sign in). */
    public?: boolean;
    superuser?: boolean;
    /** Only for the people who are not administrators: the same page, with what they may do there. */
    plain?: boolean;
}

const SECTIONS: { label: string; items: NavEntry[] }[] = [
    {
        label: 'Monitor',
        items: [
            { to: '/', label: 'Overview', icon: <SpaceDashboardOutlined />, public: true },
            { to: '/threats_watcher', label: 'Threats Watcher', icon: <WhatshotOutlined />, public: true },
            { to: '/cyber_watch', label: 'Cyber Watch', icon: <SecurityOutlined /> },
            { to: '/data_leak', label: 'Data Leak', icon: <TravelExploreOutlined /> },
            { to: '/dns_finder', label: 'DNS Threats', icon: <DnsOutlined /> },
            { to: '/website_monitoring', label: 'Website Monitoring', icon: <MonitorHeartOutlined /> },
        ],
    },
    { label: 'Assets', items: [{ to: '/legitimate_domains', label: 'Legitimate Domains', icon: <VerifiedUserOutlined />, public: true }] },
    {
        label: 'Workspace',
        items: [
            { to: '/activity', label: 'Activity', icon: <HistoryOutlined /> },
            { to: '/connectors', label: 'Connectors', icon: <PowerOutlined />, superuser: true },
            { to: '/connectors', label: 'Notifications', icon: <NotificationsOutlined />, plain: true },
        ],
    },
];

const PAGE_TITLES: Record<string, string> = {
    '/': 'Overview',
    '/threats_watcher': 'Threats Watcher',
    '/legitimate_domains': 'Legitimate Domains',
    '/cyber_watch': 'Cyber Watch',
    '/data_leak': 'Data Leak',
    '/website_monitoring': 'Website Monitoring',
    '/dns_finder': 'DNS Threats',
    '/connectors': 'Connectors',
    '/login': 'Sign in',
    '/profile': 'My profile',
    '/activity': 'Activity',
};

const REPO_URL = 'https://github.com/thalesgroup-cert/Watcher';

/**
 * A theme with its own navigation colour (Darkly: Bootstrap's navbar-dark on bg-primary) gives the sidebar white text on
 * that colour, white links at 60% and a white active link, like the navbar of the former interface.
 */
function NavbarTheme({ children }: { children: ReactNode }) {
    const outer = useTheme();
    const { themeName } = useThemeMode();
    const navbar = THEMES[themeName].navbar;
    const inner = useMemo(
        () =>
            navbar
                ? createTheme(outer, {
                      palette: {
                          mode: 'dark',
                          primary: { main: '#FFFFFF' },
                          text: { primary: '#FFFFFF', secondary: 'rgba(255, 255, 255, 0.6)' },
                          divider: 'rgba(255, 255, 255, 0.15)',
                          action: { hover: 'rgba(255, 255, 255, 0.08)' },
                      },
                  })
                : outer,
        [outer, navbar],
    );
    return navbar ? <ThemeProvider theme={inner}>{children}</ThemeProvider> : <>{children}</>;
}

function readPinned() {
    try {
        return localStorage.getItem(PIN_KEY) === '1';
    } catch {
        return false;
    }
}

/** One line of the sidebar: an icon, and its label when the sidebar is open. */
function RailButton({ label, icon, slim, badge, active, locked, ...rest }: { label: string; icon: ReactElement; slim: boolean; badge?: number; active?: boolean; locked?: boolean } & Record<string, unknown>) {
    const theme = useTheme();
    const primary = theme.palette.primary.main;
    const dark = theme.palette.mode === 'dark';
    return (
        <Tooltip title={slim ? label : ''} placement="right">
            <ButtonBase
                aria-label={label}
                {...rest}
                className={active ? 'active' : undefined}
                sx={{
                    position: 'relative',
                    width: '100%',
                    height: 42,
                    [SHORT]: { height: 36 },
                    borderRadius: 2,
                    px: 1.5,
                    gap: 1.5,
                    justifyContent: 'flex-start',
                    color: 'text.secondary',
                    opacity: locked && !active ? 0.8 : 1,
                    transition: theme.transitions.create(['background-color', 'color'], { duration: 120 }),
                    '& .rail-icon': { display: 'grid', placeItems: 'center', width: 24, flexShrink: 0, '& svg': { fontSize: 21 } },
                    '& .rail-label': { fontSize: 13.5, fontWeight: 600, whiteSpace: 'nowrap', overflow: 'hidden', opacity: slim ? 0 : 1, transition: 'opacity 150ms' },
                    '&:hover': { bgcolor: alpha(theme.palette.text.primary, dark ? 0.06 : 0.04), color: 'text.primary' },
                    '&.active': {
                        color: primary,
                        bgcolor: alpha(primary, dark ? 0.16 : 0.1),
                        '& .rail-label': { fontWeight: 700 },
                        // The bar on the outer edge marks the page you are on, open or folded.
                        '&::before': { content: '""', position: 'absolute', left: -10, top: 9, bottom: 9, width: 3, borderRadius: '0 3px 3px 0', bgcolor: primary },
                    },
                    '&.Mui-focusVisible': { outline: `2px solid ${alpha(primary, 0.7)}`, outlineOffset: 1 },
                }}
            >
                <Box className="rail-icon">
                    {badge ? (
                        <Badge color="error" badgeContent={badge} max={99} overlap="circular">
                            {icon}
                        </Badge>
                    ) : (
                        icon
                    )}
                </Box>
                <Box component="span" className="rail-label">
                    {label}
                </Box>
                {locked && <LockOutlined className="rail-lock" sx={{ fontSize: 15, ml: 'auto', opacity: slim ? 0 : 0.7, transition: 'opacity 150ms' }} />}
            </ButtonBase>
        </Tooltip>
    );
}

function HelpMenu({ slim, onSearch }: { slim: boolean; onSearch: () => void }) {
    const { helpButtonUrl, helpButtonLabel, docsUrl, supportEmail } = useInstanceConfig();
    const { pathname } = useLocation();
    const page = HELP_PAGES[pathname];
    const { start } = useTourStarter(page?.tour ?? 'overview');
    const [anchor, setAnchor] = useState<HTMLElement | null>(null);
    const close = () => setAnchor(null);
    const link = { component: 'a', target: '_blank', rel: 'noopener noreferrer', onClick: close } as const;
    const icon = (node: ReactNode) => <ListItemIcon>{node}</ListItemIcon>;

    const items: ReactElement[] = [];
    if (page?.tour) {
        items.push(
            <MenuItem
                key="tour"
                onClick={() => {
                    close();
                    void start();
                }}
            >
                {icon(<ExploreOutlined fontSize="small" />)}
                Take the tour of this page
            </MenuItem>,
        );
    }
    if (items.length) items.push(<Divider key="d1" />);
    items.push(
        <MenuItem key="docs" {...link} href={docsUrl}>
            {icon(<NotesOutlined fontSize="small" />)}
            Documentation
        </MenuItem>,
    );
    if (helpButtonUrl) {
        items.push(
            <MenuItem key="api" {...link} href={helpButtonUrl}>
                {icon(<ApiOutlined fontSize="small" />)}
                {helpButtonLabel || 'API'}
            </MenuItem>,
        );
    }
    if (supportEmail) {
        items.push(<Divider key="d2" />);
        items.push(
            <MenuItem key="support" component="a" href={supportMailto(supportEmail, page?.title ?? 'Watcher')} onClick={close}>
                {icon(<EmailOutlined fontSize="small" />)}
                Contact support
            </MenuItem>,
        );
    }
    items.push(<Divider key="d3" />);
    items.push(
        <MenuItem key="about" {...link} href={REPO_URL}>
            {icon(<InfoOutlined fontSize="small" />)}
            About Watcher
        </MenuItem>,
        <MenuItem
            key="search"
            onClick={() => {
                close();
                onSearch();
            }}
        >
            {icon(<SearchRounded fontSize="small" />)}
            Search and commands
            <Typography variant="caption" color="text.secondary" sx={{ ml: 'auto', pl: 3 }}>
                Ctrl+K
            </Typography>
        </MenuItem>,
    );

    return (
        <>
            <RailButton label="Help" icon={<HelpOutlineOutlined />} slim={slim} onClick={(e: MouseEvent<HTMLElement>) => setAnchor(e.currentTarget)} aria-haspopup="menu" />
            <Menu anchorEl={anchor} open={!!anchor} onClose={close} anchorOrigin={{ vertical: 'bottom', horizontal: 'right' }} transformOrigin={{ vertical: 'bottom', horizontal: 'left' }}>
                {items}
            </Menu>
        </>
    );
}

const IS_MAC = typeof navigator !== 'undefined' && /mac/i.test(navigator.platform);

/** The way into the search: one button whose look changes with the sidebar (never two swapped elements: a click must not hit a replaced one). */
function SearchEntry({ slim, onSearch }: { slim: boolean; onSearch: () => void }) {
    const theme = useTheme();
    return (
        <Tooltip title={slim ? 'Search' : ''} placement="right">
            <ButtonBase
                aria-label="Search"
                onClick={onSearch}
                sx={{
                    width: '100%',
                    height: 42,
                    [SHORT]: { height: 36 },
                    // The border takes 1 px: the icon stays on the same column as the icons of the menu.
                    px: '11px',
                    gap: 1.5,
                    justifyContent: 'flex-start',
                    borderRadius: 2,
                    border: 1,
                    borderColor: slim ? 'transparent' : 'divider',
                    color: 'text.secondary',
                    transition: theme.transitions.create(['background-color', 'color', 'border-color'], { duration: 120 }),
                    '& .search-icon': { display: 'grid', placeItems: 'center', width: 24, flexShrink: 0, '& svg': { fontSize: 21 } },
                    '&:hover': { bgcolor: 'action.hover', color: 'text.primary' },
                    '&.Mui-focusVisible': { outline: '2px solid', outlineColor: 'primary.main', outlineOffset: 1 },
                }}
            >
                <Box className="search-icon">
                    <SearchRounded />
                </Box>
                <Box component="span" sx={{ flexGrow: 1, textAlign: 'left', fontSize: 13.5, fontWeight: 600, whiteSpace: 'nowrap', opacity: slim ? 0 : 1, transition: 'opacity 150ms' }}>
                    Search…
                </Box>
                <Box
                    component="kbd"
                    sx={{ px: 0.75, py: 0.125, borderRadius: 1, border: 1, borderColor: 'divider', fontFamily: 'inherit', fontSize: 11, fontWeight: 700, whiteSpace: 'nowrap', opacity: slim ? 0 : 1, transition: 'opacity 150ms' }}
                >
                    {IS_MAC ? '⌘K' : 'Ctrl K'}
                </Box>
            </ButtonBase>
        </Tooltip>
    );
}

function SidebarContent({ slim, pinned, onPin, onNavigate, onSearch }: { slim: boolean; pinned: boolean; onPin?: () => void; onNavigate?: () => void; onSearch: () => void }) {
    const theme = useTheme();
    const location = useLocation();
    const navigate = useNavigate();
    const signedIn = useAuthStore(selectIsAuthenticated);
    const user = useAuthStore(selectUser);
    const { data: profile } = useProfile();
    const { data: pending = 0 } = usePendingCount(signedIn);
    const logout = useLogout();
    const [pendingOpen, setPendingOpen] = useState(false);
    const name = user ? displayName(user.first_name, user.last_name, user.username) : '';
    const isActive = (to: string) => (to === '/' ? location.pathname === '/' : location.pathname.startsWith(to));

    return (
        <Box sx={{ height: '100%', display: 'flex', flexDirection: 'column', overflowX: 'hidden' }}>
            <Stack direction="row" sx={{ alignItems: 'center', gap: 1.25, px: 2, height: 64, flexShrink: 0 }}>
                <ButtonBase component={NavLink} to="/" onClick={onNavigate} aria-label="Watcher home" sx={{ borderRadius: '50%', flexShrink: 0 }}>
                    <WatcherLogo size={36} />
                </ButtonBase>
                <Box sx={{ minWidth: 0, flexGrow: 1, opacity: slim ? 0 : 1, transition: 'opacity 150ms' }}>
                    <Typography sx={{ fontWeight: 800, fontSize: 16, letterSpacing: '-0.02em', lineHeight: 1.1 }} noWrap>
                        Watcher
                    </Typography>
                    <Typography variant="caption" color="text.secondary" component="div" sx={{ lineHeight: 1.2, fontSize: 11 }}>
                        Cyber Threat Intelligence & Hunting Platform
                    </Typography>
                </Box>
                {onPin && !slim && (
                    <Tooltip title={pinned ? 'Fold the menu' : 'Keep the menu open'} placement="right">
                        <IconButton size="small" onClick={onPin} aria-label={pinned ? 'Fold the menu' : 'Keep the menu open'} aria-pressed={pinned} sx={{ color: pinned ? 'primary.main' : 'text.secondary' }}>
                            <PushPinOutlined sx={{ fontSize: 17, transform: pinned ? 'none' : 'rotate(45deg)', transition: 'transform 200ms' }} />
                        </IconButton>
                    </Tooltip>
                )}
            </Stack>
            <Divider />
            <Box sx={{ px: 1.25, pt: 1.25 }}>
                <SearchEntry slim={slim} onSearch={onSearch} />
            </Box>

            <Box component="nav" aria-label="Main navigation" sx={{ flexGrow: 1, overflowY: 'auto', overflowX: 'hidden', px: 1.25, py: 1.5, [SHORT]: { py: 0.75 }, scrollbarWidth: 'none', '&::-webkit-scrollbar': { display: 'none' } }}>
                {SECTIONS.map((section, i) => {
                    const items = section.items.filter((item) => (signedIn || item.public) && (!item.superuser || user?.is_superuser) && (!item.plain || !user?.is_superuser));
                    if (!items.length) return null;
                    return (
                        <Box key={section.label} sx={{ mt: i ? 1.5 : 0, [SHORT]: { mt: i ? 0.75 : 0 } }}>
                            <Typography
                                variant="overline"
                                color="text.secondary"
                                component="div"
                                sx={{ px: 1.5, height: 24, lineHeight: '24px', fontSize: 10.5, letterSpacing: '0.08em', opacity: slim ? 0 : 0.8, transition: 'opacity 150ms', [SHORT]: { height: 20, lineHeight: '20px' } }}
                            >
                                {section.label}
                            </Typography>
                            <Stack spacing={0.25}>
                                {items.map((item) => (
                                    <RailButton
                                        key={item.to}
                                        label={item.label}
                                        icon={item.icon}
                                        slim={slim}
                                        active={isActive(item.to)}
                                        component={NavLink}
                                        to={item.to}
                                        end={item.to === '/'}
                                        onClick={onNavigate}
                                        aria-current={isActive(item.to) ? 'page' : undefined}
                                    />
                                ))}
                            </Stack>
                        </Box>
                    );
                })}
                {/* A visitor sees the other modules too, locked: each one opens a page that says what it does */}
                {!signedIn && (
                    <Box data-testid="locked-nav" sx={{ mt: 1.5, [SHORT]: { mt: 0.75 } }}>
                        <Typography
                            variant="overline"
                            color="text.secondary"
                            component="div"
                            sx={{ px: 1.5, height: 24, lineHeight: '24px', fontSize: 10.5, letterSpacing: '0.08em', opacity: slim ? 0 : 0.8, transition: 'opacity 150ms', [SHORT]: { height: 20, lineHeight: '20px' } }}
                        >
                            With an account
                        </Typography>
                        <Stack spacing={0.25}>
                            {LOCKED_MODULES.map((item) => (
                                <RailButton
                                    key={item.to}
                                    label={item.label}
                                    icon={item.icon}
                                    slim={slim}
                                    locked
                                    active={isActive(item.to)}
                                    component={NavLink}
                                    to={item.to}
                                    onClick={onNavigate}
                                    aria-current={isActive(item.to) ? 'page' : undefined}
                                />
                            ))}
                        </Stack>
                    </Box>
                )}
            </Box>

            <Divider />
            <Stack spacing={0.25} sx={{ px: 1.25, py: 1.25, [SHORT]: { py: 0.5 } }}>
                {signedIn && <RailButton label="Pending actions" icon={<NotificationsNoneOutlined />} slim={slim} badge={pending} onClick={() => setPendingOpen(true)} />}
                <HelpMenu slim={slim} onSearch={onSearch} />
            </Stack>
            <Divider />
            <Box sx={{ px: 1.25, py: 1.25, [SHORT]: { py: 0.75 } }}>
                {signedIn && user ? (
                    <Stack direction="row" sx={{ alignItems: 'center', gap: 0.5 }}>
                        <Tooltip title={slim ? `${name} - my profile` : ''} placement="right">
                            <ButtonBase
                                component={NavLink}
                                to="/profile"
                                onClick={onNavigate}
                                aria-label="My profile"
                                sx={{ flexGrow: 1, minWidth: 0, justifyContent: 'flex-start', gap: 1.25, borderRadius: 2, p: 0.75, '&:hover': { bgcolor: 'action.hover' }, '&.active': { bgcolor: alpha(theme.palette.primary.main, 0.1) } }}
                            >
                                <UserAvatar username={user.username} firstName={user.first_name} lastName={user.last_name} avatarColor={profile?.avatar_color ?? null} avatar={profile?.avatar} size={32} tooltip={false} />
                                <Box sx={{ minWidth: 0, textAlign: 'left', opacity: slim ? 0 : 1, transition: 'opacity 150ms' }}>
                                    <Typography variant="body2" sx={{ fontWeight: 700 }} noWrap>
                                        {name}
                                    </Typography>
                                    <Typography variant="caption" color="text.secondary" noWrap component="div">
                                        @{user.username}
                                    </Typography>
                                </Box>
                            </ButtonBase>
                        </Tooltip>
                        {!slim && (
                            <Tooltip title="Sign out">
                                <IconButton aria-label="Sign out" onClick={() => logout.mutate()} size="small">
                                    <LogoutOutlined fontSize="small" />
                                </IconButton>
                            </Tooltip>
                        )}
                    </Stack>
                ) : (
                    <RailButton
                        label="Sign in"
                        icon={<LoginOutlined />}
                        slim={slim}
                        onClick={() => {
                            onNavigate?.();
                            void navigate('/login', { state: { from: location.pathname + location.search } });
                        }}
                    />
                )}
            </Box>
            <PendingActionsDialog open={pendingOpen} onClose={() => setPendingOpen(false)} />
        </Box>
    );
}

function ScrollToTop({ right }: { right: number }) {
    const [visible, setVisible] = useState(false);
    // At the end of the page the pagination of a table is there, bottom right: the button goes above it
    const [atEnd, setAtEnd] = useState(false);
    useEffect(() => {
        const onScroll = () => {
            setVisible(window.scrollY > 300);
            setAtEnd(window.innerHeight + window.scrollY > document.documentElement.scrollHeight - 120);
        };
        window.addEventListener('scroll', onScroll);
        return () => window.removeEventListener('scroll', onScroll);
    }, []);
    if (!visible) return null;
    return (
        <Fab color="primary" size="small" aria-label="Scroll to top" onClick={() => window.scrollTo({ top: 0, behavior: 'smooth' })} sx={{ position: 'fixed', bottom: atEnd ? 88 : 24, right: right + 24, zIndex: 1100, transition: 'bottom 160ms ease' }}>
            <KeyboardArrowUp />
        </Fab>
    );
}

/** Milliseconds the pointer stays on the rail before it opens. */
const RAIL_OPEN_DELAY = 250;

/**
 * Application frame: the sidebar (a rail of icons that opens on hover, or stays open when pinned; a drawer on small
 * screens) and the page, which makes room for a docked inspector.
 */
export default function AppShell({ children }: { children: ReactNode }) {
    const theme = useTheme();
    const desktop = useMediaQuery(theme.breakpoints.up('md'));
    const location = useLocation();
    const inspector = useInspectorWidth();
    const [pinned, setPinned] = useState(readPinned);
    const [hovered, setHovered] = useState(false);
    // The rail opens after a short delay: a pointer passing by to reach a button near the edge must not open it over the button.
    const openTimer = useRef<number | undefined>(undefined);
    const openRail = () => {
        window.clearTimeout(openTimer.current);
        openTimer.current = window.setTimeout(() => setHovered(true), RAIL_OPEN_DELAY);
    };
    const closeRail = () => {
        window.clearTimeout(openTimer.current);
        setHovered(false);
    };
    useEffect(() => () => window.clearTimeout(openTimer.current), []);
    const [mobileOpen, setMobileOpen] = useState(false);
    const [searchOpen, setSearchOpen] = useState(false);
    const dark = theme.palette.mode === 'dark';

    // Ctrl+K (⌘K on a Mac) opens the global search from any page.
    useEffect(() => {
        const onKey = (e: KeyboardEvent) => {
            if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
                e.preventDefault();
                setSearchOpen(true);
            }
        };
        window.addEventListener('keydown', onKey);
        return () => window.removeEventListener('keydown', onKey);
    }, []);

    useEffect(() => {
        document.title = PAGE_TITLES[location.pathname] ? `${PAGE_TITLES[location.pathname]} - Watcher` : 'Watcher';
    }, [location.pathname]);

    const togglePin = () =>
        setPinned((p) => {
            try {
                localStorage.setItem(PIN_KEY, p ? '0' : '1');
            } catch {
                // Storage blocked: the choice lasts for this visit.
            }
            if (p) setHovered(false);
            return !p;
        });

    const reserved = pinned ? SIDEBAR_WIDTH : RAIL_WIDTH;
    const slim = !pinned && !hovered;
    const paperWidth = slim ? RAIL_WIDTH : SIDEBAR_WIDTH;
    const windowWidth = useWindowWidth();
    const room = inspector + INSPECTOR_GAP * 2;
    // The list makes room for the inspector when it stays wide enough; otherwise the inspector floats over it.
    const pageRight = desktop && inspector && windowWidth - reserved - room >= MIN_LIST_WIDTH ? room : 0;
    const { themeName } = useThemeMode();
    const sidebarBg = THEMES[themeName].navbar ?? (dark ? '#0f1726' : theme.palette.background.paper);

    return (
        <Box sx={{ display: 'flex', minHeight: '100vh' }}>
            <ExternalLinkDialog />
            {desktop ? (
                <Box component="aside" aria-label="Sidebar" sx={{ width: reserved, flexShrink: 0, transition: theme.transitions.create('width') }}>
                    <Box
                        onMouseEnter={pinned ? undefined : openRail}
                        onMouseLeave={pinned ? undefined : closeRail}
                        sx={{
                            position: 'fixed',
                            top: 0,
                            left: 0,
                            height: '100vh',
                            width: paperWidth,
                            overflowX: 'hidden',
                            bgcolor: sidebarBg,
                            borderRight: 1,
                            borderColor: 'divider',
                            // Opened by the mouse, it floats over the page instead of pushing it.
                            boxShadow: !pinned && hovered ? `8px 0 32px ${alpha('#000', dark ? 0.45 : 0.12)}` : 'none',
                            transition: theme.transitions.create(['width', 'box-shadow'], { duration: 180 }),
                            zIndex: theme.zIndex.drawer + 2,
                        }}
                    >
                        <NavbarTheme>
                            <SidebarContent slim={slim} pinned={pinned} onPin={togglePin} onSearch={() => setSearchOpen(true)} />
                        </NavbarTheme>
                    </Box>
                </Box>
            ) : (
                <>
                    <NavbarTheme>
                <AppBar position="fixed" color="inherit" elevation={0} sx={{ borderBottom: 1, borderColor: 'divider', bgcolor: sidebarBg }}>
                            <Toolbar sx={{ minHeight: 56, gap: 1 }}>
                                <IconButton edge="start" aria-label="Open the menu" onClick={() => setMobileOpen(true)}>
                                    <MenuRounded />
                                </IconButton>
                                <WatcherLogo size={28} />
                                <Typography sx={{ fontWeight: 800, fontSize: 15 }} noWrap>
                                    {PAGE_TITLES[location.pathname] ?? 'Watcher'}
                                </Typography>
                                <Box sx={{ flexGrow: 1 }} />
                                <IconButton aria-label="Search" onClick={() => setSearchOpen(true)}>
                                    <SearchRounded />
                                </IconButton>
                            </Toolbar>
                        </AppBar>
                    </NavbarTheme>
                    <Drawer open={mobileOpen} onClose={() => setMobileOpen(false)} slotProps={{ paper: { sx: { width: SIDEBAR_WIDTH, bgcolor: sidebarBg } } }}>
                        <NavbarTheme>
                            <SidebarContent
                                slim={false}
                                pinned
                                onNavigate={() => setMobileOpen(false)}
                                onSearch={() => {
                                    setMobileOpen(false);
                                    setSearchOpen(true);
                                }}
                            />
                        </NavbarTheme>
                    </Drawer>
                </>
            )}
            <Box component="main" sx={{ flexGrow: 1, minWidth: 0, pt: { xs: 7, md: 0 }, pr: `${pageRight}px`, transition: theme.transitions.create('padding-right', { duration: 220 }) }}>
                {children}
            </Box>
            <ScrollToTop right={pageRight} />
            <SearchDialog open={searchOpen} onClose={() => setSearchOpen(false)} />
        </Box>
    );
}

