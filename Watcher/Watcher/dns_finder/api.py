import logging
from .models import DnsMonitored, DnsTwisted, Alert, KeywordMonitored

logger = logging.getLogger('watcher.dns_finder')
from rest_framework import viewsets, permissions, status
from rest_framework.views import APIView
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.pagination import PageNumberPagination
from django.db.models import Count, Max, Prefetch, Q
from django.db.models.functions import TruncDate
from rest_framework import filters
from django.utils import timezone
from datetime import timedelta
from .serializers import AlertSerializer, DnsMonitoredSerializer, DnsTwistedSerializer, \
    MISPSerializer, KeywordMonitoredSerializer
from .threats import OPEN_STATUSES, serialize_threats, threats_queryset
from common.bulk import BulkActionMixin, BulkCreateMixin, normalize_domain
from common.stats import window_days


# Pagination
class StandardResultsSetPagination(PageNumberPagination):
    page_size = 100
    page_size_query_param = 'page_size'
    max_page_size = 1000


def threat_counts(prefix):
    """Annotations of a watched asset (domain or keyword): its threats, the open ones, the last one."""
    alert = f'{prefix}__alert'
    return {
        'threats_count': Count(alert),
        'open_threats_count': Count(alert, filter=Q(**{f'{alert}__status__in': OPEN_STATUSES})),
        'last_threat_at': Max(f'{alert}__created_at'),
    }


# DnsMonitored Viewset
class DnsMonitoredViewSet(BulkCreateMixin, BulkActionMixin, viewsets.ModelViewSet):
    bulk_field = 'domain_name'
    bulk_normalizer = staticmethod(normalize_domain)
    permission_classes = [
        permissions.DjangoModelPermissions
    ]
    serializer_class = DnsMonitoredSerializer
    pagination_class = StandardResultsSetPagination
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['domain_name']
    ordering_fields = ['domain_name', 'created_at', 'threats_count', 'open_threats_count', 'takeover_count', 'last_threat_at']

    def get_queryset(self):
        from timeline.models import TimelineEvent
        return DnsMonitored.objects.annotate(
            **threat_counts('dnstwisted'),
            takeover_count=Count('dnstwisted__alert', filter=Q(
                dnstwisted__alert__source=Alert.SOURCE_SUBDOMAIN_TAKEOVER,
                dnstwisted__alert__status__in=OPEN_STATUSES,
            )),
        ).order_by('-created_at').prefetch_related(
            Prefetch(
                'timeline_events',
                queryset=TimelineEvent.objects.select_related('user__profile').order_by('-timestamp'),
                to_attr='_timeline_events',
            )
        )

    @action(detail=False, methods=['get'], permission_classes=[permissions.IsAuthenticated], url_path='statistics')
    def get_statistics(self, request):
        """
        Return statistics for the DNS Threats Monitored module: counters, threats per status and per source,
        threats per day and source over the window (?days=7|30|90, 30 by default), and the certificate issuers and dnstwist fuzzers
        with the most threats. The assets with the most threats come from their own lists (?ordering=-threats_count):
        counting threats per asset means aggregating every alert, too slow for a request made by every page.
        """
        try:
            today = timezone.now().date()
            week_ago = timezone.now() - timedelta(days=7)
            window = window_days(request)
            days = [today - timedelta(days=i) for i in range(window - 1, -1, -1)]
            sources = [value for value, _ in Alert.SOURCE_CHOICES]
            per_day = {d: dict.fromkeys(sources, 0) for d in days}
            for row in (Alert.objects.filter(created_at__gte=days[0])
                        .annotate(day=TruncDate('created_at')).values('day', 'source').annotate(n=Count('id'))):
                if row['day'] in per_day and row['source'] in sources:
                    per_day[row['day']][row['source']] = row['n']

            # Only certificate-sourced rows carry an issuer and only dnstwist rows a fuzzer (see DnsTwisted):
            # no join on the alerts is needed to rank them.
            def top(queryset, field):
                return [{'name': row[field], 'count': row['n']} for row in
                        queryset.exclude(**{f'{field}__isnull': True}).exclude(**{field: ''})
                        .values(field).annotate(n=Count('id')).order_by('-n', field)[:8]]

            # One pass over the alerts: every status / source counter is derived from (status, source) pairs.
            pairs = {(s, src): n for s, src, n in
                     Alert.objects.values_list('status', 'source').annotate(n=Count('id')).order_by()}

            def total(status=None, source=None, statuses=None):
                return sum(n for (s, src), n in pairs.items()
                           if (status is None or s == status) and (statuses is None or s in statuses)
                           and (source is None or src == source))

            by_status, by_source = {}, {}
            for (s, src), n in pairs.items():
                by_status[s] = by_status.get(s, 0) + n
                by_source[src] = by_source.get(src, 0) + n
            takeover = Alert.SOURCE_SUBDOMAIN_TAKEOVER
            return Response({
                'openAlerts':       total(statuses=OPEN_STATUSES),
                'confirmedAlerts':  total(status=Alert.STATUS_CONFIRMED),
                'openTakeover':     total(statuses=OPEN_STATUSES, source=takeover),
                'byStatus':         by_status,
                'bySource':         by_source,
                'windowDays':       window,
                'perDay':           [{'date': d.isoformat(), **per_day[d]} for d in days],
                'topIssuers':       top(DnsTwisted.objects.all(), 'issuer'),
                'topFuzzers':       top(DnsTwisted.objects.all(), 'fuzzer'),
                'totalAlerts':      total(),
                'newToday':         sum(per_day[today].values()),
                'newThisWeek':      Alert.objects.filter(created_at__gte=week_ago).count(),
                'totalDnsMonitored': DnsMonitored.objects.count(),
                'totalKeywords':    KeywordMonitored.objects.count(),
                'totalDanglingSubdomains': total(source=takeover),
                'totalDanglingConfirmed':  total(status=Alert.STATUS_CONFIRMED, source=takeover),
                'totalDanglingSuspected':  total(status=Alert.STATUS_SUSPECTED, source=takeover),
            }, status=status.HTTP_200_OK)
        except Exception:
            logger.exception("Error computing DNS Threats Monitored statistics")
            return Response({'error': 'An internal error occurred.'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=True, methods=['get'], permission_classes=[permissions.IsAuthenticated], url_path='dangling_subdomains')
    def get_dangling_subdomains(self, request, pk=None):
        """Return every dangling-subdomain-detection DnsTwisted row tracked
        for this Corporate DNS asset (rows with a subdomain_takeover Alert)."""
        dns_monitored = self.get_object()
        subdomains = DnsTwisted.objects.filter(
            dns_monitored=dns_monitored, alert__source=Alert.SOURCE_SUBDOMAIN_TAKEOVER
        ).order_by('-created_at')
        serializer = DnsTwistedSerializer(subdomains, many=True)
        return Response(serializer.data)


# KeywordMonitored Viewset
class KeywordMonitoredViewSet(BulkCreateMixin, BulkActionMixin, viewsets.ModelViewSet):
    bulk_field = 'name'
    permission_classes = [
        permissions.DjangoModelPermissions
    ]
    serializer_class = KeywordMonitoredSerializer
    pagination_class = StandardResultsSetPagination
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['name']
    ordering_fields = ['name', 'created_at', 'threats_count', 'open_threats_count', 'last_threat_at']

    def get_queryset(self):
        from timeline.models import TimelineEvent
        return KeywordMonitored.objects.annotate(**threat_counts('dnstwisted')).order_by('-created_at').prefetch_related(
            Prefetch(
                'timeline_events',
                queryset=TimelineEvent.objects.select_related('user__profile').order_by('-timestamp'),
                to_attr='_timeline_events',
            )
        )


# DnsTwisted Viewset
class DnsTwistedViewSet(viewsets.ModelViewSet):
    permission_classes = [
        permissions.DjangoModelPermissions
    ]
    serializer_class = DnsTwistedSerializer
    pagination_class = StandardResultsSetPagination
    
    def get_queryset(self):
        return DnsTwisted.objects.select_related(
            'dns_monitored',
            'keyword_monitored'
        ).order_by('-created_at')


# Alert Viewset
class ChangeAlertPermission(permissions.BasePermission):
    """The Django `change` permission on alerts, for an action that is a POST but changes nothing."""

    def has_permission(self, request, view):
        return request.user.is_authenticated and request.user.has_perm('dns_finder.change_alert')


def _as_bool(value):
    return value is True or str(value).lower() in ('true', '1')


class AlertViewSet(BulkActionMixin, viewsets.ModelViewSet):
    bulk_update_fields = ('status', 'create_thehive_alert', 'create_thehive_note')
    # Per request: how many tickets are looked for, and how many TheHive alerts are created
    THEHIVE_MAX = 50
    THEHIVE_WORKERS = 4
    thehive_result = None
    thehive_created = 0

    def get_permissions(self):
        if self.action == 'thehive_check':
            return [permissions.IsAuthenticated(), ChangeAlertPermission()]
        return super().get_permissions()

    def bulk_label(self, obj):
        return obj.dns_twisted.domain_name

    permission_classes = [
        permissions.DjangoModelPermissions
    ]    
    serializer_class = AlertSerializer
    pagination_class = StandardResultsSetPagination
    
    def get_queryset(self):
        return Alert.objects.select_related(
            'dns_twisted',
            'dns_twisted__dns_monitored',
            'dns_twisted__keyword_monitored'
        ).order_by('-created_at')

    def perform_update(self, serializer):
        """
        A manual status change notifies nobody. It comments the TheHive ticket, if any, or creates a TheHive alert
        when the analyst asked for it ("create_thehive_alert") and none exists.
        """
        from .core import manual_thehive_update
        from common.core import NOTE_MAX_LENGTH
        note = serializer.initial_data.get('create_thehive_note')
        note = note.strip() if isinstance(note, str) else ''
        if len(note) > NOTE_MAX_LENGTH:
            raise ValidationError({'create_thehive_note': f'At most {NOTE_MAX_LENGTH} characters.'})
        old_status = serializer.instance.status
        super().perform_update(serializer)
        alert = serializer.instance
        self.thehive_result = None
        wanted = _as_bool(serializer.initial_data.get('create_thehive_alert'))
        # "Send to TheHive" from the sheet keeps the status; it only counts when it asks for the alert
        if alert.status == old_status and not (wanted and alert.status in (alert.STATUS_SUSPECTED, alert.STATUS_CONFIRMED)):
            return
        create = wanted and self.thehive_created < self.THEHIVE_MAX
        result = manual_thehive_update(alert, old_status, alert.status, self.request.user.get_username(), create=create, note=note)
        if result['action'] == 'created':
            self.thehive_created += 1
        elif wanted and not create and result['action'] == 'none':
            result = {'action': 'skipped', 'message': 'limit'}
        self.thehive_result = result

    def update(self, request, *args, **kwargs):
        response = super().update(request, *args, **kwargs)
        if self.thehive_result:
            response.data['thehive'] = self.thehive_result
        return response

    def bulk_row_extra(self, obj):
        result = self.thehive_result
        if not result or result['action'] == 'none':
            return {}
        return {'thehive': result['action'], 'thehive_url': result.get('url')}

    def bulk_update_message(self, obj):
        result = self.thehive_result
        if not result or result['action'] == 'none':
            return None
        return f"{result['action']}: {result['message']}" if result['action'] == 'skipped' else result['message']

    @action(detail=False, methods=['post'], url_path='thehive_check')
    def thehive_check(self, request):
        """
        For each alert: the TheHive ticket it has (type and id), or whether an alert can be created for it and what
        it would say (title and severity, made for the optional "status" the analyst picks).
        Only the first THEHIVE_MAX are looked at, the others are "skipped: limit".
        """
        from concurrent.futures import ThreadPoolExecutor
        from django.db import connections
        from .core import thehive_check
        ids, error = self._bulk_ids(request)
        if error:
            return error
        status_picked = request.data.get('status')
        if status_picked not in ('suspected', 'confirmed'):
            status_picked = None
        found = {a.pk: a for a in self.get_queryset().filter(pk__in=ids[:self.THEHIVE_MAX])}

        def check(alert):
            try:
                return thehive_check(alert, status_picked)
            except Exception:
                logger.exception(f"TheHive check for {alert.dns_twisted.domain_name} failed")
                return {'ticket': None, 'can_create': False, 'reason': 'TheHive could not be reached', 'preview': None}
            finally:
                if self.THEHIVE_WORKERS > 1:
                    connections.close_all()

        alerts = [found[pk] for pk in ids[:self.THEHIVE_MAX] if pk in found]
        if self.THEHIVE_WORKERS > 1:
            with ThreadPoolExecutor(max_workers=self.THEHIVE_WORKERS) as pool:
                checks = dict(zip((a.pk for a in alerts), pool.map(check, alerts)))
        else:
            checks = {a.pk: check(a) for a in alerts}
        results = []
        for index, pk in enumerate(ids):
            if index >= self.THEHIVE_MAX:
                results.append({'id': pk, 'ticket': None, 'can_create': False, 'reason': 'skipped: limit', 'preview': None})
            elif pk not in checks:
                results.append({'id': pk, 'ticket': None, 'can_create': False, 'reason': 'Not found', 'preview': None})
            else:
                results.append({'id': pk, **checks[pk]})
        return Response({'results': results})


class ExportPermission(permissions.DjangoModelPermissions):
    """
    Check for export permission.
    """

    def has_permission(self, request, view):
        has_permission = False
        # If User have permission to add website, then user have permission to export it
        if request.user.has_perm('site_monitoring.add_site'):
            has_permission = True
        return has_permission


# MISP Viewset
class MISPViewSet(viewsets.ModelViewSet):
    permission_classes = [
        ExportPermission
    ]
    serializer_class = MISPSerializer


# Unified DNS Threats Monitored view (all 3 sources via a single Alert queryset)
class ThreatsMonitoredView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        # Paginated in the database, then only the page is serialized.
        paginator = StandardResultsSetPagination()
        page = paginator.paginate_queryset(threats_queryset(request.query_params), request, view=self)
        return paginator.get_paginated_response(serialize_threats(page))


class ThreatDetailView(APIView):
    """One item of the DNS Threats Monitored feed, in the same shape as the list."""
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, pk):
        alert = threats_queryset({}).filter(pk=pk).first()
        if alert is None:
            return Response({'detail': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)
        return Response(serialize_threats([alert])[0])
