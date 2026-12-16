import json
import time

import httpx
import pytest

from windowseat import connect, keys


def test_tokens_split_across_entries():
    long = "x" * 5000
    keys.save_large("connections", "microsoft", long)
    assert keys.get_large("connections", "microsoft") == long
    keys.remove_large("connections", "microsoft")
    assert keys.get_large("connections", "microsoft") is None


def _graph(request: httpx.Request) -> httpx.Response:
    assert request.headers["Authorization"] == "Bearer AT"
    if request.url.path.endswith("/messages") and request.method == "GET":
        return httpx.Response(200, json={"value": [{"id": "m1", "subject": "Urgent", "isRead": False,
                                                    "from": {"emailAddress": {"address": "sam@x.com"}}}]})
    if request.url.path.endswith("/createReply"):
        return httpx.Response(201, json={"id": "d1", "subject": "RE: Urgent",
                                         "toRecipients": [{"emailAddress": {"address": "sam@x.com"}}]})
    if request.url.path.endswith("/send"):
        return httpx.Response(202)
    return httpx.Response(404)


def test_outlook_list_draft_and_send_gate():
    keys.save_large("connections", "microsoft", json.dumps({"access_token": "AT", "expires_at": time.time() + 999}))
    mail = connect.Mail({"email": "outlook", "calendar": "none"}, httpx.Client(transport=httpx.MockTransport(_graph)))
    msgs = mail.list(unread_only=True)
    assert msgs[0]["subject"] == "Urgent" and msgs[0]["unread"]
    draft = mail.draft([], "", "Friday works", reply_to="m1")
    assert draft["draft_id"] == "d1" and draft["to"] == ["sam@x.com"]
    with pytest.raises(PermissionError):
        mail.send_draft("d1")  # send access is off until allow_send
    mail.cfg["allow_send"] = True
    assert mail.send_draft("d1") == {"sent": True}


def test_not_connected_message():
    mail = connect.Mail({"email": "outlook"})
    with pytest.raises(connect.NotConnected, match="windowseat connect microsoft"):
        mail.list()
