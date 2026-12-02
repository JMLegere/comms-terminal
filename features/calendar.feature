Feature: Calendar
  Jeremy Responds to invites from the console (FR-13e, ADR 0009; requirements FR-IR-1–11 in
  .agents/prd/2026-10-27-invite-responses.md). Respond (serve.handle_respond) finds the Event of a Meeting Thread
  by its Channel's Event UID, or of an invitation email Thread by the UID in the message's stored calendar part.
  The Event page supplies its stored Event UID directly. The Google Calendar Writer (gcal.Client) sets
  Jeremy's own response; Google tells the organizer.
  A confirmed Response adds a Meeting Activity from Jeremy (meetings.respond_recorded) and leaves Status unchanged.
  Google here is a fake that records each request; nothing reaches Google. The scenarios run against
  serve.handle_respond; the pickers (AS-IR-7, AS-IR-8) run the console itself.
  Held (meetings.held) records ended occurrences without changing Status (FR-ICA-1–2).
  Wake (inbox.wake) still ends due Snoozes.

  @AS-IR-1 @FR-13e @FR-IR-1 @FR-IR-4 @FR-IR-6 @FR-IR-7
  Scenario: Jeremy accepts an invite from its Meeting Thread
    Given a Meeting Thread for the Event "Pints" organized by "brendan.wood@snaptrade.com" with Jeremy's Invite state "Unanswered"
    And the Thread has Status "TODO" and Status Detail "CREATED"
    When Jeremy Responds "Accept" on that Thread
    Then the Google Calendar Writer sets Jeremy's response to "accepted" for the whole Event and notifies every guest
    And the outcome is "confirmed"
    And the Thread has a Meeting Activity from Jeremy saying "Accepted · Pints"
    And the Thread has Status "TODO" and Status Detail "CREATED"

  @AS-IR-2 @FR-13e @FR-IR-2 @FR-IR-4
  Scenario: Jeremy declines an invite from its invitation email Thread
    Given an invitation email Thread whose stored message carries a calendar part for the Event "NBIF review" organized by "laila.theriault@nbif.ca"
    And a Meeting Thread for the same Event
    When Jeremy Responds "Decline" on the invitation email Thread
    Then the Google Calendar Writer sets Jeremy's response to "declined" for the Event with that UID
    And the outcome is "confirmed"
    And the Meeting Thread has a Meeting Activity from Jeremy saying "Declined · NBIF review"

  @AS-IR-3 @FR-13e @FR-IR-5
  Scenario: A Response on a repeating series answers the whole series
    Given a Meeting Thread for the weekly Event "Serenity touch-in"
    When Jeremy Responds "Maybe" on that Thread
    Then the Google Calendar Writer sets Jeremy's response to "tentative" for the series, not one occurrence

  @AS-IR-4 @FR-13e @FR-IR-8
  Scenario: Jeremy cannot Respond to an Event he organized
    Given a Meeting Thread for an Event organized by Jeremy
    When Jeremy Responds "Accept" on that Thread
    Then the outcome is "refused" with the reason "You organized this Event."
    And Google Calendar received no write
    And the Thread has no new Activity

  @AS-IR-5 @FR-13e @FR-IR-9
  Scenario: A Response whose outcome is unknown is recorded nowhere and never retried
    Given a Meeting Thread for the Event "Pints" organized by "brendan.wood@snaptrade.com"
    And the Google Calendar Writer times out
    When Jeremy Responds "Accept" on that Thread
    Then the outcome is "unknown"
    And Google Calendar received exactly one write
    And the Thread has no new Activity

  @AS-IR-6 @FR-13e @FR-IR-10
  Scenario: A revoked sign-in makes Responses unavailable
    Given a Meeting Thread for the Event "Pints" organized by "brendan.wood@snaptrade.com"
    And Google refuses the refresh token
    When Jeremy Responds "Accept" on that Thread
    Then the outcome is "unavailable"
    And Google Calendar writes health is broken
    And the Thread has no new Activity

  @AS-IR-7 @FR-13e @FR-IR-1
  Scenario: Escape after opening the Response picker changes nothing
    Given a Meeting Thread for the Event "Pints" organized by "brendan.wood@snaptrade.com"
    When Jeremy opens the Response picker on that Thread and presses Escape
    Then the Google Calendar Writer received no request
    And the Thread has no new Activity

  @AS-IR-8 @FR-13e @FR-IR-1 @FR-IR-5 @FR-IR-7 @FR-IR-11 @NFR-IR-3
  Scenario Outline: Jeremy answers a repeating Event from its Calendar Event page
    Given a Meeting Thread for the weekly Event "Serenity touch-in"
    And the Thread has Status "TODO" and Status Detail "CREATED"
    When Jeremy Responds "<answer>" from that Event page in Calendar
    Then the Event Response picker says "whole series"
    And the Google Calendar Writer sets Jeremy's response to "<state>" for the series, not one occurrence
    And the outcome is "confirmed"
    And the Thread has a Meeting Activity from Jeremy saying "<activity> · Serenity touch-in"
    And the Thread has Status "TODO" and Status Detail "CREATED"
    And the Event page still shows Invite state "Unanswered" from the feed

    Examples:
      | answer  | state     | activity |
      | Accept  | accepted  | Accepted |
      | Maybe   | tentative | Maybe    |
      | Decline | declined  | Declined |

  @AS-ICA-1 @FR-ICA-1 @NFR-ICA-1
  Scenario: Held Activity records each occurrence without reopening its Thread
    Given a Meeting Thread booked for the weekly Event "Weekly review"
    And Jeremy marks the Meeting Thread Done
    When Held runs at "2026-11-05T20:01:00+00:00"
    And Held runs at "2026-11-05T20:01:00+00:00"
    And Held runs at "2026-11-12T20:01:00+00:00"
    Then the Thread has Status "DONE" and Status Detail "DONE_MANUALLY_SET"
    And the Thread has this many Held Activities: 2
    And the Thread has no new Audit entry

  @AS-ICA-2 @FR-ICA-1 @FR-ICA-2 @NFR-ICA-1
  Scenario: Held Activity leaves the original Snooze deadline in effect
    Given a Meeting Thread booked for the weekly Event "Weekly review"
    And Jeremy snoozes the Meeting Thread until "2026-11-12T20:01:00+00:00"
    When Wake runs before Held at "2026-11-05T20:01:00+00:00"
    Then the Thread has Status "SNOOZED" and Status Detail "WAITING_FOR_DURATION"
    And the Thread has this many Held Activities: 1
    And the Thread has no new Audit entry
    When Wake runs before Held at "2026-11-12T20:01:00+00:00"
    Then the Thread has Status "TODO" and Status Detail "CREATED"
    And the Thread has this many Held Activities: 2
    And the Thread has exactly one new Audit entry caused by Wake

  @AS-ICA-3 @FR-ICA-1 @NFR-ICA-1
  Scenario: Held Activity remains visible in the Done Thread timeline
    Given a Meeting Thread booked for the weekly Event "Weekly review"
    And Jeremy marks the Meeting Thread Done
    When Held runs at "2026-11-05T20:01:00+00:00"
    Then Jeremy can see "Held · Weekly review" in the Done Thread timeline
    And the Meeting Thread is absent from Todo and Today Threads

  @AS-ICA-7 @FR-ICA-5
  Scenario: Booking a Block keeps it in history without entering Todo
    When Calendar sync books the Block "Call prep"
    Then the Thread has Status "DONE" and Status Detail "DONE_MANUALLY_SET"
    And Jeremy can see "Booked · Call prep" in the Done Thread timeline
    And the Meeting Thread is absent from Todo and Today Threads

  # The Calendar page (FR-CAL-1..17, .agents/prd/2026-12-01-calendar-redesign.md). The core lays out the month
  # (calendar.month) and Today's days (calendar.day_layout); the console (CalendarPage) and the App draw them.
  # Times are Halifax time; "today" is 2 December 2026, 12:30.

  @AS-CAL-1 @FR-CAL-1 @FR-CAL-7 @FR-CAL-16
  Scenario: The Calendar opens on this month at full width
    When Jeremy opens the Calendar
    Then the Calendar shows "December 2026" in weeks from "2026-11-30" to "2027-01-03"
    And "2026-12-02" is marked today and selected
    And the Calendar has no day pane

  @AS-CAL-2 @FR-CAL-2 @FR-CAL-3 @FR-CAL-4 @FR-CAL-17
  Scenario: A day's chips show each Event's kind, with repeats faded
    Given the Events of 2 December
    When the Calendar lays out December 2026
    Then "2026-12-02" shows these chips:
      | time  | kind     | title                    | faded |
      | 10:00 | internal | Standup                  | yes   |
      | 11:00 | outside  | Valley View <> Bi-Weekly | no    |
      | 13:00 | block    | Workbox gcloud           | no    |

  @AS-CAL-3 @FR-CAL-5 @FR-CAL-14
  Scenario: A declined series stays shown, dashed and struck, and next skips it
    Given the Events of 2 December
    And Jeremy declined the weekly Event "Mobile app development" on Wednesdays at 12:45
    When the Calendar lays out December 2026
    Then the chip "Mobile app development" on "2026-12-02" is declined
    And the next Event is "Workbox gcloud"

  @AS-CAL-4 @FR-CAL-8
  Scenario: Moving past the month's last day shows the next month
    Given the Calendar is open with "2026-12-31" selected
    When Jeremy presses "right" on the Calendar
    Then "2027-01-01" is selected and the Calendar shows "January 2027"

  @AS-CAL-5 @FR-CAL-8
  Scenario: Enter steps into a day, enter opens an item, escape steps back out
    Given the Events of 2 December
    And the Calendar is open with "2026-12-02" selected
    When Jeremy presses "enter", "down" and "escape" on the Calendar
    Then "2026-12-02" is selected with no item chosen
    When Jeremy presses "enter", "down" and "enter" on the Calendar
    Then the Event page for "Valley View <> Agent Maple Bi-Weekly" is open

  @AS-CAL-6 @FR-CAL-9
  Scenario: A click selects a chip and a double-click opens it
    Given the Events of 2 December
    And the Calendar is open with "2026-12-01" selected
    When Jeremy clicks the chip "Workbox gcloud" on "2026-12-02"
    Then "2026-12-02" is selected with the item "Workbox gcloud" chosen
    When Jeremy double-clicks the chip "Workbox gcloud" on "2026-12-02"
    Then the Event page for "Workbox gcloud" is open

  @AS-CAL-7 @FR-CAL-13
  Scenario: A Promise due and an unprepared Meeting's Prep are on the Calendar
    Given an open Promise "Send the deck" due "2026-12-02" at 16:00
    And an unprepared Meeting "Client sync" at 14:00 with 30 travel minutes
    And a prepared Meeting "Board prep" at 15:00
    When the Calendar lays out December 2026
    Then "2026-12-02" shows these chips:
      | time  | kind    | title               | faded |
      | 13:30 | prep    | Client sync         | no    |
      | 16:00 | promise | Send the deck       | no    |

  @AS-CAL-8 @FR-CAL-10 @wip
  Scenario: Today's Calendar pane shows the next Event and today and tomorrow
    Given the Events of 2 December
    When Jeremy opens Today on a wide window
    Then the Calendar pane shows the next Event "Workbox gcloud" in 30 minutes

  @AS-CAL-9 @FR-CAL-12
  Scenario: The agent CLI prints Event times in Jeremy's local offset
    Given the Event "Late call" from "2026-12-02T22:00:00Z" to "2026-12-02T23:00:00Z"
    When the CLI runs "events --from 2026-12-02 --to 2026-12-02 --json"
    Then the Event "Late call" starts at "2026-12-02T18:00:00-04:00"

  @AS-CAL-10 @NFR-CAL-5
  Scenario: A broken feed keeps the last copy with its banner
    Given the Events of 2 December
    And the Calendar feed is broken
    When Jeremy opens the Calendar
    Then the Calendar shows the banner "Google Calendar unreachable"
    And "2026-12-02" shows the chip "Workbox gcloud"

  @AS-CAL-11 @FR-CAL-11
  Scenario: A busy day's week grows to fit every item
    Given 7 Events on "2026-12-09" and none in the week of "2026-12-14"
    When the Calendar lays out December 2026
    Then "2026-12-09" shows all 7 chips
