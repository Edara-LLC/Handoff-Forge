"""Apply one explicit status exception while retaining the pinned-route checks."""
from hashlib import sha256
import json
from urllib import error, request

from handoffforge.backends import ModelError, NoRedirect
from handoffforge.providers import openrouter
from handoffforge.tracing import utc_now

URL = openrouter.BASE_URL + f'/models/{openrouter.MODEL}/endpoints'


def validate(document, *, permit_degraded=False):
    matches = [item for item in document['data']['endpoints'] if item.get('tag') == openrouter.ROUTE]
    if len(matches) != 1:
        raise ValueError('The catalog must list exactly one CoreWeave FP16 route')
    original = matches[0]
    status = original['status']
    if type(status) is not int or status not in ((0, -2) if permit_degraded else (0,)):
        raise ValueError(f'Pinned CoreWeave FP16 catalog status {status!r} is outside the approved set')
    # Only the status comparison is adjusted, and only in the copy passed to the original validator.
    route = openrouter.validate_catalog({'data': {'endpoints': [{**original, 'status': 0}]}})
    return {**route, 'catalog_status': status, 'status_exception_applied': status == -2}


def fetch(*, permit_degraded=False):
    try:
        query = request.Request(URL, headers={'Cache-Control': 'no-cache'})
        with request.build_opener(NoRedirect).open(query, timeout=20) as response:
            body = response.read()
            http_status = response.status
    except error.HTTPError as exc:
        exc.close()
        raise ModelError(f'OpenRouter endpoint catalog returned HTTP {exc.code}') from None
    except OSError as exc:
        raise ModelError(f'OpenRouter endpoint catalog connection failed ({type(exc).__name__})') from None
    route = validate(json.loads(body), permit_degraded=permit_degraded)
    return {**route, 'catalog_http_status': http_status, 'catalog_sha256': sha256(body).hexdigest(), 'checked_at': utc_now()}
