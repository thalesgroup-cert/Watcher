# coding=utf-8
import logging
import re
import time
from .models import Keyword, Alert, PasteId, Subscriber
import requests
from django.db import close_old_connections
from django.utils import timezone
from datetime import timedelta
from apscheduler.schedulers.background import BackgroundScheduler
import tzlocal
from connectors.core import get_searxng_config, is_paused
from django.db.models.functions import Length
from common.core import send_app_specific_notifications
from common.core import send_app_specific_notifications_group
from common.core import send_only_thehive_notifications
from common.utils import job_log

# Configure logger
logger = logging.getLogger('watcher.data_leak')


SEARX_TIMEOUT = (5, 60)
PASTEBIN_TIMEOUT = (5, 30)
CYCLE_SECONDS = 300  # main_data_leak runs every 5 minutes (start_scheduler)


class SearxError(Exception):
    """SearxNG could not answer a query: unreachable, refused, or not valid JSON."""

def start_scheduler():
    """
    Launch multiple planning tasks in background:

        - Fire main every 5 minutes from Monday to Sunday
        - Fire cleanup every 2 hours
    """
    scheduler = BackgroundScheduler(timezone=str(tzlocal.get_localzone()))
    # Tells the Scheduled jobs page when each job runs next
    from common.utils.job_log import register_scheduler
    register_scheduler(scheduler)

    # One run at a time: with ~400 keywords a run can last longer than 5 minutes, and a second run started on top of it
    # would query the same keywords and create the same alerts twice. The slot missed meanwhile is skipped.
    scheduler.add_job(main_data_leak, 'cron', day_of_week='mon-sun', minute='2-59/5', id='week_job', max_instances=1,
                      coalesce=True, replace_existing=True)
    scheduler.add_job(cleanup, 'cron', day_of_week='mon-sun', hour='*/2', id='clean', replace_existing=True)
    scheduler.start()


def cleanup():
    """
    Remove 2 hours old, useless, pasteIDs.
    """
    close_old_connections()
    logger.info("CRON TASK : Remove 2 hours old pasteIDs.")
    count = 0

    paste_ids = PasteId.objects.all()
    for paste_id in paste_ids:
        # A paste stay approximately 20-25 minutes in the same API 250 pastes request, if the paste is 2 hours old,
        # we can delete it.
        if (timezone.now() - paste_id.created_at) >= timedelta(hours=2):
            count += 1
            paste_id.delete()
    logger.info(f"Deleted {count} useless pasties ID.")


@job_log.logged_job("Fetch searx & pastebin", logger)
def main_data_leak():
    """Read the keywords and search each of them (the job of the module)."""
    if is_paused('searxng'):
        logger.info("The searxng connector is paused: nothing to do.")
        return
    close_old_connections()
    logger.info("CRON TASK : Fetch searx & pastebin")
    started = time.monotonic()
    # read in our list of keywords
    keywords = Keyword.objects.all().order_by(Length('name').desc())

    check_keywords(keywords)

    # The keywords are searched one after the other, so a slow SearxNG stretches the run. Past the cycle, the slots it
    # covered are skipped (see start_scheduler): say it, since nothing else does.
    elapsed = time.monotonic() - started
    if elapsed > CYCLE_SECONDS:
        job_log.job_count('overran')
        logger.warning(f"The run took {elapsed:.0f}s, longer than its {CYCLE_SECONDS}s cycle: the slots it covered were skipped, "
                       f"so each keyword is searched less often. SearxNG is probably slow to answer.")


def check_urls(keyword, urls):
    """
    Check if the URL is new.

    :param keyword: Keyword stored in database.
    :param urls: Fresh searx urls.
    :return: Urls not already in alert database column.
    :rtype: list
    """
    # Ask the database about these urls only: reading every stored alert for each of the ~400 keywords made the run slower
    # as the alerts piled up
    stored_urls = set(Alert.objects.filter(url__in=urls).values_list('url', flat=True))
    new_urls = [url for url in urls if url not in stored_urls]
    for url in new_urls:
        logger.info(f"New URL for {keyword} discovered: {url}")

    return new_urls


def check_searx(keyword):
    """
    Pull Searx instance for keyword.

    :param keyword: Keyword stored in database.
    :return: Matched urls.
    :rtype: list
    :raises SearxError: SearxNG could not answer; check_keywords reports it once per run.
    """
    hits = []
    urls = []

    # For non-regex keywords, use double quotes for exact match
    # For regex keywords or keywords with special characters, don't add quotes
    if keyword.is_regex:
        search_term = str(keyword.name)
    else:
        # Don't add quotes if the keyword contains special characters like %40
        # GitHub API and other search engines handle these natively
        search_term = str(keyword.name)
        # Only add quotes for simple keywords without special characters
        if not any(char in search_term for char in ['%', '@', '&', '+', '=']):
            search_term = '"' + search_term + '"'
    
    params = {'q': search_term, 'engines': 'gitlab,github,bitbucket,apkmirror,gentoo,npm,stackoverflow',
              'format': 'json'}

    logger.debug(f"Querying Searx for: {search_term}")

    # send the request off to searx
    try:
        response = requests.get(get_searxng_config()['url'], params=params, timeout=SEARX_TIMEOUT)
    except requests.exceptions.ProxyError as e:
        detail = re.search(r'(\d{3}\s+\w[\w ]*)', str(e))
        code_str = f" [{detail.group(1).strip()}]" if detail else ""
        raise SearxError(f"SearxNG unreachable through proxy{code_str}") from e
    except requests.exceptions.ConnectionError as e:
        raise SearxError("SearxNG connection failed") from e
    except requests.exceptions.Timeout as e:
        raise SearxError("SearxNG request timed out") from e
    except requests.exceptions.RequestException as e:
        raise SearxError(f"SearxNG request error: {type(e).__name__}") from e

    if response.status_code != 200:
        hint = ""
        if response.status_code == 403:
            hint = " - the JSON format is refused: list 'json' under search.formats in SearxNG's settings.yml"
        raise SearxError(f"SearxNG answered HTTP {response.status_code}{hint}")

    try:
        results = response.json()
    except ValueError as e:
        raise SearxError(f"SearxNG did not answer JSON ({e})") from e
    if not isinstance(results, dict) or 'results' not in results:
        raise SearxError("SearxNG answer has no 'results' field")

    # if we have results we want to check them against our stored URLs
    if len(results['results']):

        for result in results['results']:

            if result['url'] not in urls:
                urls.append(result['url'])

        hits = check_urls(keyword, urls)

    return hits


PASTEBIN_WARNING_EVERY = 6 * 3600  # seconds between two warnings that the Pastebin API cannot be read
_pastebin_warned_at = None


def _pastebin_unavailable(reason):
    """
    Pastebin refuses the API without a Pro account whose IP is whitelisted: it answers the same at every run, so the warning
    is written once every six hours instead of every five minutes (288 times a day for something that does not change).
    Each run still counts it (`pastebin_unavailable`, in the end line of the job), and says so at DEBUG.
    """
    global _pastebin_warned_at
    job_log.job_count('pastebin_unavailable')
    now = time.monotonic()
    if _pastebin_warned_at is None or now - _pastebin_warned_at >= PASTEBIN_WARNING_EVERY:
        _pastebin_warned_at = now
        logger.warning(f"Cannot Pull https://scrape.pastebin.com API. {reason} (said once every {PASTEBIN_WARNING_EVERY // 3600} hours)")
    else:
        logger.debug(f"Cannot Pull https://scrape.pastebin.com API. {reason}")


def check_pastebin(keywords):
    """
    Check Pastebin for keyword list.

    :param keywords: Keywords stored in database.
    :return: Matched urls & Corresponding keyword.
    :rtype: dictionary
    """
    global paste_content_hits
    paste_content_hits = {}
    new_ids = []
    pastebin_ids = list()
    paste_hits = {}

    # Fetch the Pastebin API
    try:
        response = requests.get("https://scrape.pastebin.com/api_scraping.php?limit=250", timeout=PASTEBIN_TIMEOUT)
    except requests.exceptions.RequestException as e:
        logger.error(str(e))
        return paste_hits

    if len(response.text) > 0:
        # Check if it is a json, cannot check 'application/json' in  content-type because it is always the same...
        if response.text[0] == "[":
            # parse the JSON
            result = response.json()

            # load up our list of stored paste ID's and only check the new ones
            pastebin = PasteId.objects.all()
            for paste in pastebin:
                pastebin_ids.append(paste.paste_id)

            for paste in result:

                if paste['key'] not in pastebin_ids:

                    new_ids.append(paste['key'])

                    # this is a new paste so send a secondary request to retrieve
                    # it and then check it for our keywords
                    try:
                        headers = {
                            'Referer': 'https://scrape.pastebin.com',
                            'User-Agent': 'Chrome/75.0.3770.142'
                        }

                        paste_response = requests.get(paste['scrape_url'], headers=headers, timeout=PASTEBIN_TIMEOUT)
                        paste_body_lower = paste_response.content.lower()

                        keyword_hits = []

                        for keyword in keywords:
                            if keyword.is_regex:
                                # Use regex pattern matching
                                try:
                                    pattern = re.compile(str(keyword.name).encode('utf8'), re.IGNORECASE)
                                    if pattern.search(paste_body_lower):
                                        keyword_hits.append(keyword)
                                except re.error as e:
                                    logger.error(f"Invalid regex pattern for keyword '{keyword.name}': {str(e)}")
                            else:
                                # Use exact string matching (case insensitive)
                                if bytes(str(keyword).lower(), 'utf8') in paste_body_lower:
                                    keyword_hits.append(keyword)

                        if len(keyword_hits):
                            # We stored the first matched keyword, others are pointless
                            paste_hits[paste['full_url']] = keyword_hits[0]
                            paste_content_hits[paste['full_url']] = str(paste_body_lower.decode("utf-8"))

                            logger.info(f"Hit on Pastebin for {str(keyword_hits)}: {paste['full_url']}")
                    except requests.exceptions.RequestException as e:
                        logger.error(str(e))

            # store the newly checked IDs
            for pastebin_id in new_ids:
                PasteId.objects.create(paste_id=pastebin_id)

            logger.info(f"Successfully processed {len(new_ids)} Pastebin posts.")
        else:
            _pastebin_unavailable("You need a Pastebin Pro Account. "
                                  "Please verify that the software IP is whitelisted: https://pastebin.com/doc_scraping_api")
    else:
        _pastebin_unavailable("API is in maintenance")

    return paste_hits


def check_keywords(keywords):
    """
    Check keywords in Searx Instance & Pastebin.

    :param keywords: Keywords stored in database.
    """
    # use the list of keywords and check each against searx
    failures = []
    for keyword in keywords:
        job_log.job_count('keywords')
        # query searx for the keyword
        try:
            results = check_searx(keyword)
        except SearxError as e:
            job_log.job_count('searx_failures')
            failures.append(str(e))
            continue

        if len(results):
            job_log.job_count('new_urls', len(results))
            created = []
            for result in results:
                logger.info(f"Create alert for: {keyword} url: {result}")
                alert = Alert.objects.create(keyword=Keyword.objects.get(name=keyword), url=result)
                created.append(alert)
                job_log.job_count('alerts')
                # limiting the number of specific email per alert
                if len(results) < 6:
                    send_data_leak_notifications(alert)
            # if there is too many alerts, we send a group email
            if len(results) >= 6:
                send_data_leak_notifications_group(keyword, len(results), created)

    if failures:
        logger.error(f"SearxNG failed for {len(failures)}/{len(keywords)} keywords: {failures[0]}")

    # now we check Pastebin for new pastes
    result = check_pastebin(keywords)

    if len(result.keys()):
        for url, keyword in result.items():
            logger.info(f"Create alert for: {keyword} url: {url}")
            job_log.job_count('pastebin_alerts')
            alert = Alert.objects.create(keyword=Keyword.objects.get(name=keyword), url=url,
                                         content=paste_content_hits[url])
            send_data_leak_notifications(alert)


def send_data_leak_notifications(alert):
    """
    Sends notifications to Slack, Citadel, TheHive or Email based on Data Leak.
    Slack, Citadel and TheHive follow the instance settings (Connectors > Notifications); the email goes to the
    subscribers who ticked E-mail.

    :param alert: Alert Object.
    """
    context_data = {
        'alert': alert
    }

    send_app_specific_notifications('data_leak', context_data, Subscriber.objects.all())


def send_data_leak_notifications_group(keyword, alerts_number, alerts):
    """
    Sends grouped notifications to Slack, Citadel, TheHive or Email based on data_leak_group.
    If the application is TheHive, individual notifications are sent for each alert.

    :param keyword: The keyword or term associated with the data leak.
    :param alerts_number: The total number of alerts in the group.
    :param alerts: The list of individual alerts to be processed and sent to TheHive.
    """
    subscribers = Subscriber.objects.all()

    context_data_group = {
        'keyword': keyword,
        'alerts_number': alerts_number,
        'alerts': alerts,
    }

    send_app_specific_notifications_group('data_leak_group', context_data_group, subscribers)

    for index, alert in enumerate(alerts):

        context_data_thehive = {
            'alert': alert,
        }

        send_only_thehive_notifications('data_leak', context_data_thehive, subscribers)
