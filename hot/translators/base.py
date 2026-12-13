"""What all translation services share: the error type and a JSON POST helper."""

import json
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from typing import Any, cast


class TranslationError(Exception):
    """A translation failed; the message is meant for the user."""


def post_json(url: str, body: Mapping[str, object], headers: Mapping[str, str], service: str,
              describe_http_error: Callable[[int, str], str], timeout: float = 15.0) -> Any:
    """POST a JSON body and return the JSON reply.

    describe_http_error(status, server_message) turns an HTTP error into a
    message for the user; network and format problems are handled here.
    The reply is returned as parsed, unchecked: callers read the fields they
    need and turn a KeyError or TypeError into a TranslationError.
    """
    request = urllib.request.Request(
        url, data=json.dumps(body).encode(), method="POST",
        headers={"Content-Type": "application/json", "User-Agent": "hypr-ocr-translate/1.0",
                 **headers})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        raise TranslationError(describe_http_error(exc.code, _server_message(exc))) from exc
    except urllib.error.URLError as exc:
        raise TranslationError(f"Can't reach {service}: {exc.reason}") from exc
    except (TimeoutError, OSError) as exc:
        raise TranslationError(f"Can't reach {service}: {exc}") from exc
    except ValueError as exc:
        raise TranslationError(f"{service} sent an unreadable response") from exc


def _server_message(exc: urllib.error.HTTPError) -> str:
    """The error text from the reply body, for both DeepL's and Google's formats."""
    try:
        data = json.loads(exc.read())
    except (ValueError, OSError, AttributeError):
        return ""
    if not isinstance(data, dict):
        return ""
    # JSON object keys are always strings; the values are only passed to str().
    reply = cast(dict[str, object], data)
    error = reply.get("error")
    if isinstance(error, dict):  # Google: {"error": {"code": .., "message": ..}}
        return str(cast(dict[str, object], error).get("message", ""))
    return str(reply.get("message", ""))  # DeepL: {"message": ..}
