"""The Promise SMS (FR-PR-18, ADR 0026): once per Promise, only to Jeremy's own mobile, only when set."""

from datetime import timedelta

import pytest

from comms_terminal import inbox, promises, serve

from test_promises import NOW, anna, db, mine  # noqa: F401 - the shared fixture

MOBILE = "+15065550100"


def owed(db, what, hours, work=0, tentative=False):
    return promises.record(db, what, [anna(db)], NOW + timedelta(hours=hours), mine(db), work_minutes=work,
                           tentative=tentative, now=NOW)


def test_nothing_is_sent_until_the_mobile_is_set(db):
    owed(db, "Send the deck", 1, work=120)
    sent = []
    assert promises.alert(db, lambda to, text: sent.append(to), NOW) == 0 and sent == []


def test_one_sms_per_promise_to_jeremy_only(db):
    promises.set_alert_mobile(db, MOBILE)
    owed(db, "Send the deck", 1, work=120)            # Urgent
    owed(db, "Book the venue", 72)                    # on track
    owed(db, "Maybe a demo", 72, work=60, tentative=True)  # Tentative before its At risk point: not owed yet
    sent = []
    send = lambda to, text: sent.append((to, text))  # noqa: E731
    assert promises.alert(db, send, NOW) == 1
    assert sent[0][0] == MOBILE
    assert sent[0][1].startswith("Urgent (") and "Send the deck for Anna Ciprick" in sent[0][1]
    assert promises.alert(db, send, NOW + timedelta(hours=2)) == 0  # now Overdue: still never again
    assert len(sent) == 1


def test_a_tentative_past_its_at_risk_point_alerts_as_real(db):
    promises.set_alert_mobile(db, MOBILE)
    owed(db, "Maybe a demo", 10, work=60, tentative=True)  # 10 h left < 12 x 1 h: At risk
    sent = []
    assert promises.alert(db, lambda to, text: sent.append(text), NOW) == 1
    assert sent[0].startswith("At risk (") and "Maybe a demo" in sent[0]


def test_a_failed_send_is_not_repeated(db):
    promises.set_alert_mobile(db, MOBILE)
    owed(db, "Send the deck", -1)

    def broken(to, text):
        raise OSError("Quo down")
    assert promises.alert(db, broken, NOW) == 0
    sent = []
    assert promises.alert(db, lambda to, text: sent.append(text), NOW) == 0 and sent == []


def test_overdue_without_ever_being_at_risk_still_alerts(db):
    promises.set_alert_mobile(db, MOBILE)
    owed(db, "Send the deck", -1)
    sent = []
    promises.alert(db, lambda to, text: sent.append(text), NOW)
    assert sent and sent[0].startswith("Overdue: Send the deck")


@pytest.mark.parametrize("number", ["5065550100", "+0123", "+1 506 555 0100", ""])
def test_a_malformed_mobile_is_refused(db, number):
    with pytest.raises(promises.Refused):
        promises.set_alert_mobile(db, number)


def test_off_stops_them(db):
    promises.set_alert_mobile(db, MOBILE)
    promises.set_alert_mobile(db, None)
    assert promises.alert_mobile(db) is None


def test_the_service_sends_through_the_quo_connection(db):
    class Quo:
        def __init__(self):
            self.started = []

        def start(self, to, cc, subject, body, key, files=()):
            self.started.append((to, body))
            return "msg"

    with db:
        db.execute("INSERT INTO connections (id, platform, external_id, self_id, label, connected_at)"
                   " VALUES ('q', 'quo', '+15065550199', '+15065550199', 'Quo', ?)", (NOW.isoformat(),))
    quo = Quo()
    send = serve.alert_sender(db, serve.Senders(made={"q": quo}))
    send(MOBILE, "hi")
    assert quo.started == [([MOBILE], "hi")]


def test_without_a_quo_connection_there_is_no_sender(db):
    assert serve.alert_sender(db, serve.Senders()) is None


def test_one_sms_at_risk_then_one_when_urgent(db):
    promises.set_alert_mobile(db, MOBILE)
    owed(db, "Write the memo", 20, work=120)  # At risk: 20 hours left < 24
    sent = []
    send = lambda to, text: sent.append(text)  # noqa: E731
    assert promises.alert(db, send, NOW) == 1 and sent[0].startswith("At risk (")
    assert promises.alert(db, send, NOW + timedelta(hours=1)) == 0             # still At risk: never again
    assert promises.alert(db, send, NOW + timedelta(hours=17)) == 1 and sent[1].startswith("Urgent (")
    assert promises.alert(db, send, NOW + timedelta(hours=21)) == 0            # now Overdue: Urgent covers it


def test_a_promise_already_urgent_skips_the_at_risk_sms(db):
    promises.set_alert_mobile(db, MOBILE)
    owed(db, "Send the deck", 1, work=120)
    sent = []
    assert promises.alert(db, lambda to, text: sent.append(text), NOW) == 1 and sent[0].startswith("Urgent (")


# Notes to self (ADR 0028): Jeremy's texts from his own mobile, answered only there.

def text_from(db, number, text, n):
    inbox.ingest(db, inbox.Incoming("1", "+15065550199", "im", "MESSAGE", f"sms-{n}", inbox.Identity("phone", number),
                                    NOW - timedelta(minutes=10 - n), text, title=text))


def test_a_text_from_the_alerts_mobile_is_a_note_to_self(db):
    promises.set_alert_mobile(db, MOBILE)
    text_from(db, MOBILE, "Renew the passport", 1)
    text_from(db, "+15065550111", "Call me back", 2)
    notes = {r["content"]: r["note_to_self"] for r in promises.pending(db)}
    assert notes["Renew the passport"] is True and notes["Call me back"] is False
    assert notes["I'll send it Friday"] is False  # Jeremy's own outgoing message is not a Note to self


def test_without_a_mobile_nothing_is_a_note_to_self(db):
    text_from(db, MOBILE, "Renew the passport", 1)
    assert not any(r["note_to_self"] for r in promises.pending(db))


def test_one_reply_per_run_goes_only_to_the_mobile_once(db):
    promises.set_alert_mobile(db, MOBILE)
    promises.reply_to_notes(db, "Recorded: Renew the passport, due Fri 17:00")
    promises.reply_to_notes(db, "Which Brian?")
    sent = []
    send = lambda to, text: sent.append((to, text))  # noqa: E731
    assert promises.send_note_reply(db, send) == 1
    assert sent == [(MOBILE, "Recorded: Renew the passport, due Fri 17:00\n\nWhich Brian?")]
    assert promises.send_note_reply(db, send) == 0 and len(sent) == 1


def test_a_failed_reply_is_not_repeated(db):
    promises.set_alert_mobile(db, MOBILE)
    promises.reply_to_notes(db, "Recorded")

    def broken(to, text):
        raise OSError("Quo down")
    assert promises.send_note_reply(db, broken) == 0
    sent = []
    assert promises.send_note_reply(db, lambda to, text: sent.append(text)) == 0 and sent == []


@pytest.mark.parametrize("mobile, text, refusal", [(None, "Recorded", "no mobile"), (MOBILE, "  ", "empty"),
                                                   (MOBILE, "x" * 1601, "over 1600")])
def test_a_reply_is_refused(db, mobile, text, refusal):
    if mobile:
        promises.set_alert_mobile(db, mobile)
    with pytest.raises(promises.Refused, match=refusal):
        promises.reply_to_notes(db, text)


def test_without_a_sender_the_reply_waits(db):
    promises.set_alert_mobile(db, MOBILE)
    promises.reply_to_notes(db, "Recorded")
    assert promises.send_note_reply(db, None) == 0
    sent = []
    assert promises.send_note_reply(db, lambda to, text: sent.append(text)) == 1 and sent == ["Recorded"]


def test_a_voicemail_from_the_mobile_is_a_note_to_self():
    from test_quo import ANA, BEN, call_event, completed, hook, setup
    qdb, cid = setup()
    promises.set_alert_mobile(qdb, ANA)
    hook(qdb, cid, completed("AC7", ANA, "incoming", "unanswered", 12, voicemail=True))
    hook(qdb, cid, call_event("call.voicemail.completed", "VM1", ANA, callId="AC7", direction="incoming",
                              duration=12, transcript="Remind me to renew the passport."), "msg_v")
    hook(qdb, cid, completed("AC8", BEN, "incoming", "unanswered", 12, voicemail=True), "msg_b")
    hook(qdb, cid, call_event("call.voicemail.completed", "VM2", BEN, callId="AC8", direction="incoming",
                              duration=12, transcript="Call me back."), "msg_w")
    notes = {r["content"]: r["note_to_self"] for r in promises.pending(qdb)}
    assert notes["Remind me to renew the passport."] is True and notes["Call me back."] is False
