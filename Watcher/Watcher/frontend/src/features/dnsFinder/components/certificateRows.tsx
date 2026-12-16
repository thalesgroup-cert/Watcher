import type { ReactNode } from 'react';
import { Box } from '@mui/material';
import { fonts } from '../../../styles/theme';
import { CopyValue } from '../../../ui/CopyValue';
import { dayAgo } from '../../../lib/dates';
import type { CertificateDetails, Threat } from '../types';

const SHOWN_NAMES = 3;

/**
 * The certificate that revealed a domain, as rows of the Detection details: only what helps to judge the alert. The
 * serial, the fingerprint and the log are kept in the alert but not shown. Empty rows are hidden.
 * A row detected before the certificate was kept has only the issuer and the names.
 *
 * @param threat The alert.
 * @return A heading and its rows, or nothing when no certificate is known.
 */
export function certificateRows(threat: Threat): ([string, ReactNode] | string)[] {
    const d = threat.technical_details;
    const info = d.cert_info;
    const current: CertificateDetails | null = info?.current ?? (d.issuer || d.san_list ? { issuer: d.issuer, san_list: d.san_list, san_count: d.san_list?.length } : null);
    if (!current) return [];
    const previous = info?.previous;
    const issuerChanged = !!previous?.issuer && previous.issuer !== current.issuer;
    const others = (current.san_list ?? []).filter((name) => name !== threat.domain_name);
    const hidden = Math.max((current.san_count ?? 0) - (current.san_list?.length ?? 0), 0) + Math.max(others.length - SHOWN_NAMES, 0);
    return [
        'Certificate',
        ['Issuer', current.issuer && `${current.issuer}${current.wildcard ? ' · wildcard' : ''}`],
        ['Issued', current.not_before && `${dayAgo(current.not_before)}${current.validity_days ? `, valid ${current.validity_days} days` : ''}`],
        [
            'Previous issuer',
            issuerChanged && (
                <Box component="span" data-testid="cert-issuer-change" sx={{ color: 'warning.main', fontWeight: 500 }}>
                    {previous?.issuer}
                    {previous?.not_before && current.not_before ? `, until ${dayAgo(current.not_before).replace(/ \(.*\)$/, '')}` : ''}
                </Box>
            ),
        ],
        [
            'Also on it',
            others.length > 0 && (
                <CopyValue value={others.join('\n')} label="Certificate names">
                    <Box component="span" sx={{ fontFamily: fonts.mono, fontSize: 12, whiteSpace: 'pre-line' }}>
                        {others.slice(0, SHOWN_NAMES).join('\n')}
                        {hidden > 0 ? `\n+${hidden} more` : ''}
                    </Box>
                </CopyValue>
            ),
        ],
    ];
}
