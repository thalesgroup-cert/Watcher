import html

from .base import Raw, render_email


def _list(items):
    return Raw('<br>'.join(
        f"<strong>{html.escape(i['title'])}</strong>" + (f": {html.escape(i['detail'])}" if i['detail'] else '') for i in items))


def get_health_template(ctx, link_url=None):
    """Email about Watcher's own health: what is new, still open and recovered."""
    rows = [('New', _list(ctx['new']) if ctx['new'] else None),
            ('Still open', _list(ctx['still']) if ctx['still'] else None),
            ('Recovered', _list(ctx['recovered']) if ctx['recovered'] else None)]
    return render_email(
        title="Watcher health",
        intro="Watcher found something wrong with itself. Check the Scheduled jobs and the connectors.",
        rows=[row for row in rows if row[1]],
        link=link_url or ctx.get('object_url') or ctx.get('details_url'),
    )
