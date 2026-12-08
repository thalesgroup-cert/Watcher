import requests
import logging
from connectors.core import get_thehive_config

# Configure logger
logger = logging.getLogger('watcher.common')


def search_thehive_for_ticket_id(watcher_id, thehive_url, api_key, item_type=None):
    """
    Search TheHive for an item (alert or case) based on customFields.<THE_HIVE_CUSTOM_FIELD>.

    :param watcher_id: The ID to search for.
    :param thehive_url: The URL of TheHive instance.
    :param api_key: The API key for authenticating with TheHive.
    :param item_type: The type of item to search for ("alert" or "case").
    :return: The type and the first result if found, else None, None.
    """
    headers = {'Content-Type': 'application/json', 'Authorization': f'Bearer {api_key}'}
    proxies = {"http": None, "https": None}
    custom_field = get_thehive_config()['custom_field']

    query = {
        "query": [
            {"_name": f"list{item_type.capitalize()}"},
            {"_name": "filter", "_and": [
                {"_field": f"customFields.{custom_field}.string", "_value": watcher_id}
            ]}
        ]
    } if item_type else None

    if not query:
        return None, None

    url = f"{thehive_url}/api/v1/query"
    try:
        response = requests.post(url, headers=headers, json=query, verify=get_thehive_config()['verify_ssl'], proxies=proxies)
        response.raise_for_status()
        results = response.json()

        if results:
            return item_type, results[0]
    except requests.exceptions.RequestException as e:
        logger.error(f"Error searching for {item_type} with {custom_field} {watcher_id}: {e}")
    
    return None, None


def search_thehive_for_observable(observable_value, thehive_url, api_key):
    """
    Search for the most recent case for the observable, then the most recent alert if no case is found.
    Returns (type, object) or (None, None) if nothing is found.
    """
    import requests

    headers = {'Content-Type': 'application/json', 'Authorization': f'Bearer {api_key}'}
    proxies = {"http": None, "https": None}

    query = {
        "query": [
            { "_name": "listObservable" },
            { "_name": "filter", "_eq": { "_field": "data", "_value": observable_value } },
            { "_name": "sort", "_fields": [ { "_createdAt": "desc" } ] },
            { "_name": "page", "extraData": [ "links" ], "from": 0, "to": 10 }
        ]
    }
    url = f"{thehive_url}/api/v1/query"

    try:
        response = requests.post(url, headers=headers, json=query, verify=get_thehive_config()['verify_ssl'], proxies=proxies)
        response.raise_for_status()
        results = response.json()

        cases, alerts = [], []
        for result in results:
            if "extraData" in result and "links" in result["extraData"]:
                if "case" in result["extraData"]["links"]:
                    case_info = result["extraData"]["links"]["case"]
                    cases.append({
                        'id': case_info["_id"],
                        'created_at': case_info.get("_createdAt", 0)
                    })
                elif "alert" in result["extraData"]["links"]:
                    alert_info = result["extraData"]["links"]["alert"]
                    alerts.append({
                        'id': alert_info["_id"],
                        'created_at': alert_info.get("_createdAt", 0)
                    })

        # Priority: case first, then alert
        if cases:
            cases.sort(key=lambda x: x['created_at'], reverse=True)
            case_id = cases[0]['id']
            case_url = f"{thehive_url}/api/v1/case/{case_id}"
            case_resp = requests.get(case_url, headers=headers, verify=get_thehive_config()['verify_ssl'], proxies=proxies)
            case_resp.raise_for_status()
            return "case", case_resp.json()

        if alerts:
            alerts.sort(key=lambda x: x['created_at'], reverse=True)
            alert_id = alerts[0]['id']
            alert_url = f"{thehive_url}/api/v1/alert/{alert_id}"
            alert_resp = requests.get(alert_url, headers=headers, verify=get_thehive_config()['verify_ssl'], proxies=proxies)
            alert_resp.raise_for_status()
            return "alert", alert_resp.json()

    except requests.exceptions.RequestException as e:
        logger.error(f"Error searching with observable '{observable_value}': {e}")
        if hasattr(e, 'response') and e.response is not None:
            logger.error(f"Error response text: {e.response.text}")

    return None, None


def add_observables_to_item(item_type, item_id, observables_data, thehive_url, api_key):
    """
    Add observables to an existing item (alert or case) in TheHive.

    :param item_type: The type of item ("alert" or "case").
    :param item_id: The ID of the item to add observables to.
    :param observables_data: A list of observables to add.
    :param thehive_url: The URL of TheHive instance.
    :param api_key: The API key for authenticating with TheHive.
    :return: None
    """
    url = f"{thehive_url}/api/v1/{item_type}/{item_id}/observable"
    headers = {'Content-Type': 'application/json', 'Authorization': f'Bearer {api_key}'}
    proxies = {"http": None, "https": None}
    
    added_observables = [] 

    for observable in observables_data:
        try:
            response = requests.post(url, headers=headers, json=observable, verify=get_thehive_config()['verify_ssl'], proxies=proxies)
            response.raise_for_status()
            added_observables.append(observable['data'])
        except requests.exceptions.RequestException as e:
            logger.error(f"Error while adding observable {observable['data']}: {e}")


def add_comment_to_item(item_type, item_id, comment, thehive_url, api_key):
    """
    Add a comment to an existing item (alert or case) in TheHive.

    :param item_type: The type of item ("alert" or "case").
    :param item_id: The ID of the item to add a comment to.
    :param comment: The comment to add to the item.
    :param thehive_url: The URL of TheHive instance.
    :param api_key: The API key for authenticating with TheHive.
    :return: True when TheHive accepted the comment, False otherwise.
    """
    url = f"{thehive_url}/api/v1/{item_type}/{item_id}/comment"
    headers = {'Content-Type': 'application/json', 'Authorization': f'Bearer {api_key}'}
    proxies = {"http": None, "https": None}
    data = {"message": comment}

    try:
        response = requests.post(url, headers=headers, json=data, verify=get_thehive_config()['verify_ssl'], proxies=proxies)
        response.raise_for_status()
        return True
    except requests.exceptions.RequestException as e:
        logger.error(f"Error while adding comment: {e}")
        return False


def has_thehive_case(ticket_id):
    """
    True when TheHive has a case for this ticket, whatever its status. False when there is no ticket, TheHive is not
    configured or paused, or the search fails: the caller then notifies as if there were no case.

    :param ticket_id: The ticket of the monitored website (TheHive custom field).
    :return: True when a case exists.
    :rtype: bool
    """
    if not ticket_id:
        return False
    try:
        from connectors.core import is_paused
        cfg = get_thehive_config()
        if not cfg.get('url') or not cfg.get('key') or is_paused('thehive'):
            return False
        _type, case = search_thehive_for_ticket_id(ticket_id, cfg['url'], cfg['key'], item_type="case")
        return bool(case)
    except Exception as exc:
        logger.warning(f"Could not look for a TheHive case for ticket {ticket_id}: {exc}")
        return False


CASE_SKIPPED = 'skipped: TheHive case exists'


class CaseGate:
    """
    Whether the Slack/Citadel message of one notification stays out of the room because a TheHive case exists for the
    website's ticket and the channel has "Notify even when a TheHive case exists" unticked. TheHive is asked at most
    once per notification, and only when a channel needs the answer.

    :param type_id: The notification type.
    :param ticket_id: The website's ticket, or a function that returns it (looked up only when needed).
    """

    def __init__(self, type_id, ticket_id):
        self.type_id = type_id
        self._ticket_id = ticket_id
        self._case = None

    def skips(self, channel):
        """
        :param channel: 'slack' or 'citadel' (any other channel is never skipped).
        :return: True when the message must not go to the room.
        """
        from connectors.notifications import notify_if_ticket
        if notify_if_ticket(self.type_id, channel):
            return False
        if self._case is None:
            ticket_id = self._ticket_id() if callable(self._ticket_id) else self._ticket_id
            self._case = has_thehive_case(ticket_id)
        return self._case


def create_observables(observables, parent_domain=None, subdomain=None, tlp=1, pap=1):
    """
    Format observables for TheHive API with automatic parent_domain and subdomain tags.

    :param observables: A list of raw observables.
    :param parent_domain: The parent domain to add as tag to all observables.
    :param subdomain: The subdomain to add as tag to all observables.
    :return: A list of formatted observables ready for TheHive.
    :rtype: list
    """

    observables_data = []
    for obs in observables:
        observable_data = {
            "dataType": obs['dataType'],
            "data": obs['data'],
            # What Watcher knows about it, in a sentence an analyst reads in the list of observables
            "message": obs.get('message') or '',
            # Only what Watcher flags as suspicious is an indicator; the rest is context
            "ioc": bool(obs.get('ioc', False)),
            # Watcher detects from outside: nothing was seen in the organisation's own systems
            "sighted": False,
            "tlp": tlp,
            "pap": pap
        }

        if 'tags' in obs:
            observable_data['tags'] = obs['tags']

        observables_data.append(observable_data)
    
    return observables_data


def update_existing_alert_case(item_type, existing_item, observables, comment, thehive_url, api_key, parent_domain=None, subdomain=None):
    """
    Update an existing alert or case by adding observables and a comment.
    Automatically adds parent_domain and subdomain tags to observables.

    :param item_type: The type of item ("alert" or "case").
    :param existing_item: The existing item to update.
    :param observables: The observables to add to the item.
    :param comment: The comment to add to the item.
    :param thehive_url: The URL of TheHive instance.
    :param api_key: The API key for authenticating with TheHive.
    :param parent_domain: The parent domain for tagging.
    :param subdomain: The subdomain for tagging.
    :return: None
    """
    item_id = existing_item["_id"]
    
    if observables:
        observables_data = create_observables(observables, parent_domain, subdomain, tlp=existing_item.get("tlp", 1), pap=existing_item.get("pap", 1))
        add_observables_to_item(item_type, item_id, observables_data, thehive_url, api_key)

    if comment:
        add_comment_to_item(item_type, item_id, comment, thehive_url, api_key)


def create_new_alert(ticket_id, title, description, severity, tlp, pap, tags, app_name, observables, customFields, comment, thehive_url, api_key, parent_domain=None, subdomain=None, external_link=None):
    from common.core import generate_ref
    """
    Create a new alert in TheHive with the provided details.
    Automatically adds parent_domain and subdomain tags.

    :param ticket_id: The ticket ID for the new alert.
    :param title: The title of the alert.
    :param description: The description of the alert.
    :param severity: The severity level of the alert (integer).
    :param tlp: The Traffic Light Protocol (TLP) level of the alert (integer).
    :param pap: The Permissible Action Protocol (PAP) level of the alert (integer).
    :param tags: A list of tags associated with the alert.
    :param app_name: The application triggering the alert.
    :param observables: A list of observables to associate with the alert.
    :param customFields: Custom fields to include in the alert.
    :param comment: The comment to add to the alert.
    :param thehive_url: The URL of TheHive instance.
    :param api_key: The API key for authenticating with TheHive.
    :param parent_domain: The parent domain for tagging.
    :param subdomain: The subdomain for tagging.
    :return: The created alert if successful, None otherwise.
    :rtype: dict or None
    """
    if ticket_id is None:
        ticket_id = generate_ref()

    enhanced_tags = []
    if tags:
        if isinstance(tags, list):
            enhanced_tags.extend([str(tag) for tag in tags if tag is not None])
        elif isinstance(tags, str):
            enhanced_tags.append(tags)
        else:
            try:
                enhanced_tags.extend([str(tag) for tag in list(tags) if tag is not None])
            except (TypeError, ValueError):
                logger.warning(f"Unable to convert tags to list: {tags}")

    if parent_domain:
        tag_pd = f"parent_domain:{parent_domain}"
        if tag_pd not in enhanced_tags:
            enhanced_tags.append(tag_pd)
    if subdomain:
        tag_sd = f"subdomain:{subdomain}"
        if tag_sd not in enhanced_tags:
            enhanced_tags.append(tag_sd)

    clean_tags = []
    for tag in enhanced_tags:
        if tag and isinstance(tag, str) and tag.strip():
            clean_tag = str(tag).strip()
            if clean_tag not in clean_tags:
                clean_tags.append(clean_tag)
    
    enhanced_tags = clean_tags

    alert_data = {
        "title": title,
        "description": description,
        "severity": int(severity),
        "tlp": int(tlp),
        "pap": int(pap),
        "tags": enhanced_tags,
        "type": app_name,
        "source": "watcher",
        "sourceRef": ticket_id,
        "customFields": customFields or {
            get_thehive_config()['custom_field']: {"string": ticket_id},
            "email-sender": {"string": get_thehive_config()['email_sender']}
        }
    }
    if external_link:
        # The way back from the alert to the object in Watcher
        alert_data["externalLink"] = external_link

    headers = {'Content-Type': 'application/json', 'Authorization': f'Bearer {api_key}'}
    proxies = {"http": None, "https": None}
    url = f"{thehive_url}/api/v1/alert"

    try:
        response = requests.post(url, headers=headers, json=alert_data, verify=get_thehive_config()['verify_ssl'], proxies=proxies)
        response.raise_for_status()
        alert = response.json()
        alert_id = alert.get('_id')
        logger.info(f"Alert successfully created on TheHive for {app_name}.")

        if observables:
            observables_data = create_observables(observables, parent_domain, subdomain, tlp=int(tlp), pap=int(pap))
            add_observables_to_item("alert", alert_id, observables_data, thehive_url, api_key)

        if comment:
            add_comment_to_item("alert", alert_id, comment, thehive_url, api_key)

        return alert

    except requests.exceptions.RequestException as e:
        logger.error(f"Failed to create alert: {e}")
        return None


def handle_alert_or_case(ticket_id, observables, comment, title, description, severity, tlp, pap, tags, app_name, customFields, thehive_url, api_key, external_link=None):
    """
    Handle the creation or updating of alerts and cases in TheHive.

    :param ticket_id: The ID of the ticket (can be used to search for existing alerts/cases).
    :param observables: A list of observables to add to the item.
    :param comment: A comment to add to the item.
    :param title: The title for the alert.
    :param description: The description for the alert.
    :param severity: The severity of the alert (integer).
    :param tlp: The Traffic Light Protocol (TLP) level of the alert (integer).
    :param pap: The Permissible Action Protocol (PAP) level of the alert (integer).
    :param tags: A list of tags for the alert.
    :param app_name: The name of the application triggering the alert.
    :param customFields: Custom fields to be included in the alert.
    :param thehive_url: The URL of TheHive.
    :param api_key: The API key for authentication.
    :return: None
    """
    if app_name != 'website_monitoring':
        logger.warning(f"Unsupported application: {app_name}.")
        return

    # Search in TheHive by customFields.<THE_HIVE_CUSTOM_FIELD>
    alert_type, alert_item = search_thehive_for_ticket_id(ticket_id, thehive_url, api_key, item_type="alert")
    case_type, case_item = search_thehive_for_ticket_id(ticket_id, thehive_url, api_key, item_type="case")

    if case_item:
        logger.info(f"Case found for {get_thehive_config()['custom_field']} {ticket_id}. Proceeding with update.")
        update_existing_alert_case("case", case_item, observables, comment, thehive_url, api_key)
    elif alert_item:
        logger.info(f"Alert found for {get_thehive_config()['custom_field']} {ticket_id}. Proceeding with update.")
        update_existing_alert_case("alert", alert_item, observables, comment, thehive_url, api_key)
    else:
        create_new_alert(
            ticket_id=ticket_id, title=title, description=description, severity=severity, 
            tlp=tlp, pap=pap, tags=tags, app_name=app_name, observables=observables, 
            # The description of a new alert says it all: the comment is for the follow-ups of an existing one
            customFields=customFields, comment=None, thehive_url=thehive_url, api_key=api_key,
            external_link=external_link
        )