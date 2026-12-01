"""Waits for the local AI to be ready, then writes again what was written without AI."""
import logging
import sys
import threading
import time

from django.db import close_old_connections

logger = logging.getLogger('watcher.threats_watcher')

FIRST_DELAY = 15  # seconds; doubled at each try
MAX_DELAY = 600
WORDS_WITHOUT_SUMMARY = 5

_started = False


def watch_local_ai():
    """One thread per process, never under the tests."""
    global _started
    if _started or 'test' in sys.argv:
        return
    _started = True
    threading.Thread(target=_run, name='local-ai-watch', daemon=True).start()


def _run():
    delay = FIRST_DELAY
    while True:
        time.sleep(delay)
        delay = min(delay * 2, MAX_DELAY)
        try:
            close_old_connections()
            if check_local_ai():
                write_again_without_ai()
                return
        except Exception:
            logger.exception("The follow-up of the local AI failed")


def check_local_ai():
    """Whether the model answers; the result shows on the Connectors page."""
    from connectors.contrib.local_llm.connector import probe
    from connectors.core import get_config_value, is_paused, record_health_check
    if is_paused('local_llm'):
        return False
    ready, message = probe(get_config_value('local_llm', 'LOCAL_LLM_URL'))
    record_health_check('local_llm', ready, message)
    return ready


def write_again_without_ai():
    """Writes again the weekly report and the breaking news made from the template, and a few words with no summary."""
    from threats_watcher.models import Summary, TrendyWord
    from threats_watcher.summary_manager import (
        TEMPLATE_MODEL, generate_breaking_news, generate_trendy_word_summary, generate_weekly_summary,
    )
    logger.info("The local AI is ready: the summaries written without AI are written again")
    weekly = Summary.objects.filter(type='weekly_summary').order_by('-created_at').first()
    if weekly is None or weekly.ai_model == TEMPLATE_MODEL:
        generate_weekly_summary(notify=False)
    breaking = Summary.objects.filter(type='breaking_news', ai_model=TEMPLATE_MODEL).order_by('-created_at').first()
    word = TrendyWord.objects.filter(name=breaking.keywords).first() if breaking else None
    if word:
        generate_breaking_news(word, notify=False)
    have = set(Summary.objects.filter(type='trendy_word_summary').values_list('keywords', flat=True))
    written = 0
    for word in TrendyWord.objects.order_by('-occurrences')[:30]:
        if word.name not in have and written < WORDS_WITHOUT_SUMMARY:
            generate_trendy_word_summary(word.id)
            written += 1
