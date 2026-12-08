"""A reply's subject is one line, even when the captured subject carried line breaks."""

from types import SimpleNamespace

from comms_terminal import email


def test_reply_subject_drops_line_breaks():
    posts = []
    sender = email.EmailSender("re_key", "me@agentmaple.test",
                               post=lambda url, headers, payload: posts.append(payload)
                               or (200, {"id": "00000000-0000-4000-8000-000000000001"}))
    thread = SimpleNamespace(title="https://example.test/article\n\n\n")
    sender.send(thread, "Thanks", ["ana@acme.test"], [], [])
    assert posts[-1]["subject"] == "Re: https://example.test/article"
