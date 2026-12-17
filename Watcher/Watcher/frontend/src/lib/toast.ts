import { createElement, Fragment } from 'react';
import { enqueueSnackbar } from 'notistack';

/** Thin wrapper over notistack's imperative API (a `SnackbarProvider` is mounted in `App`). */
export const toast = {
    success: (message: string) => enqueueSnackbar(message, { variant: 'success' }),
    error: (message: string) => enqueueSnackbar(message, { variant: 'error' }),
    info: (message: string) => enqueueSnackbar(message, { variant: 'info' }),
    warning: (message: string) => enqueueSnackbar(message, { variant: 'warning' }),
    /** A success with a link in it, opened in another tab. */
    successLink: (message: string, label: string, href: string) =>
        enqueueSnackbar(
            createElement(Fragment, null, message, ' ', createElement('a', { href, target: '_blank', rel: 'noopener noreferrer', style: { color: 'inherit', fontWeight: 600 } }, label)),
            { variant: 'success' },
        ),
};
