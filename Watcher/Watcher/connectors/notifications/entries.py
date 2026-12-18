"""
The notifications Watcher sends: one entry per type, with its message on each channel.

A message is `head` + one line per selected field + `tail`. With every field selected it is the text Watcher sent
before the messages became configurable (checked against test_data/notification_golden.json).
"""
from django.conf import settings

from . import samples
from .catalogue import EmailSpec, Field, Layout, NotificationType, register

TAG = getattr(settings, 'SUBJECT_TAG_SITE_MONITORING', '')

def _value(key, link):
    """What a line shows; `link` marks it as the link to the object in Watcher."""
    return f"[[{{{key}}}]]" if link else f"{{{key}}}"


def _bullet(label, key, link=False):
    """Slack line."""
    return f"• *{label}:* {_value(key, link)}\n"


def _item(label, key, link=False):
    """Citadel line."""
    return f"<strong>{label}</strong>: {_value(key, link)}<br>"


def _plain(label, key):
    """TheHive line without markup."""
    return f"{label}: {{{key}}}\n"


def _row(label, key):
    """TheHive row of a markdown table."""
    return f"| **{label}** | {{{key}}} |\n"


def _room(title, intro=''):
    """
    Slack and Citadel: the title is plain text (no date, no module line); the link to the object in Watcher is on
    the line that names it. Then a sentence only when it says something the title does not.
    """
    return {
        'slack': Layout(head="*{title_line}*\n" + (intro + "\n" if intro else ""), headline=title),
        'citadel': Layout(head="<h4>{title_line}</h4>" + ("<p>" + intro + "</p>" if intro else ""), headline=title),
    }


NL_ = chr(10)


def _field(id, label, key, *, thehive=None, required=False, optional=False, link=False):
    """A line shown the same way on Slack and Citadel; `thehive` is its TheHive line (None: not on TheHive)."""
    return Field(id, label, slack=_bullet(label, key, link), citadel=_item(label, key, link), thehive=thehive, required=required,
                 optional=optional)


def _group_fields(breakdown_label):
    """The lines under the title of a grouped message: how the alerts split, and the first ones, each linked."""
    return (
        Field('breakdown', breakdown_label, slack=f"• *{breakdown_label}:* {{breakdown}}\n",
              citadel=f"<strong>{breakdown_label}</strong>: {{breakdown}}<br>", optional=True),
        Field('examples', 'Examples', slack="{items_list}\n", citadel="{items_list}<br>", optional=True),
    )


def _th_head(title, summary=''):
    """TheHive description: a heading, one sentence on what happened, then the start of a two-column table."""
    intro = f"{summary}\n\n" if summary else ''
    return f"## {title}\n\n{intro}| Field | Value |\n|-------|-------|\n"


def _table_head(title):
    return _th_head(f"CyberWatch - {title}")


# Every TheHive description ends with the way back to the object in Watcher.
_TH_TAIL = "\n[Open in Watcher]({object_url})\n"


THREATS_WATCHER = NotificationType(
    id='threats_watcher', label='Trendy words detected', module='threats_watcher', url_suffix='#/threats_watcher',
    sample=samples.threats_watcher,
    layouts={
        # The words come as lines, each one linking to its page in Watcher (see catalogue._words_block)
        'slack': Layout(head="*{title_line}*\n{words_list}\n", headline="🔥 Trendy threats detected"),
        'citadel': Layout(head="<h4>{title_line}</h4><p>{words_list}</p>", headline="🔥 Trendy threats detected"),
        'thehive': Layout(
            head="## Threats Watcher - Trendy words\n\nThese words are trending in the monitored sources:\n\n"
                 "```\n{words_list}\n```\n",
            tail=_TH_TAIL, title="Threats Watcher buzzword detected"),
    },
    email=EmailSpec('[WARNING] Threats Watcher buzzword detected', samples.email_threats_watcher),
    thehive_meta={'severity': 1, 'tlp': 1, 'pap': 1},
)

THREATS_WATCHER_WEEKLY = NotificationType(
    id='threats_watcher_weeklysummary', label='Weekly threat summary', module='threats_watcher',
    url_suffix='#/threats_watcher?read=weekly',
    sample=samples.threats_watcher_weeklysummary,
    layouts={
        'slack': Layout(head="*{title_line}*\n{summary_text}", headline="📊 Weekly report"),
        'citadel': Layout(head="<h4>{title_line}</h4><p>{summary_text}</p>", headline="📊 Weekly report"),
    },
    email=EmailSpec('[REPORT] Weekly Cyber Threat Intelligence Summary', samples.email_threats_watcher_weeklysummary),
)

_BREAKING_TITLE = '📰 Breaking news on "{keyword}"'

THREATS_WATCHER_BREAKING = NotificationType(
    id='threats_watcher_breakingnews', label='Breaking news', module='threats_watcher',
    url_suffix='#/threats_watcher?read=breaking',
    sample=samples.threats_watcher_breakingnews,
    layouts={
        'slack': Layout(head="*{title_line}*\n*Word:* [[{keyword}]]\n{summary_text}", headline=_BREAKING_TITLE),
        'citadel': Layout(head="<h4>{title_line}</h4><p><strong>Word</strong>: [[{keyword}]]</p><p>{summary_text}</p>",
                          headline=_BREAKING_TITLE),
    },
    # The link is the page of the word, when Watcher has it
    link_from='word_url',
    email=EmailSpec('[ALERT] Breaking News - Critical Threat Detected', samples.email_threats_watcher_breakingnews),
)

_LEAK_TITLE = '🔑 Data leak found for "{keyword_name}"'

DATA_LEAK = NotificationType(
    id='data_leak', label='Data leak alert', module='data_leak', url_suffix='#/data_leak',
    sample=samples.data_leak,
    fields=(
        Field('alert', 'Alert', slack="• *Alert:* [[#{alert_pk}]]\n", citadel="<strong>Alert</strong>: [[#{alert_pk}]]<br>", optional=True),
        _field('keyword_name', 'Keyword', 'keyword_name', thehive=_row('Keyword', 'keyword_name')),
        _field('url', 'Source', 'url', thehive=_row('Source', 'url'), required=True),
    ),
    layouts={
        **_room(_LEAK_TITLE),
        'thehive': Layout(
            head=_th_head("Data leak detected", "A page matching a monitored keyword was found."),
            tail=_TH_TAIL, title="New Data Leakage - Alert #{alert_pk} for {keyword_name} keyword"),
    },
    email=EmailSpec('[ALERT #{alert_pk}] Data Leak', samples.email_data_leak),
    thehive_meta={'severity': 1, 'tlp': 1, 'pap': 1},
    # The address of a page found by a search: written so that no preview visits it
    defang=('url',),
    defang_domains=('keyword_name',),
)

_LEAK_GROUP_TITLE = '🔑 {alerts_number} data leak alerts for "{keyword}"'

DATA_LEAK_GROUP = NotificationType(
    id='data_leak_group', label='Data leak alerts, grouped', module='data_leak', url_suffix='#/data_leak',
    sample=samples.data_leak_group,
    fields=_group_fields('Sources'),
    layouts={
        'slack': Layout(head="*{title_line}*\n", headline=_LEAK_GROUP_TITLE),
        'citadel': Layout(head="<h4>{title_line}</h4>", headline=_LEAK_GROUP_TITLE),
    },
    defang_domains=('keyword',),
    email=EmailSpec('[{alerts_number} ALERTS] Data Leak', samples.email_data_leak_group),
)


def _change(id, label, key, th_label=None):
    """A value that only exists when it changed: its line is left out of the message otherwise."""
    shown = th_label or label
    return Field(id, label, slack=_bullet(shown, key), citadel=_item(shown, key), thehive=_row(shown, key),
                 optional=True)


_SITE_TITLE = "🌐 {alert_type} on {domain_name_sanitized}"

WEBSITE_MONITORING = NotificationType(
    id='website_monitoring', label='Website change', module='website_monitoring', url_suffix='#/website_monitoring/',
    sample=samples.website_monitoring,
    fields=(
        _field('domain', 'Domain', 'domain_name_sanitized', required=True, link=True),
        Field('ticket', 'Ticket', slack=_bullet('Ticket', 'ticket'), citadel=_item('Ticket', 'ticket'), optional=True),
        _change('difference_score', 'Difference Score', 'difference_score', 'Content difference score'),
        _change('new_ip', 'New Ip', 'new_ip', 'New IP address'),
        _change('old_ip', 'Old Ip', 'old_ip', 'Previous IP address'),
        _change('new_ip_second', 'New Ip Second', 'new_ip_second', 'New second IP address'),
        _change('old_ip_second', 'Old IP Second', 'old_ip_second', 'Previous second IP address'),
        _change('new_mx_records', 'New MX Records', 'new_mx_records', 'New MX records'),
        _change('old_mx_records', 'Old MX Records', 'old_mx_records', 'Previous MX records'),
        _change('new_mail_server', 'New Mail Server', 'new_mail_A_record_ip', 'New mail server address'),
        _change('old_mail_server', 'Old Mail Server', 'old_mail_A_record_ip', 'Previous mail server address'),
        _change('new_server', 'New Server', 'new_server_banner', 'New server'),
        _change('old_server', 'Old Server', 'old_server_banner', 'Previous server'),
        _change('new_x_powered_by', 'New X-Powered-By', 'new_x_powered_by', 'New X-Powered-By'),
        _change('old_x_powered_by', 'Old X-Powered-By', 'old_x_powered_by', 'Previous X-Powered-By'),
        _change('new_registrar', 'New Registrar', 'new_registrar', 'New registrar'),
        _change('old_registrar', 'Old Registrar', 'old_registrar', 'Previous registrar'),
        _change('new_expiry_date', 'New Expiry Date', 'new_expiry_date', 'New expiry date'),
        _change('old_expiry_date', 'Old Expiry Date', 'old_expiry_date', 'Previous expiry date'),
        _change('new_ssl_expiry', 'New Certificate Expiry', 'new_ssl_expiry', 'New certificate expiry date'),
        _change('old_ssl_expiry', 'Old Certificate Expiry', 'old_ssl_expiry', 'Previous certificate expiry date'),
    ),
    layouts={
        **_room(_SITE_TITLE),
        'thehive': Layout(
            head=_th_head("Website monitoring - {alert_type}", "**{domain_name_sanitized}** is under surveillance."),
            tail=_TH_TAIL, title="Website Monitoring Detected - {alert_type} on {domain_name_sanitized}"),
    },
    email=EmailSpec('[' + TAG + '{ticket_id}] {alert_type} on {domain_name_sanitized}', samples.email_website_monitoring),
    thehive_meta={'severity': 1, 'tlp': 1, 'pap': 1},
    ticket_aware=True,
    # Mail servers of a monitored (possibly hostile) domain
    defang=('new_mx_records', 'old_mx_records'),
)

_DNS_TITLE = "🔎 Suspicious domain {dns_domain_name_sanitized}"

DNS_FINDER = NotificationType(
    id='dns_finder', label='Suspicious domain', module='dns_finder', url_suffix='#/dns_finder/',
    sample=samples.dns_finder,
    fields=(
        Field('alert', 'Alert', slack="• *Alert:* #{alert.pk}\n", citadel="<strong>Alert</strong>: #{alert.pk}<br>", optional=True),
        Field('twisted_dns', 'Twisted DNS', slack=_bullet('Suspicious domain', 'dns_domain_name_sanitized', True),
              citadel=_item('Suspicious domain', 'dns_domain_name_sanitized', True), required=True),
        Field('subdomain', 'Subdomain', thehive=_row('Suspicious domain', 'subdomain_sanitized'), required=True),
        Field('source', 'Source', slack=_bullet('Source', 'source_label'), citadel=_item('Source', 'source_label'),
              thehive=_row('Source', 'source_label'), optional=True),
        Field('parent_domain', 'Parent domain', thehive=_row('Parent domain', 'parent_domain_sanitized')),
        Field('keyword', 'Corporate keyword', slack=_bullet('Matches corporate keyword', 'alert.dns_twisted.keyword_monitored'),
              citadel=_item('Matches corporate keyword', 'alert.dns_twisted.keyword_monitored'),
              thehive=_row('Matches corporate keyword', 'keyword'), optional=True),
        Field('corporate_dns', 'Corporate DNS', slack=_bullet('Matches corporate domain', 'corporate_dns_sanitized'),
              citadel=_item('Matches corporate domain', 'corporate_dns_sanitized'),
              thehive=_row('Matches corporate domain', 'corporate_dns_sanitized'), optional=True),
        Field('fuzzer', 'Fuzzer', slack=_bullet('Detection method', 'alert.dns_twisted.fuzzer'),
              citadel=_item('Detection method', 'alert.dns_twisted.fuzzer'), thehive=_row('Detection method', 'fuzzer'),
              optional=True),
        Field('certificate', 'Certificate', thehive=_row('Certificate', 'certificate_summary'), optional=True),
        Field('analyst_note', 'Analyst note', thehive=_row('Analyst note', 'analyst_note'), optional=True),
        Field('created_by', 'Created by', thehive=_row('Created by', 'created_by'), required=True),
    ),
    layouts={
        **_room(_DNS_TITLE),
        # The text of the alert Watcher opens for a new suspicious domain (with the parent-domain search).
        'thehive': Layout(
            head=_th_head("New suspicious domain", "A domain that looks like a corporate asset was detected."),
            tail=_TH_TAIL, title="New Twisted DNS found - {parent_domain_sanitized}"),
    },
    email=EmailSpec('[ALERT #{alert.pk}] DNS Threats Monitored', samples.email_dns_finder),
    thehive_meta={'severity': 1, 'tlp': 1, 'pap': 1},
    thehive_per_alert=Layout(
        head=_th_head("New suspicious domain", "A domain that looks like a corporate asset was detected.")
             + "| **Suspicious domain** | {dns_domain_name_sanitized} |\n"
             "{{#if source_label}}| **Source** | {source_label} |\n{{/if}}"
             "{{#if alert.dns_twisted.keyword_monitored}}| **Matches corporate keyword** | "
             "{alert.dns_twisted.keyword_monitored} |\n{{/if}}"
             "{{#if corporate_dns_sanitized}}| **Matches corporate domain** | "
             "{corporate_dns_sanitized} |\n{{/if}}"
             "{{#if alert.dns_twisted.fuzzer}}| **Detection method** | {alert.dns_twisted.fuzzer} |\n{{/if}}"
             "| **Created by** | {created_by} |\n"
             "\n[Open in Watcher]({object_url})\n",
        title="New Twisted DNS found - {dns_domain_name_sanitized}"),
    # The case looked for is the one of the parent domain's monitored website.
    ticket_aware=True,
)

DNS_FINDER_CERT_TRANSPARENCY = NotificationType(
    id='dns_finder_cert_transparency', label='Suspicious domain from certificate transparency (email)',
    module='dns_finder', url_suffix='#/dns_finder/', sample=samples.dns_finder_cert_transparency,
    email=EmailSpec('[ALERT #{alert.pk}] DNS Threats Monitored', samples.email_dns_finder_cert_transparency),
)

_DNS_GROUP_TITLE = "🔎 {alerts_number} suspicious domains imitating {dns_domain_name_sanitized_group}"

DNS_FINDER_GROUP = NotificationType(
    id='dns_finder_group', label='Suspicious domains, grouped', module='dns_finder', url_suffix='#/dns_finder/',
    sample=samples.dns_finder_group,
    fields=_group_fields('Status'),
    layouts={
        'slack': Layout(head="*{title_line}*\n", headline=_DNS_GROUP_TITLE),
        'citadel': Layout(head="<h4>{title_line}</h4>", headline=_DNS_GROUP_TITLE),
    },
    email=EmailSpec('[{alerts_number} ALERTS] DNS Threats Monitored', samples.email_dns_finder_group),
)

_DANGLING_TITLE = "🔗 Subdomain takeover {takeover_verb} on {subdomain_sanitized}"

DNS_FINDER_DANGLING = NotificationType(
    id='dns_finder_dangling', label='Subdomain takeover', module='dns_finder', url_suffix='#/dns_finder/',
    sample=samples.dns_finder_dangling,
    fields=(
        Field('alert', 'Alert', slack="• *Alert:* #{alert.pk}\n", citadel="<strong>Alert</strong>: #{alert.pk}<br>", optional=True),
        _field('status', 'Status', 'takeover_status_detail', thehive=_row('Status', 'takeover_status_detail')),
        _field('subdomain', 'Subdomain', 'subdomain_sanitized', thehive=_row('Subdomain', 'subdomain_sanitized'),
               required=True, link=True),
        _field('parent_domain', 'Corporate DNS', 'parent_domain_sanitized',
               thehive=_row('Corporate domain', 'parent_domain_sanitized'), optional=True),
        _field('cname_target', 'CNAME Target', 'cname_target_sanitized',
               thehive=_row('CNAME target', 'cname_target_sanitized'), optional=True),
        _field('provider', 'Provider', 'provider', thehive=_row('Provider', 'provider'), optional=True),
        Field('certificate', 'Certificate', thehive=_row('Certificate', 'certificate_summary'), optional=True),
        Field('analyst_note', 'Analyst note', thehive=_row('Analyst note', 'analyst_note'), optional=True),
        Field('created_by', 'Created by', thehive=_row('Created by', 'created_by'), required=True),
    ),
    layouts={
        **_room(_DANGLING_TITLE),
        'thehive': Layout(
            head=_th_head("Possible subdomain takeover",
                          "A monitored subdomain points to a resource that someone else may be able to claim."),
            tail=_TH_TAIL, title="{takeover_status} Subdomain Takeover - {subdomain_sanitized}"),
    },
    email=EmailSpec(
        '[ALERT #{alert.pk}] DNS Threats Monitored - Dangling Subdomain ({takeover_status})', samples.email_dns_finder_dangling),
    thehive_meta={'severity': 2, 'tlp': 2, 'pap': 2},
)

_NEW_CVE_TITLE = "🐞 {cve_id}{severity_suffix} detected"

CYBER_WATCH_NEW_CVE = NotificationType(
    id='cyber_watch_new_cve', label='New CVE', module='cyber_watch', url_suffix='#/cyber_watch',
    sample=samples.cyber_watch_new_cve,
    fields=(
        _field('cve_id', 'CVE ID', 'cve_id', thehive=_row('CVE ID', 'cve_id'), required=True, link=True),
        _field('severity', 'Severity', 'severity', thehive=_row('Severity', 'severity'), optional=True),
        _field('cvss_score', 'CVSS Score', 'cvss_score', thehive=_row('CVSS Score', 'cvss_score'), optional=True),
        _field('description', 'Description', 'description', thehive="\n### Description\n\n{description}\n\n",
               optional=True),
    ),
    layouts={
        **_room(_NEW_CVE_TITLE),
        'thehive': Layout(
            head=_table_head("New CVE Detected"), tail=_TH_TAIL,
            title="New CVE - {cve_id}{severity_part}{cvss_part}"),
    },
    email=EmailSpec('New CVE - {cve_id}{severity_suffix}', samples.email_cyber_watch),
    thehive_meta={'severity': 1, 'tlp': 1, 'pap': 1},
)

_CVE_HIT_TITLE = '🎯 Rule "{rule_name}" matched {cve_id}'

CYBER_WATCH_CVE_HIT = NotificationType(
    id='cyber_watch_cve_hit', label='CVE watch rule hit', module='cyber_watch', url_suffix='#/cyber_watch',
    sample=samples.cyber_watch_cve_hit,
    fields=(
        Field('rule_name', 'Rule', slack=_bullet('Rule', 'rule_name'), citadel=_item('Rule', 'rule_name'),
              thehive=_row('Rule', 'rule_name')),
        _field('cve_id', 'CVE ID', 'cve_id', thehive=_row('CVE ID', 'cve_id'), required=True, link=True),
        Field('keyword', 'Keyword', slack=_bullet('Keyword', 'keyword'), citadel=_item('Keyword', 'keyword'),
              thehive=_row('Matched Keyword', 'keyword')),
        _field('found_in', 'Found in', 'found_in', thehive=_row('Found in', 'found_in'), optional=True),
        _field('severity', 'Severity', 'severity', thehive=_row('Severity', 'severity'), optional=True),
        _field('cvss_score', 'CVSS Score', 'cvss_score', thehive=_row('CVSS Score', 'cvss_score'), optional=True),
        _field('kev', 'Exploited (CISA KEV)', 'kev', thehive=_row('Exploited (CISA KEV)', 'kev'), optional=True),
        _field('epss', 'EPSS', 'epss', thehive=_row('EPSS', 'epss'), optional=True),
        _field('products', 'Products', 'products', thehive=_row('Products', 'products'), optional=True),
    ),
    layouts={
        **_room(_CVE_HIT_TITLE),
        'thehive': Layout(
            head=_table_head("CVE Watch Rule Triggered"), tail=_TH_TAIL,
            title="CVE Rule Hit - {rule_name} matched {cve_id}{severity_bracket}"),
    },
    email=EmailSpec('Rule Hit - {rule_name} matched {cve_id}{severity_bracket}', samples.email_cyber_watch),
    thehive_meta={'severity': 2, 'tlp': 2, 'pap': 2},
)

_EXPLOITED_TITLE = "💥 {cve_id} is exploited in the wild"

CYBER_WATCH_CVE_EXPLOITED = NotificationType(
    id='cyber_watch_cve_exploited', label='CVE exploited in the wild', module='cyber_watch', url_suffix='#/cyber_watch',
    sample=samples.cyber_watch_cve_exploited,
    fields=(
        _field('cve_id', 'CVE ID', 'cve_id', thehive=_row('CVE ID', 'cve_id'), required=True, link=True),
        _field('severity', 'Severity', 'severity', thehive=_row('Severity', 'severity'), optional=True),
        _field('cvss_score', 'CVSS Score', 'cvss_score', thehive=_row('CVSS Score', 'cvss_score'), optional=True),
        _field('epss', 'EPSS', 'epss', thehive=_row('EPSS', 'epss'), optional=True),
        _field('fix_by', 'Fix by', 'fix_by', thehive=_row('Fix by', 'fix_by'), optional=True),
        _field('ransomware', 'Ransomware', 'ransomware', thehive=_row('Ransomware', 'ransomware'), optional=True),
        _field('description', 'Description', 'description', thehive="\n### Description\n\n{description}\n\n", optional=True),
    ),
    layouts={
        **_room(_EXPLOITED_TITLE),
        'thehive': Layout(
            head=_table_head("CVE Exploited in the Wild"), tail=_TH_TAIL,
            title="Exploited CVE - {cve_id}{severity_part}{cvss_part}"),
    },
    email=EmailSpec('Exploited CVE - {cve_id}{severity_suffix}', samples.email_cyber_watch),
    thehive_meta={'severity': 3, 'tlp': 2, 'pap': 2},
)

_NEW_VICTIM_TITLE = "🏴‍☠️ New ransomware victim {victim_name} ({group_name})"

CYBER_WATCH_NEW_VICTIM = NotificationType(
    id='cyber_watch_new_victim', label='New ransomware victim', module='cyber_watch', url_suffix='#/cyber_watch',
    sample=samples.cyber_watch_new_victim,
    fields=(
        _field('victim_name', 'Victim', 'victim_name', thehive=_row('Victim', 'victim_name'), required=True, link=True),
        _field('group_name', 'Group', 'group_name', thehive=_row('Group', 'group_name'), optional=True),
        _field('country', 'Country', 'country', thehive=_row('Country', 'country'), optional=True),
        _field('sector', 'Sector', 'sector', thehive=_row('Sector', 'sector'), optional=True),
    ),
    layouts={
        **_room(_NEW_VICTIM_TITLE),
        'thehive': Layout(
            head=_table_head("New Ransomware Victim Detected"), tail=_TH_TAIL,
            title="New Ransomware Victim - {victim_name} | {group_name} | {sector}"),
    },
    email=EmailSpec('New Ransomware Victim - {victim_name} | {group_name}', samples.email_cyber_watch),
    thehive_meta={'severity': 1, 'tlp': 1, 'pap': 1},
)

_VICTIM_HIT_TITLE = '🎯 Rule "{rule_name}" matched {victim_name}'

CYBER_WATCH_VICTIM_HIT = NotificationType(
    id='cyber_watch_victim_hit', label='Ransomware victim watch rule hit', module='cyber_watch',
    url_suffix='#/cyber_watch', sample=samples.cyber_watch_victim_hit,
    fields=(
        Field('rule_name', 'Rule', slack=_bullet('Rule', 'rule_name'), citadel=_item('Rule', 'rule_name'),
              thehive=_row('Rule triggered', 'rule_name')),
        _field('victim_name', 'Victim', 'victim_name', thehive=_row('Victim', 'victim_name'), required=True, link=True),
        _field('group_name', 'Group', 'group_name', thehive=_row('Group', 'group_name'), optional=True),
        _field('sector', 'Sector', 'sector', thehive=_row('Sector', 'sector'), optional=True),
        _field('country', 'Country', 'country', thehive=_row('Country', 'country'), optional=True),
        Field('keyword', 'Matched keyword', slack=_bullet('Matched Keyword', 'keyword'),
              citadel=_item('Matched Keyword', 'keyword'), thehive=_row('Matched keyword', 'keyword')),
        _field('found_in', 'Found in', 'found_in', thehive=_row('Found in', 'found_in'), optional=True),
    ),
    layouts={
        **_room(_VICTIM_HIT_TITLE),
        'thehive': Layout(
            head=_table_head("Ransomware Victim Watch Rule Triggered"), tail=_TH_TAIL,
            title="Victim Rule Hit - {rule_name} matched {victim_name} ({group_name})"),
    },
    email=EmailSpec('Rule Hit - {rule_name} matched {victim_name} ({group_name})', samples.email_cyber_watch),
    thehive_meta={'severity': 2, 'tlp': 2, 'pap': 2},
)

_UDRP_TITLE = "⚖️ UDRP decision for {domain_name_sanitized}"

UDRP_DECISION = NotificationType(
    id='udrp_decision', label='UDRP decision', module='website_monitoring', url_suffix='#/website_monitoring/',
    sample=samples.udrp_decision,
    fields=(
        _field('domain', 'Domain', 'domain_name_sanitized', required=True, link=True),
        _field('decision', 'Decision', 'decision_label'),
        # The registry search does not give the date of the decision: it is the day Watcher saw it
        _field('date', 'Checked on', 'date'),
        _field('ticket', 'Ticket', 'ticket'),
        Field('source', 'Source', slack="• *Source:* udrpsearch.com\n", citadel="<strong>Source</strong>: udrpsearch.com<br>"),
    ),
    layouts={
        **_room(_UDRP_TITLE),
    },
    email=EmailSpec('[UDRP DECISION] {domain_name_sanitized}', samples.email_udrp_decision),
    ticket_aware=True,
)

_PAGE_TITLE = "📄 Page changed: {page_name}"

PAGE_CHANGE = NotificationType(
    id='page_change', label='Monitored page change', module='website_monitoring', url_suffix='#/website_monitoring/',
    sample=samples.page_change,
    fields=(
        _field('page', 'Page', 'page_name', required=True, link=True),
        _field('url', 'URL', 'page_url'),
        _field('change', 'Change', 'change_percent'),
        # Removed lines, then added ones, in a code block
        Field('diff', 'Changes', slack='*Changes:*' + NL_ + '```' + NL_ + '{diff_text}' + NL_ + '```' + NL_,
              citadel='<strong>Changes</strong>:<pre><code class="language-diff">{diff_text}</code></pre>', optional=True),
    ),
    layouts={
        **_room(_PAGE_TITLE),
    },
    email=EmailSpec('[PAGE CHANGE] {page_name}', samples.email_page_change),
)

_RULE_TITLE = '🧩 Rule "{rule_name}" matched an article'

ARTICLE_RULE_HIT = NotificationType(
    id='article_rule_hit', label='Keyword rule match', module='threats_watcher', url_suffix='#/',
    sample=samples.article_rule_hit,
    fields=(
        _field('rule', 'Rule', 'rule_name', required=True, link=True),
        _field('article', 'Article', 'article_title'),
        _field('url', 'URL', 'article_url'),
        _field('words', 'Words found', 'matched_words'),
    ),
    layouts={
        **_room(_RULE_TITLE),
    },
    # The address of an article comes from a feed
    defang=('article_url',),
    email=EmailSpec('[KEYWORD RULE] {rule_name}', samples.email_article_rule_hit),
)

_EXPIRING_TITLE = "⏳ {domain_name_sanitized} expires {days_text}"

LEGITIMATE_DOMAIN_EXPIRING = NotificationType(
    id='legitimate_domain_expiring', label='Legitimate domain close to expiry', module='legitimate_domains',
    url_suffix='#/legitimate_domains',
    sample=samples.legitimate_domain_expiring,
    fields=(
        _field('domain', 'Domain', 'domain_name_sanitized', required=True, link=True),
        _field('expiry', 'Expires on', 'expiry'),
        _field('days', 'Days left', 'days_left'),
        _field('checked', 'Checked with the registry', 'checked'),
    ),
    layouts={
        **_room(_EXPIRING_TITLE),
    },
    email=EmailSpec('[DOMAIN EXPIRY] {domain_name_sanitized} expires {days_text}', samples.email_legitimate_domain_expiring),
)

_EXPIRING_GROUP_TITLE = "⏳ {domains_number} legitimate domains expire soon"

LEGITIMATE_DOMAIN_EXPIRING_GROUP = NotificationType(
    id='legitimate_domain_expiring_group', label='Legitimate domains close to expiry, grouped',
    module='legitimate_domains', url_suffix='#/legitimate_domains',
    sample=samples.legitimate_domain_expiring_group,
    layouts={
        'slack': Layout(head="*{title_line}*\n{items_list}\n", headline=_EXPIRING_GROUP_TITLE),
        'citadel': Layout(head="<h4>{title_line}</h4><p>{items_list}</p>", headline=_EXPIRING_GROUP_TITLE),
    },
    email=EmailSpec('[DOMAIN EXPIRY] {domains_number} legitimate domains expire soon',
                    samples.email_legitimate_domain_expiring_group),
    # A burst of the individual notification goes out as this one: it is on or off like it
    follows='legitimate_domain_expiring',
)

_REGRESSION_TITLE = "⏪ {domain_name_sanitized} now expires earlier"

LEGITIMATE_DOMAIN_EXPIRY_REGRESSION = NotificationType(
    id='legitimate_domain_expiry_regression', label='Legitimate domain expiry date moved earlier',
    module='legitimate_domains', url_suffix='#/legitimate_domains',
    sample=samples.legitimate_domain_expiry_regression,
    fields=(
        _field('domain', 'Domain', 'domain_name_sanitized', required=True, link=True),
        _field('old', 'Previous date', 'old_expiry'),
        _field('new', 'New date', 'new_expiry'),
        _field('status', 'Now', 'status_text'),
    ),
    layouts={
        **_room(_REGRESSION_TITLE),
    },
    email=EmailSpec('[DOMAIN EXPIRY] {domain_name_sanitized}: earlier expiry date', samples.email_legitimate_domain_expiry_regression),
)

_EXPIRED_TITLE = "⛔ {domain_name_sanitized}: {headline}"

LEGITIMATE_DOMAIN_EXPIRED = NotificationType(
    id='legitimate_domain_expired', label='Legitimate domain expired', module='legitimate_domains',
    url_suffix='#/legitimate_domains',
    sample=samples.legitimate_domain_expired,
    fields=(
        _field('domain', 'Domain', 'domain_name_sanitized', thehive=_row('Domain', 'domain_name_sanitized'), required=True,
               link=True),
        _field('headline', 'Status', 'headline', thehive=_row('Status', 'headline'), required=True),
        _field('expiry', 'Expiry date', 'expiry', thehive=_row('Expiry date', 'expiry')),
        _field('days', 'Days since expiry', 'days_since', thehive=_row('Days since expiry', 'days_since')),
        _field('rdap_status', 'RDAP status', 'rdap_status', thehive=_row('RDAP status', 'rdap_status'), optional=True),
        _field('registrar', 'Registrar', 'registrar', thehive=_row('Registrar', 'registrar'), optional=True),
        _field('source', 'Date source', 'source', thehive=_row('Date source', 'source')),
        _field('checked', 'Checked with the registry', 'checked', thehive=_row('Checked with the registry', 'checked')),
        Field('created_by', 'Created by', thehive=_row('Created by', 'created_by'), required=True),
    ),
    layouts={
        **_room(_EXPIRED_TITLE),
        'thehive': Layout(
            head=_th_head("Legitimate domain expired", "The expiry date of a company domain has passed. What the registry says now:"),
            tail=_TH_TAIL, title="Legitimate domain: {headline} - {domain_name_sanitized}"),
    },
    email=EmailSpec('[DOMAIN EXPIRED] {domain_name_sanitized}: {headline}', samples.email_legitimate_domain_expired),
    thehive_meta={'severity': 2, 'tlp': 2, 'pap': 2},
)

_SITE_EXPIRING_TITLE = "⏳ {domain_name_sanitized} expires {days_text}"
_SITE_EXPIRING_INTRO = "It may become available once it lapses: decide whether to register it."

SITE_DOMAIN_EXPIRING = NotificationType(
    id='site_domain_expiring', label='Monitored website close to expiry', module='website_monitoring',
    url_suffix='#/website_monitoring/',
    sample=samples.site_domain_expiring,
    fields=(
        _field('domain', 'Domain', 'domain_name_sanitized', required=True, link=True),
        _field('legitimacy', 'Legitimacy', 'legitimacy_label'),
        _field('expiry', 'Expires on', 'expiry'),
        _field('days', 'Days left', 'days_left'),
        _field('registrar', 'Registrar', 'registrar', optional=True),
        _field('actions', 'Actions in progress', 'actions', optional=True),
        _field('ticket', 'Ticket', 'ticket', optional=True),
        _field('checked', 'Checked with the registry', 'checked'),
    ),
    layouts={
        **_room(_SITE_EXPIRING_TITLE, _SITE_EXPIRING_INTRO),
    },
    email=EmailSpec('[SITE EXPIRY] {domain_name_sanitized} expires {days_text}', samples.email_site_domain_expiring),
    ticket_aware=True,
)

_SITE_AVAILABLE_TITLE = "🔓 {domain_name_sanitized} is no longer registered"
_SITE_AVAILABLE_INTRO = "Register it now if you want to keep it out of an attacker's hands."

SITE_DOMAIN_AVAILABLE = NotificationType(
    id='site_domain_available', label='Monitored website domain now available', module='website_monitoring',
    url_suffix='#/website_monitoring/',
    sample=samples.site_domain_available,
    fields=(
        _field('domain', 'Domain', 'domain_name_sanitized', required=True, link=True),
        _field('legitimacy', 'Legitimacy', 'legitimacy_label'),
        _field('registrar', 'Last registrar', 'registrar', optional=True),
        _field('expiry', 'Last expiry date', 'expiry', optional=True),
        _field('actions', 'Actions in progress', 'actions', optional=True),
        _field('ticket', 'Ticket', 'ticket', optional=True),
        _field('checked', 'Checked with the registry', 'checked'),
    ),
    layouts={
        **_room(_SITE_AVAILABLE_TITLE, _SITE_AVAILABLE_INTRO),
    },
    email=EmailSpec('[SITE AVAILABLE] {domain_name_sanitized} is no longer registered', samples.email_site_domain_available),
    ticket_aware=True,
)

WATCHER_HEALTH = NotificationType(
    id='watcher_health', label='Watcher health problem', module='watcher', url_suffix='#/connectors?tab=jobs',
    sample=samples.watcher_health,
    layouts={
        'slack': Layout(head="*{title_line}*\n{health_text}\n", tail="[[Scheduled jobs]]\n", headline="🩺 {headline}"),
        'citadel': Layout(head="<h4>{title_line}</h4><p>{health_text}</p>", tail="<p>[[Scheduled jobs]]</p>", headline="🩺 {headline}"),
    },
    email=EmailSpec('[WATCHER HEALTH] {headline}', samples.email_watcher_health),
)

register(
    WATCHER_HEALTH, SITE_DOMAIN_AVAILABLE, SITE_DOMAIN_EXPIRING,
    LEGITIMATE_DOMAIN_EXPIRING, LEGITIMATE_DOMAIN_EXPIRING_GROUP, LEGITIMATE_DOMAIN_EXPIRY_REGRESSION, LEGITIMATE_DOMAIN_EXPIRED,
    THREATS_WATCHER, THREATS_WATCHER_WEEKLY, THREATS_WATCHER_BREAKING,
    DATA_LEAK, DATA_LEAK_GROUP, WEBSITE_MONITORING,
    DNS_FINDER, DNS_FINDER_GROUP, DNS_FINDER_DANGLING, DNS_FINDER_CERT_TRANSPARENCY,
    CYBER_WATCH_NEW_CVE, CYBER_WATCH_CVE_HIT, CYBER_WATCH_CVE_EXPLOITED, CYBER_WATCH_NEW_VICTIM, CYBER_WATCH_VICTIM_HIT,
    UDRP_DECISION, PAGE_CHANGE, ARTICLE_RULE_HIT,
)
