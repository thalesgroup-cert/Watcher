import logging

from rest_framework import viewsets, permissions, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from .core import (
    get_all_connectors,
    get_connector_by_id,
    save_connector_overrides,
    reset_connector_field,
    set_paused,
    reorder_llm_fallback,
    set_default_llm as apply_default_llm,
    test_connector,
)
from .notifications import UNSET, describe, describe_all, get_type, preview, save_setting

logger = logging.getLogger('watcher.connectors')


class IsSuperUser(permissions.BasePermission):
    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated and request.user.is_superuser)


class ConnectorViewSet(viewsets.ViewSet):
    """
    ViewSet for managing connector configurations.
    All endpoints require superuser authentication.
    """
    permission_classes = [IsSuperUser]

    def list(self, request):
        """GET /api/connectors/ - list all connectors with masked sensitive values."""
        try:
            data = get_all_connectors()
            return Response(data)
        except Exception as exc:
            logger.error("Error listing connectors: %s", exc)
            return Response({'error': 'Failed to list connectors'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    def retrieve(self, request, pk=None):
        """GET /api/connectors/{id}/ - connector detail. ?reveal=true decrypts sensitive fields."""
        reveal = request.query_params.get('reveal', '').lower() in ('true', '1', 'yes')
        try:
            data = get_connector_by_id(pk, reveal=reveal)
            return Response(data)
        except KeyError:
            return Response({'error': f"Connector '{pk}' not found"}, status=status.HTTP_404_NOT_FOUND)
        except Exception as exc:
            logger.error("Error retrieving connector '%s': %s", pk, exc)
            return Response({'error': f"Failed to retrieve connector '{pk}'"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    def partial_update(self, request, pk=None):
        """PATCH /api/connectors/{id}/ - save field overrides."""
        fields = request.data.get('fields', {})
        if not isinstance(fields, dict):
            return Response({'error': "'fields' must be a dict"}, status=status.HTTP_400_BAD_REQUEST)
        try:
            save_connector_overrides(pk, fields)
            data = get_connector_by_id(pk)
            return Response(data)
        except KeyError:
            return Response({'error': f"Connector '{pk}' not found"}, status=status.HTTP_404_NOT_FOUND)
        except PermissionError:
            return Response({'error': f"Connector '{pk}' is read-only and cannot be overridden"}, status=status.HTTP_403_FORBIDDEN)
        except Exception as exc:
            logger.error("Error saving overrides for connector '%s': %s", pk, exc)
            return Response({'error': f"Failed to save overrides for connector '{pk}'"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=True, methods=['post'], url_path='test')
    def test(self, request, pk=None):
        """
        POST /api/connectors/{id}/test/ - run health_check. Also returns the
        refreshed connector (with its updated health status) so the frontend
        can update the dashboard immediately, without waiting for a page reload.
        """
        try:
            result = test_connector(pk)
            connector = get_connector_by_id(pk)
            return Response({**result, 'connector': connector})
        except KeyError:
            return Response({'error': f"Connector '{pk}' not found"}, status=status.HTTP_404_NOT_FOUND)
        except Exception as exc:
            logger.error("Error testing connector '%s': %s", pk, exc)
            return Response({'success': False, 'message': f"Failed to test connector '{pk}'"})

    @action(detail=True, methods=['post'], url_path='pause')
    def pause(self, request, pk=None):
        """POST /api/connectors/{id}/pause/ - {"paused": bool}: stop (or resume) what goes through the connector."""
        paused = request.data.get('paused')
        if not isinstance(paused, bool):
            return Response({'error': "'paused' must be a boolean"}, status=status.HTTP_400_BAD_REQUEST)
        try:
            set_paused(pk, paused)
            return Response(get_connector_by_id(pk))
        except KeyError:
            return Response({'error': f"Connector '{pk}' not found"}, status=status.HTTP_404_NOT_FOUND)
        except PermissionError as exc:
            return Response({'error': str(exc)}, status=status.HTTP_403_FORBIDDEN)
        except Exception as exc:
            logger.error("Error pausing connector '%s': %s", pk, exc)
            return Response({'error': f"Failed to pause connector '{pk}'"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=True, methods=['post'], url_path='reset-field')
    def reset_field(self, request, pk=None):
        """POST /api/connectors/{id}/reset-field/ - drop one field's override, {"field": name}."""
        field_name = request.data.get('field')
        if not field_name:
            return Response({'error': "'field' is required"}, status=status.HTTP_400_BAD_REQUEST)
        try:
            reset_connector_field(pk, field_name)
            data = get_connector_by_id(pk)
            return Response(data)
        except KeyError:
            return Response({'error': f"Connector '{pk}' or field '{field_name}' not found"}, status=status.HTTP_404_NOT_FOUND)
        except PermissionError:
            return Response({'error': f"Connector '{pk}' is read-only and cannot be overridden"}, status=status.HTTP_403_FORBIDDEN)
        except Exception as exc:
            logger.error("Error resetting field '%s' on connector '%s': %s", field_name, pk, exc)
            return Response({'error': f"Failed to reset field '{field_name}' on connector '{pk}'"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=True, methods=['get'], url_path='deliveries')
    def deliveries(self, request, pk=None):
        """GET /api/connectors/{id}/deliveries/ - what the connector did, newest first (?kind= keeps one kind of it)."""
        from .models import ConnectorEvent
        try:
            get_connector_by_id(pk)
        except KeyError:
            return Response({'error': f"Connector '{pk}' not found"}, status=status.HTTP_404_NOT_FOUND)
        events = ConnectorEvent.objects.filter(connector_id=pk)
        kind = request.query_params.get('kind')
        if kind:
            events = events.filter(kind=kind)
        return Response([
            {'id': e.pk, 'kind': e.kind, 'ok': e.ok, 'message': e.message, 'subject': e.subject, 'duration': e.duration,
             'created_at': e.created_at}
            for e in events[:ConnectorEvent.KEEP]
        ])

    @action(detail=True, methods=['get'], url_path='usage')
    def usage(self, request, pk=None):
        """GET /api/connectors/{id}/usage/ - calls, tokens and estimated cost of an AI over ?days=7|30|90, and per day."""
        from datetime import date, timedelta
        from django.db.models import Sum
        from common.stats import window_days
        from .models import AIUsage
        try:
            get_connector_by_id(pk)
        except KeyError:
            return Response({'error': f"Connector '{pk}' not found"}, status=status.HTTP_404_NOT_FOUND)
        window = window_days(request)
        today = date.today()
        days = [today - timedelta(days=i) for i in range(window - 1, -1, -1)]
        rows = {u.day: u for u in AIUsage.objects.filter(connector_id=pk, day__gte=days[0])}
        total = AIUsage.objects.filter(connector_id=pk, day__gte=days[0]).aggregate(
            calls=Sum('calls'), failed=Sum('failed'), prompt=Sum('prompt_tokens'), completion=Sum('completion_tokens'), cost=Sum('cost'))
        return Response({
            'windowDays': window,
            'calls': total['calls'] or 0,
            'failed': total['failed'] or 0,
            'promptTokens': total['prompt'] or 0,
            'completionTokens': total['completion'] or 0,
            'cost': round(total['cost'] or 0, 4),
            'perDay': [{
                'date': d.isoformat(),
                'calls': rows[d].calls if d in rows else 0,
                'tokens': (rows[d].prompt_tokens + rows[d].completion_tokens) if d in rows else 0,
                'cost': round(rows[d].cost, 4) if d in rows else 0,
            } for d in days],
        })

    @action(detail=True, methods=['post'], url_path='set-default-llm')
    def set_default_llm(self, request, pk=None):
        """
        POST /api/connectors/{id}/set-default-llm/ - {"is_default_llm": bool}: make this AI the default one, or stop it
        being so. The former default AI takes rank 1 of the fallback order when it works, the others move down one.
        """
        is_default = request.data.get('is_default_llm', True)
        try:
            apply_default_llm(pk, bool(is_default))
            return Response(get_connector_by_id(pk))
        except KeyError as exc:
            return Response({'error': str(exc.args[0])}, status=status.HTTP_404_NOT_FOUND)
        except Exception as exc:
            logger.error("Error setting default AI for connector '%s': %s", pk, exc)
            return Response({'error': f"Failed to set default AI for '{pk}'"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


    @action(detail=False, methods=['post'], url_path='llm-fallback-order')
    def llm_fallback_order(self, request):
        """
        POST /api/connectors/llm-fallback-order/ - {"order": ["anthropic", "gemini"]}: the ranked AIs in a new order.
        An AI joins the order once its test succeeds and leaves it when it is paused, changed or fails its test:
        only the order changes here. Returns every connector.
        """
        try:
            reorder_llm_fallback(request.data.get('order'))
            return Response(get_all_connectors())
        except ValueError as exc:
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as exc:
            logger.error("Error saving the AI fallback order: %s", exc)
            return Response({'error': 'Failed to save the AI fallback order'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class NotificationListView(APIView):
    """GET /api/connectors/notifications/ - every notification with what is on for each channel."""
    permission_classes = [IsSuperUser]

    def get(self, request):
        try:
            return Response(describe_all())
        except Exception as exc:
            logger.error("Error listing notifications: %s", exc)
            return Response({'error': 'Failed to list notifications'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class NotificationSettingView(APIView):
    """PATCH /api/connectors/notifications/<type>/<channel>/ - switch a channel on or off, choose the fields."""
    permission_classes = [IsSuperUser]

    def patch(self, request, type_id, channel):
        try:
            save_setting(
                type_id, channel, enabled=request.data.get('enabled'), fields=request.data.get('fields'),
                template_text=request.data.get('template', UNSET), title=request.data.get('title', UNSET),
                notify_if_ticket=request.data.get('notify_if_ticket'),
            )
            return Response(describe(type_id))
        except KeyError as exc:
            return Response({'error': exc.args[0]}, status=status.HTTP_404_NOT_FOUND)
        except ValueError as exc:
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as exc:
            logger.error("Error saving the notification '%s' on '%s': %s", type_id, channel, exc)
            return Response({'error': 'Failed to save the notification'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class NotificationModuleView(APIView):
    """
    POST /api/connectors/notifications/module/<module>/ - {"enabled": bool, "channel": optional}: every notification of a
    module, on every channel (or on the one asked for).
    """
    permission_classes = [IsSuperUser]

    def post(self, request, module):
        enabled = request.data.get('enabled')
        if not isinstance(enabled, bool):
            return Response({'error': "'enabled' must be a boolean"}, status=status.HTTP_400_BAD_REQUEST)
        only = request.data.get('channel')
        try:
            types = [t for t in describe_all() if t['module'] == module]
            if not types:
                return Response({'error': f"Module '{module}' not found"}, status=status.HTTP_404_NOT_FOUND)
            for t in types:
                for channel in t['channels']:
                    if only in (None, channel):
                        save_setting(t['id'], channel, enabled=enabled)
            return Response([describe(t['id']) for t in types])
        except Exception as exc:
            logger.error("Error switching the notifications of '%s': %s", module, exc)
            return Response({'error': 'Failed to save the notifications'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class NotificationChannelView(APIView):
    """POST /api/connectors/notifications/channel/<channel>/ - {"enabled": bool}: every notification that has a message on that channel."""
    permission_classes = [IsSuperUser]

    def post(self, request, channel):
        enabled = request.data.get('enabled')
        if not isinstance(enabled, bool):
            return Response({'error': "'enabled' must be a boolean"}, status=status.HTTP_400_BAD_REQUEST)
        try:
            types = [t for t in describe_all() if channel in t['channels']]
            if not types:
                return Response({'error': f"Channel '{channel}' not found"}, status=status.HTTP_404_NOT_FOUND)
            for t in types:
                save_setting(t['id'], channel, enabled=enabled)
            return Response([describe(t['id']) for t in types])
        except Exception as exc:
            logger.error("Error switching the notifications of '%s': %s", channel, exc)
            return Response({'error': 'Failed to save the notifications'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


# The modules a user can subscribe to by e-mail: notification module -> (app of its Subscriber model, name)
SUBSCRIBABLE = {
    'threats_watcher': ('threats_watcher', 'Threats Watcher'),
    'cyber_watch': ('cyber_watch', 'Cyber Watch'),
    'data_leak': ('data_leak', 'Data Leak'),
    'dns_finder': ('dns_finder', 'DNS Finder'),
    'website_monitoring': ('site_monitoring', 'Website Monitoring'),
}


def _subscriber_model(module):
    from django.apps import apps
    return apps.get_model(SUBSCRIBABLE[module][0], 'Subscriber')


def _my_subscription(user, module, email_on):
    """What the user receives from a module: the e-mail switch, and the kinds they chose (the notify_* flags of their subscription)."""
    model = _subscriber_model(module)
    row = model.objects.filter(user_rec=user).first()
    flags = [f for f in model._meta.get_fields() if f.name.startswith('notify_')]
    return {
        'module': module,
        'label': SUBSCRIBABLE[module][1],
        'available': email_on,
        'email': bool(row and row.email),
        'flags': [{'name': f.name, 'label': str(f.verbose_name), 'value': bool(getattr(row, f.name)) if row else bool(f.default)} for f in flags],
    }


class MyNotificationsView(APIView):
    """
    GET /api/connectors/notifications/mine/ - what the signed-in user receives by e-mail, per module.
    PATCH - {"module": id, "email": bool, "flags": {"notify_x": bool}}: subscribe, unsubscribe, or choose the kinds.
    """
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        on = {t['module'] for t in describe_all() if t['channels'].get('email', {}).get('enabled')}
        return Response([_my_subscription(request.user, m, m in on) for m in SUBSCRIBABLE])

    def patch(self, request):
        module = request.data.get('module')
        if module not in SUBSCRIBABLE:
            return Response({'error': 'Unknown module'}, status=status.HTTP_404_NOT_FOUND)
        email, flags = request.data.get('email'), request.data.get('flags') or {}
        model = _subscriber_model(module)
        allowed = {f.name for f in model._meta.get_fields() if f.name.startswith('notify_')}
        if (email is not None and not isinstance(email, bool)) or not isinstance(flags, dict) \
                or not set(flags) <= allowed or not all(isinstance(v, bool) for v in flags.values()):
            return Response({'error': 'Invalid subscription'}, status=status.HTTP_400_BAD_REQUEST)
        row, _ = model.objects.get_or_create(user_rec=request.user)
        if email is not None:
            row.email = email
        for name, value in flags.items():
            setattr(row, name, value)
        row.save()
        on = {t['module'] for t in describe_all() if t['channels'].get('email', {}).get('enabled')}
        return Response(_my_subscription(request.user, module, module in on))


class NotificationPreviewView(APIView):
    """POST /api/connectors/notifications/<type>/<channel>/preview/ - the message, from a fictional sample."""
    permission_classes = [IsSuperUser]

    def post(self, request, type_id, channel):
        try:
            return Response(preview(
                type_id, channel, request.data.get('fields'),
                template_text=request.data.get('template', UNSET), title=request.data.get('title', UNSET),
            ))
        except KeyError as exc:
            return Response({'error': exc.args[0]}, status=status.HTTP_404_NOT_FOUND)
        except ValueError as exc:
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as exc:
            logger.error("Error building the preview of '%s' on '%s': %s", type_id, channel, exc)
            return Response({'error': 'Failed to build the preview'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class NotificationTestView(APIView):
    """
    POST /api/connectors/notifications/<type>/<channel>/test/ - send the saved message, built from the fictional sample and
    marked [TEST], to Slack or Citadel (the two chat channels: a test on TheHive would open a case, on e-mail it would write
    to people). Answers `{success, message}`.
    """
    permission_classes = [IsSuperUser]
    CHANNELS = ('slack', 'citadel')

    def post(self, request, type_id, channel):
        from common.core import citadel_content
        from common.utils.send_citadel_messages import send_citadel_message
        from common.utils.send_slack_messages import send_slack_message
        from .core import get_citadel_config, get_slack_config, record_event
        from .notifications.store import render_message
        try:
            ntype = get_type(type_id)
        except KeyError as exc:
            return Response({'error': exc.args[0]}, status=status.HTTP_404_NOT_FOUND)
        if channel not in self.CHANNELS or channel not in ntype.channels:
            return Response({'error': 'A test can be sent to Slack or Citadel, when the notification has a message there'},
                            status=status.HTTP_400_BAD_REQUEST)
        try:
            ctx = ntype.sample()
            if channel == 'citadel':
                content = citadel_content(type_id, ctx)
                content['body'] = '[TEST] ' + content['body']
                content['formatted_body'] = '<strong>[TEST]</strong> ' + content['formatted_body']
                sent, reason = send_citadel_message(content, get_citadel_config()['room_id'], f'{type_id} (test)')
            else:
                text = '[TEST] ' + render_message(type_id, 'slack', ctx)
                sent, reason = send_slack_message(text, get_slack_config()['channel'], f'{type_id} (test)')
        except Exception as exc:
            logger.error("Error sending the test of '%s' on '%s': %s", type_id, channel, exc)
            sent, reason = False, 'Unexpected error'
        record_event(channel, 'notification', sent, '' if sent else f'test failed ({reason})', subject=f'{type_id} (test)')
        label = 'Citadel' if channel == 'citadel' else 'Slack'
        if sent:
            return Response({'success': True, 'message': f'Test sent to {label}.'})
        return Response({'success': False, 'message': f'The test was not sent to {label}: {reason}. See the Deliveries tab of the connector.'})
