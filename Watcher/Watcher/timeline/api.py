from datetime import timedelta

from django.contrib.contenttypes.models import ContentType
from django.db.models import Count, Q
from django.utils import timezone
from rest_framework import permissions, viewsets
from rest_framework.decorators import action
from rest_framework.pagination import CursorPagination
from rest_framework.response import Response

from .models import TimelineEvent
from .serializers import TimelineEventSerializer


class FeedPagination(CursorPagination):
    """Newest first, no COUNT(*): the table holds hundreds of thousands of automated events."""
    page_size = 30
    page_size_query_param = 'page_size'
    max_page_size = 100
    ordering = ('-timestamp', '-id')


# The periods of the feed besides "today", in days
FEED_PERIOD_DAYS = {'7d': 7, '30d': 30}


# The steps of the setup guide that a person does by creating something: step -> (app, model) of what they create
SETUP_STEPS = {
    'domain': ('common', 'legitimatedomain'),
    'dns-domain': ('dns_finder', 'dnsmonitored'),
    'dns-keyword': ('dns_finder', 'keywordmonitored'),
    'site': ('site_monitoring', 'site'),
    'leak': ('data_leak', 'keyword'),
    'rule': ('cyber_watch', 'watchrule'),
}


def _split(value):
    return [v for v in (value or '').split(',') if v]


class TimelineEventViewSet(viewsets.ReadOnlyModelViewSet):
    """
    Timeline events. list: history of one object (content_type, object_id). feed: activity of every module, newest first
    (actor people | automated | me | all, module, action, search). summary: counters of the feed header.
    """
    permission_classes = [permissions.IsAuthenticated]
    serializer_class = TimelineEventSerializer

    def get_queryset(self):
        qs = TimelineEvent.objects.none()

        model_label = self.request.query_params.get('content_type')
        object_id = self.request.query_params.get('object_id')

        if not model_label or not object_id:
            return qs

        try:
            app_label, model_name = model_label.split('.')
            ct = ContentType.objects.get(app_label=app_label, model=model_name)
        except (ValueError, ContentType.DoesNotExist):
            return qs

        return TimelineEvent.objects.filter(
            content_type=ct, object_id=object_id
        ).select_related('user__profile', 'content_type')

    def _feed_queryset(self):
        params = self.request.query_params
        # user/profile are prefetched: joining them makes MySQL drop the timestamp index and sort the whole table.
        qs = TimelineEvent.objects.select_related('content_type').prefetch_related('user__profile')

        actor = params.get('actor', 'people')
        if actor == 'people':
            qs = qs.filter(user__isnull=False)
        elif actor == 'automated':
            qs = qs.filter(user__isnull=True)
        elif actor == 'me':
            qs = qs.filter(user=self.request.user)

        # A period: from midnight, or the last 7 or 30 days. Anything else is every period.
        period = params.get('period', '')
        if period == 'today':
            qs = qs.filter(timestamp__gte=timezone.now().replace(hour=0, minute=0, second=0, microsecond=0))
        elif period in FEED_PERIOD_DAYS:
            qs = qs.filter(timestamp__gte=timezone.now() - timedelta(days=FEED_PERIOD_DAYS[period]))

        modules = _split(params.get('module'))
        if modules:
            qs = qs.filter(content_type__app_label__in=modules)

        actions = _split(params.get('action'))
        if actions:
            qs = qs.filter(action__in=actions)

        search = params.get('search', '').strip()
        if search:
            qs = qs.filter(object_repr__icontains=search)

        return qs

    @action(detail=False, methods=['get'])
    def feed(self, request):
        paginator = FeedPagination()
        page = paginator.paginate_queryset(self._feed_queryset(), request, view=self)
        return paginator.get_paginated_response(self.get_serializer(page, many=True).data)

    @action(detail=False, methods=['get'])
    def progress(self, request):
        """The steps of the setup guide the signed-in person did themselves: they created something of that kind."""
        made = set(TimelineEvent.objects.filter(user=request.user, action=TimelineEvent.ACTION_CREATED)
                   .values_list('content_type__app_label', 'content_type__model').distinct())
        return Response({step: kind in made for step, kind in SETUP_STEPS.items()})

    @action(detail=False, methods=['get'])
    def summary(self, request):
        now = timezone.now()
        today = now.replace(hour=0, minute=0, second=0, microsecond=0)
        if request.query_params.get('actor') == 'me':
            # What the signed-in person did: the figures of "My activity"
            mine = TimelineEvent.objects.filter(user=request.user, timestamp__gte=now - timedelta(days=7))
            today_of = lambda action: Count('id', filter=Q(timestamp__gte=today, action=action))
            return Response(mine.aggregate(
                week=Count('id'),
                today=Count('id', filter=Q(timestamp__gte=today)),
                created_today=today_of(TimelineEvent.ACTION_CREATED),
                updated_today=today_of(TimelineEvent.ACTION_UPDATED),
                deleted_today=today_of(TimelineEvent.ACTION_DELETED),
            ))
        week = TimelineEvent.objects.filter(timestamp__gte=now - timedelta(days=7))
        people_week = week.filter(user__isnull=False)

        counts = week.aggregate(
            people_today=Count('id', filter=Q(user__isnull=False, timestamp__gte=today)),
            automated_today=Count('id', filter=Q(user__isnull=True, timestamp__gte=today)),
            people_week=Count('id', filter=Q(user__isnull=False)),
        )
        counts['contributors_week'] = people_week.values('user').distinct().count()
        counts['by_module_week'] = {
            row['content_type__app_label']: row['n']
            for row in people_week.values('content_type__app_label').annotate(n=Count('id'))
        }
        return Response(counts)
