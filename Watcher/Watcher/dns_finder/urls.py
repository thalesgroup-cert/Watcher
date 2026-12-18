from django.urls import path
from rest_framework import routers
from .api import DnsMonitoredViewSet, DnsTwistedViewSet, AlertViewSet, MISPViewSet, KeywordMonitoredViewSet, \
    ThreatsMonitoredView, ThreatDetailView

from common.utils.schedulers import schedulers_enabled
from .core import start_scheduler

router = routers.DefaultRouter()
router.register('api/dns_finder/dns_monitored', DnsMonitoredViewSet, 'dns_monitored')
router.register('api/dns_finder/keyword_monitored', KeywordMonitoredViewSet, 'keyword_monitored')
router.register('api/dns_finder/dns_twisted', DnsTwistedViewSet, 'dns_twisted')
router.register('api/dns_finder/alert', AlertViewSet, 'alert')
router.register('api/dns_finder/misp', MISPViewSet, 'misp')

urlpatterns = router.urls + [
    path('api/dns_finder/threats_monitored/', ThreatsMonitoredView.as_view(), name='threats_monitored'),
    path('api/dns_finder/threats_monitored/<int:pk>/', ThreatDetailView.as_view(), name='threat_detail'),
]

if schedulers_enabled():
    start_scheduler()
