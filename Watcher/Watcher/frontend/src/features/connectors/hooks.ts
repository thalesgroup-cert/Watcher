import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { notifyError, notifySuccess } from '../../lib/notify';
import * as api from './api';
import type { Connector, FieldValues, MySubscription, NotificationChannel, NotificationType } from './types';

const CONNECTORS_KEY = ['connectors'] as const;

export function useConnectors(enabled: boolean) {
    return useQuery({
        queryKey: CONNECTORS_KEY,
        queryFn: api.fetchConnectors,
        enabled,
    });
}

function useReplaceInCache() {
    const queryClient = useQueryClient();
    return (updated: Connector) => {
        queryClient.setQueryData<Connector[]>(CONNECTORS_KEY, (current) =>
            current?.map((c) => (c.id === updated.id ? updated : c)),
        );
        if (updated.category === 'Artificial Intelligence') void queryClient.invalidateQueries({ queryKey: CONNECTORS_KEY, exact: true });
    };
}

export function useUpdateConnector() {
    const replace = useReplaceInCache();
    return useMutation({
        mutationFn: ({ id, fields }: { id: string; fields: FieldValues }) => api.updateConnector(id, fields),
        onSuccess: (connector) => {
            replace(connector);
            notifySuccess('Connector updated');
        },
        onError: notifyError,
    });
}

export function useResetConnectorField() {
    const replace = useReplaceInCache();
    return useMutation({
        mutationFn: ({ id, field }: { id: string; field: string }) => api.resetConnectorField(id, field),
        onSuccess: replace,
        onError: notifyError,
    });
}

/** What a connector did lately (superusers): it stays current while the tab is open. */
export function useDeliveries(id: string, kind: string) {
    return useQuery({ queryKey: [...CONNECTORS_KEY, 'deliveries', id, kind], queryFn: () => api.fetchDeliveries(id, kind), refetchInterval: 15_000 });
}

export function useAiUsage(id: string, days: number) {
    return useQuery({ queryKey: [...CONNECTORS_KEY, 'usage', id, days], queryFn: () => api.fetchUsage(id, days), placeholderData: keepPreviousData });
}

/** Makes an AI connector the default one (or not): the others lose the mark, so the whole list is read again. */
export function useSetDefaultLlm() {
    const queryClient = useQueryClient();
    return useMutation({
        mutationFn: ({ id, isDefault }: { id: string; isDefault: boolean }) => api.setDefaultLlm(id, isDefault),
        onSuccess: (connector) => {
            void queryClient.invalidateQueries({ queryKey: CONNECTORS_KEY });
            notifySuccess(connector.is_default_llm ? `${connector.name} is now the default AI` : `${connector.name} is no longer the default AI`);
        },
        onError: notifyError,
    });
}

export function useSetLlmFallbackOrder() {
    const queryClient = useQueryClient();
    return useMutation({
        mutationFn: (order: string[]) => api.setLlmFallbackOrder(order),
        onSuccess: (connectors) => {
            queryClient.setQueryData<Connector[]>(CONNECTORS_KEY, connectors);
            notifySuccess('AI fallback order saved');
        },
        onError: notifyError,
    });
}

export function usePauseConnector() {
    const replace = useReplaceInCache();
    return useMutation({
        mutationFn: ({ id, paused }: { id: string; paused: boolean }) => api.pauseConnector(id, paused),
        onSuccess: (connector) => {
            replace(connector);
            notifySuccess(connector.paused ? `${connector.name} is paused` : `${connector.name} is running again`);
        },
        onError: notifyError,
    });
}

/** Switches every notification of a module, on every channel (or on one). */
export function useSwitchModule() {
    const queryClient = useQueryClient();
    return useMutation({
        mutationFn: ({ module, enabled, channel }: { module: string; enabled: boolean; channel?: NotificationChannel }) => api.switchModuleNotifications(module, enabled, channel),
        onSuccess: (updated) =>
            queryClient.setQueryData<NotificationType[]>(NOTIFICATIONS_KEY, (current) =>
                current?.map((t) => updated.find((u) => u.id === t.id) ?? t),
            ),
        onError: notifyError,
    });
}

/** Switches a channel for every notification that has a message on it. */
export function useSwitchChannel() {
    const queryClient = useQueryClient();
    return useMutation({
        mutationFn: ({ channel, enabled }: { channel: NotificationChannel; enabled: boolean }) => api.switchChannelNotifications(channel, enabled),
        onSuccess: (updated) =>
            queryClient.setQueryData<NotificationType[]>(NOTIFICATIONS_KEY, (current) =>
                current?.map((t) => updated.find((u) => u.id === t.id) ?? t),
            ),
        onError: notifyError,
    });
}

const MINE_KEY = ['connectors', 'notifications', 'mine'] as const;

/** What the signed-in user receives by e-mail, per module. */
export function useMySubscriptions() {
    return useQuery({ queryKey: MINE_KEY, queryFn: api.fetchMySubscriptions });
}

export function useSaveMySubscription() {
    const queryClient = useQueryClient();
    return useMutation({
        mutationFn: api.saveMySubscription,
        onSuccess: (updated) =>
            queryClient.setQueryData<MySubscription[]>(MINE_KEY, (current) => current?.map((m) => (m.module === updated.module ? updated : m))),
        onError: notifyError,
    });
}

export function useTestConnector() {
    const replace = useReplaceInCache();
    return useMutation({
        mutationFn: (id: string) => api.testConnector(id),
        onSuccess: ({ connector }) => {
            if (connector) replace(connector);
        },
        onError: notifyError,
    });
}

// Secrets never go through the query cache: a plain mutation keeps them in the caller only.
export function useRevealConnector() {
    return useMutation({
        mutationFn: (id: string) => api.revealConnector(id),
        onError: notifyError,
    });
}

const NOTIFICATIONS_KEY = ['notifications'] as const;

export function useNotifications(enabled: boolean) {
    return useQuery({
        queryKey: NOTIFICATIONS_KEY,
        queryFn: api.fetchNotifications,
        enabled,
    });
}

export function useUpdateNotification() {
    const queryClient = useQueryClient();
    return useMutation({
        mutationFn: ({ typeId, channel, ...body }: { typeId: string; channel: NotificationChannel } & api.NotificationUpdate) =>
            api.updateNotification(typeId, channel, body),
        onSuccess: (updated) =>
            queryClient.setQueryData<NotificationType[]>(NOTIFICATIONS_KEY, (current) =>
                current?.map((t) => (t.id === updated.id ? updated : t)),
            ),
        onError: notifyError,
    });
}

/** Sends a test of a notification to its channel; the answer is said in a message, success or not. */
export function useTestNotification() {
    return useMutation({
        mutationFn: ({ typeId, channel }: { typeId: string; channel: NotificationChannel }) => api.testNotification(typeId, channel),
        onSuccess: (result) => (result.success ? notifySuccess(result.message) : notifyError(new Error(result.message))),
        onError: notifyError,
    });
}

/** Preview of one message; a key left out of `draft` shows what is saved. */
export function useNotificationPreview(typeId: string, channel: NotificationChannel, draft: api.NotificationDraft) {
    return useQuery({
        queryKey: ['notifications', 'preview', typeId, channel, draft],
        queryFn: () => api.previewNotification(typeId, channel, draft),
        placeholderData: keepPreviousData,
        staleTime: 60_000,
    });
}
