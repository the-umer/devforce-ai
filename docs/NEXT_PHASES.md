# Phases 2 and 3

Neither phase is built. Phase 1 works without them, and a test makes sure that it never imports anything from `integrations/`. This page says where they attach.

## What is prepared

| Prepared | Where |
|---|---|
| Interfaces for calendar, meetings, email, speech and telephone | `integrations/interfaces.py` |
| Tables for meetings, agendas, transcripts, decisions, calls and calling preferences | `integrations/models.py`, applied with `alembic upgrade extensions@head` |
| Names, pictures, personality and communication style of agents | Saved in the agent profile. The name can be changed in the dashboard today |
| Events to react to | The audit log. Live updates already read it |
| Decisions made elsewhere | `backend/approvals/service.py` takes a decision from any channel and applies the same rules |

## Phase 2: employees and meetings

1. **Profiles.** Let the owner edit picture, personality and style. They change how a report is worded, never what an agent may do.
2. **Reports for people.** Turn the saved facts of a project into a short spoken report per agent. Each statement links to the task, test run or review that it comes from.
3. **Calendar.** Google Calendar with an OAuth grant that the owner can withdraw. The grant is stored encrypted. An agent may say a meeting exists only after Google has returned the event.
4. **Meetings.** One participant joins Google Meet and speaks for all agents in turn, with their names shown. People are told at the start that it is an AI and whether the meeting is recorded. Decisions become tasks only after the owner confirms them in writing.
5. **Check first:** whether Google's meeting interface allows an automated speaker on the owner's kind of account. If not, a meeting room inside the dashboard gives the same result.

## Phase 3: calls

1. **Consent and limits first.** Calls are off by default. The owner enters the number, confirms it, and chooses the hours, the events and the most calls per day. One word ends all calls.
2. **Speech.** Test speech recognition and voices in the dashboard before any telephone is involved.
3. **Calls.** A telephone provider connects the call. The caller says at once that it is an AI.
4. **What a call can decide.** Questions and small choices. Plans, money, deletion and publishing still need a click in the dashboard, because a voice can be imitated.
5. **When nobody answers:** at most one more try, then an ordinary notification.

## Order

Phase 2 should start after Phase 1 has been measured with real models (see [EVALUATION.md](EVALUATION.md)). Reports are only as good as the work behind them.
