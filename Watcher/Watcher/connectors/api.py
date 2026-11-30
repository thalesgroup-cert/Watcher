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

    @action(detail=True, methods=['post'], url_path='set-default-llm')
    def set_default_llm(self, request, pk=None):
        """
        POST /api/connectors/{id}/set-default-llm/ 
        Set or unset this connector as the default AI.
        """
        from .models import ConnectorOverride
        
        is_default = request.data.get('is_default_llm', True)
        
        try:
            override, _ = ConnectorOverride.objects.get_or_create(connector_id=pk)
            
            override.is_default_llm = bool(is_default)
            override.save()
            
            data = get_connector_by_id(pk)
            return Response(data)
            
        except Exception as exc:
            logger.error("Error setting default AI for connector '%s': %s", pk, exc)
            return Response({'error': f"Failed to set default AI for '{pk}'"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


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
    """POST /api/connectors/notifications/module/<module>/ - {"enabled": bool}: every notification of a module, on every channel."""
    permission_classes = [IsSuperUser]

    def post(self, request, module):
        enabled = request.data.get('enabled')
        if not isinstance(enabled, bool):
            return Response({'error': "'enabled' must be a boolean"}, status=status.HTTP_400_BAD_REQUEST)
        try:
            types = [t for t in describe_all() if t['module'] == module]
            if not types:
                return Response({'error': f"Module '{module}' not found"}, status=status.HTTP_404_NOT_FOUND)
            for t in types:
                for channel in t['channels']:
                    save_setting(t['id'], channel, enabled=enabled)
            return Response([describe(t['id']) for t in types])
        except Exception as exc:
            logger.error("Error switching the notifications of '%s': %s", module, exc)
            return Response({'error': 'Failed to save the notifications'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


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
