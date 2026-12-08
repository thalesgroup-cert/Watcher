import { api } from '../../api/client';
import { windowParams } from '../../lib/insightsWindow';
import type { AiUsage, Connector, Delivery, MySubscription, FieldValues, NotificationChannel, NotificationPreview, NotificationType, TestResult } from './types';

/** What can be sent for a message: a left-out key stays as it is, null goes back to the catalogue. */
export interface NotificationDraft {
    fields?: string[];
    template?: string | null;
    title?: string | null;
}

export interface NotificationUpdate extends NotificationDraft {
    enabled?: boolean;
    /** Slack/Citadel of a ticket-aware notification: false keeps it out of the room when a TheHive case exists. */
    notify_if_ticket?: boolean;
}

export const fetchConnectors = () =>
    api.get<Connector[]>('/api/connectors/').then((res) => res.data);

// Returns decrypted secrets: callers must keep the result out of any shared cache.
export const revealConnector = (id: string) =>
    api.get<Connector>(`/api/connectors/${id}/`, { params: { reveal: true } }).then((res) => res.data);

export const updateConnector = (id: string, fields: FieldValues) =>
    api.patch<Connector>(`/api/connectors/${id}/`, { fields }).then((res) => res.data);

export const resetConnectorField = (id: string, field: string) =>
    api.post<Connector>(`/api/connectors/${id}/reset-field/`, { field }).then((res) => res.data);

export const testConnector = (id: string) =>
    api
        .post<TestResult & { connector?: Connector }>(`/api/connectors/${id}/test/`, {})
        .then((res) => res.data);

export const fetchDeliveries = (id: string, kind: string) =>
    api.get<Delivery[]>(`/api/connectors/${id}/deliveries/`, { params: kind ? { kind } : {} }).then((res) => res.data);

export const fetchUsage = (id: string, days: number) =>
    api.get<AiUsage>(`/api/connectors/${id}/usage/`, { params: windowParams(days) }).then((res) => res.data);

export const pauseConnector = (id: string, paused: boolean) =>
    api.post<Connector>(`/api/connectors/${id}/pause/`, { paused }).then((res) => res.data);

export const switchModuleNotifications = (module: string, enabled: boolean, channel?: NotificationChannel) =>
    api.post<NotificationType[]>(`/api/connectors/notifications/module/${module}/`, { enabled, channel }).then((res) => res.data);

export const switchChannelNotifications = (channel: NotificationChannel, enabled: boolean) =>
    api.post<NotificationType[]>(`/api/connectors/notifications/channel/${channel}/`, { enabled }).then((res) => res.data);

export const fetchMySubscriptions = () => api.get<MySubscription[]>('/api/connectors/notifications/mine/').then((res) => res.data);

export const saveMySubscription = (change: { module: string; email?: boolean; flags?: Record<string, boolean> }) =>
    api.patch<MySubscription>('/api/connectors/notifications/mine/', change).then((res) => res.data);

export const setDefaultLlm = (id: string, isDefault: boolean) =>
    api.post<Connector>(`/api/connectors/${id}/set-default-llm/`, { is_default_llm: isDefault }).then((res) => res.data);

export const setLlmFallbackOrder = (order: string[]) =>
    api.post<Connector[]>('/api/connectors/llm-fallback-order/', { order }).then((res) => res.data);

export const fetchNotifications = () =>
    api.get<NotificationType[]>('/api/connectors/notifications/').then((res) => res.data);

export const updateNotification = (typeId: string, channel: NotificationChannel, body: NotificationUpdate) =>
    api.patch<NotificationType>(`/api/connectors/notifications/${typeId}/${channel}/`, body).then((res) => res.data);

export const previewNotification = (typeId: string, channel: NotificationChannel, body: NotificationDraft) =>
    api
        .post<NotificationPreview>(`/api/connectors/notifications/${typeId}/${channel}/preview/`, body)
        .then((res) => res.data);

/** Sends the saved message of a notification, built from the fictional sample and marked [TEST], to Slack or Citadel. */
export const testNotification = (typeId: string, channel: NotificationChannel) =>
    api.post<TestResult>(`/api/connectors/notifications/${typeId}/${channel}/test/`).then((res) => res.data);
