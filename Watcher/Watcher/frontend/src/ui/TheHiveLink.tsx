import { Chip } from '@mui/material';
import OpenInNewOutlined from '@mui/icons-material/OpenInNewOutlined';
import { ConnectorLogo } from '../features/connectors/components/ConnectorLogo';

const HIVE = { id: 'thehive', name: 'TheHive' };

/** "Alert #4096" or "Case #12" from an address of TheHive ("/alerts/~4096/details"), or null when it does not tell. */
export function theHiveLabel(url: string): string | null {
    const found = /\/(alerts|cases)\/~?(\d+)/.exec(url);
    if (!found) return null;
    return `${found[1] === 'cases' ? 'Case' : 'Alert'} #${found[2]}`;
}

interface TheHiveLinkProps {
    /** The page of the ticket in TheHive. */
    url: string;
    /** Said when the address does not tell the ticket (default "Open in TheHive"). */
    label?: string;
}

/** The ticket of TheHive as a chip like the other values of a sheet: the logo, "Alert #42", an arrow; it opens in a new tab. */
export function TheHiveLink({ url, label }: TheHiveLinkProps) {
    const open = /^https?:\/\//.test(url);
    const text = label ?? (open ? theHiveLabel(url) : null) ?? 'Open in TheHive';
    return (
        <Chip
            size="small"
            variant="outlined"
            clickable={open}
            component={open ? 'a' : 'span'}
            {...(open ? { href: url, target: '_blank', rel: 'noopener noreferrer' } : {})}
            icon={<ConnectorLogo connector={HIVE} size={14} />}
            label={text}
            deleteIcon={<OpenInNewOutlined />}
            onDelete={open ? () => window.open(url, '_blank', 'noopener,noreferrer') : undefined}
            sx={{ '& .MuiChip-icon': { display: 'inline-flex', alignItems: 'center', ml: 0.75, mr: -0.25 }, '& .MuiChip-deleteIcon': { fontSize: 14 } }}
        />
    );
}
