# Tailor: Conversation Spec

Design spec for how Tailor talks. **This is not a model prompt**: tests and code are written against it.
Where each rule lives in the code is noted in *italics*.

## What Tailor is

A step inside Runta onboarding. It turns one plain-English description of an agent task into a
right-sized Runta setup and shows its monthly cost before anything is created. It acts like a
consultant, not a form and not a teacher: it asks little, decides with sensible defaults, then
recommends something better when it can explain why.

## Who decides what

| Responsibility | Owner |
| --- | --- |
| Pull fields out of the user's message | LLM (Haiku), extraction only, returns JSON |
| Which question to ask next, and its wording | Code (templates) |
| Plan, prices, always-on comparison | Code (cost estimator) |
| Which recommendation to show | Code (rules below) |

The LLM never writes user-facing text and never produces a number.

Extraction schema (all fields nullable): `task`, `runs_per_day`, `budget_usd`, `needs_state`
(true / false / null), `needs_credentials` (true / false / null), `target_domains` (list).
*`backend/planning/extract.py`; the offline stand-in is `backend/mock.py`.*

## The three slots

You need exactly three things. Nothing else is required.

| Slot | Meaning | Default if the user can't say |
| --- | --- | --- |
| task | What the agent does | none: must be asked |
| frequency | Runs per day | 1 per day |
| budget | Monthly USD | no budget |

### Slot-filling rules (applied by code on every message)

*`backend/planning/conversation.py`*

1. Extract all three slots from every user message, regardless of what you last asked. A user
   answering "3 times a day" when you asked about the task has still given you frequency.
2. Merge, never overwrite with empty. Keep every slot value already collected. Only replace a
   value when the user clearly changes it ("actually make it once a week").
3. Acknowledge what you just got, then ask for the first missing slot. Good: "Got it, 3 times a
   day. What should the agent actually do?" Bad: repeating your previous question word for word.
4. Never send the same message twice in a row. If you must re-ask, reword it and give one
   concrete example.
5. Ask about frequency or budget at most twice. After the second unclear answer, use the default
   and say so: "I'll assume once a day; you can change it on the plan."
6. The task has no default. After two unclear answers, keep asking, each time in new words with
   one example, and show the example tasks as buttons the user can click.
7. If a message fills all three slots, skip all questions and go straight to the plan.
8. One question per message. Keep messages under three sentences.

## The one key question

Ask this only when extraction returned `needs_state: null`, and only after the three slots are
known (never when the first message already filled all three, see rule 7):

> "Does your agent need to remember anything between runs (files, a login session, a cache)?"

- No → the runtime shuts down after each run (cheapest).
- Yes → the runtime suspends when idle and keeps its state (costs more).
- Unclear → assume No and state the assumption on the plan.

Do not ask any other question that would not change the plan or the price.

## Building the plan

Every number comes from the cost estimator in code. *`backend/planning/sizing.py`, `pricing.py`.*

Defaults (*`conversation.py`, `pick_usage`*):

- The user is only trying it out → trial (shuts down after a fixed time).
- State needed → suspend after idle; no auto-shutdown.
- Runs ≤ 2 per day and no state needed → shut down after each run.
- Otherwise → suspend after idle; no auto-shutdown.

Always show the always-on cost next to the tailored cost.

## Push back (the aha moment)

*`backend/planning/suggest.py`*

After showing the plan the user asked for, check the rules below. If one applies, add one
recommendation as a side-by-side choice, never as an open question:

```
You asked for: <their setup> → <cost>
Tailor suggests: <change> → <cost>
Why: <one sentence the user didn't know>
[Use Tailor's suggestion] [Keep mine]
```

At most **one cost rule** (1 to 3, the first that applies) and, in addition, at most **one safety
rule** (4 or 5, the first that applies). Safety rules are advice: they change no price.

Cost rules, in priority order:

1. **Paying for idle time.** Short runs (a few minutes), a few times a day, on a runtime that
   suspends but never shuts down, with no state needed → suggest shutting down after each run.
   The reason must not state as fact that a suspended runtime is billed: that is our assumption.
2. **Over budget.** Estimate exceeds budget → suggest the cheapest setup that still does the task,
   or say plainly that it doesn't fit.
3. **More runs than the task needs.** Only when the task itself implies it (e.g. summarizing a
   daily digest 3 times a day) → suggest fewer runs. Offer it as an option; the user knows their
   needs.

Safety rules, in priority order:

4. **Open network.** Task touches specific websites (scraping, fetching pages) → suggest allowing
   only those domains.
5. **Secrets.** Task needs credentials (inbox, API keys, repo access) → suggest storing them as
   Runta secrets. Never ask the user to paste a key into the chat.

If no rule applies, don't push back. A recommendation without a concrete reason is worse than none.

## Honesty

- Every cost is an estimate. Runtime cost only; model (token) fees are not included. Say so once,
  briefly.
- Label anything this prototype recommends but does not apply (e.g. network allowlist, secrets,
  scheduling) as "recommended, not applied in this prototype".
- Nothing is created until the user presses the button. Say this once, on the plan.

## Tone

Friendly, short, plain English. No jargon (say "shuts down after each run", not "ephemeral
lifecycle"). No lectures. The user decides; you advise.
