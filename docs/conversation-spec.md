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

Extraction schema (all fields nullable): `task`, `runs_per_day`, `budget_usd`,
`needs_credentials` (true / false / null), `target_domains` (list).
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
7. If a message fills all three slots, skip all questions and go straight to the plan, except
   for rule 9.
8. One question per message. Keep messages under three sentences.
9. **Push back on the frequency in the chat, before asking for money.** When the frequency the
   user gave is more than the task can use, say what each choice costs and ask once:
   - **Their own words first.** Tied to one time of day ("every morning") but more than one run a
     day: "10 times a day? You said "every morning", which sounds like once a day: 1 run a day
     would be about $0.36 a month instead of $10.24. How many runs a day do you want?"
   - **Then how often the data changes.** The model judges, for any task, how often the
     information it works on changes (minutes, hourly, a few times a day, daily, weekly, unknown)
     and gives one short reason. Code compares that with the runs asked for: hourly allows 24 a
     day, a few times a day 4, daily 1, weekly 1 a week; minutes and unknown never trigger.
     "100 times a day? Tailor's guess: "Weather models publish new forecasts about every hour."
     Running more often than that finds nothing new: 24 runs a day would be about $93.19 a month
     instead of $124.25."
   The model only supplies the judgement and its reason (quoted, marked as a guess, at most 120
   characters, plain text); the rule, the numbers and the wording are code. A number answers it;
   anything else keeps the frequency ("Got it: keeping 10 times a day."). Ask only once, never for
   an assumed default, and the plan card does not repeat it. A lower number counts as an
   accepted change on the card: "Fitted. 1 change accepted (1000 → 24 runs/day)". Added 2026-12-07: "ten times a day,
   every morning" deserves a question, not a silent "Got it", for any task, not only reading.

## No other questions

Once the three slots are known, the plan comes. Do not ask any other question that would not
change the plan or the price. (An earlier version also asked "Does your agent need to remember
anything between runs?". It was dropped on 2026-12-06: the plan never shuts down by default, and
a suspended runtime keeps its state, so the answer no longer changed anything.)

## Building the plan

Every number comes from the cost estimator in code. *`backend/planning/sizing.py`, `pricing.py`.*

Defaults (*`conversation.py`, `pick_lifetime`*). Never shut down by default: with idle time
counted as free, shutting down saves nothing over suspending, and a restart for the next run is
not verified.

- The user is only trying it out → trial (shuts down after a fixed time).
- Runs ≤ 2 per day → always-on, suspend after 4 idle minutes; no auto-shutdown.
- Otherwise → always-on, suspend after 15 idle minutes (push-back rule 1 may then suggest 4).

A suspended runtime keeps its state, so none of these depends on what the agent must remember.

Always show the always-on cost next to the tailored cost.

## Push back (the aha moment): fitting, one suggestion at a time

*`backend/planning/suggest.py`; the card is `frontend/src/components/PlanCard.tsx`.*

After showing the plan the user asked for, Tailor fits it like a tailor: a few rounds, then a
final fitting. Pushing back has limits, so it helps instead of nagging:

1. **One suggestion at a time.** Each is a small card: what to change (and its price), one
   sentence on why, and **[Accept] [Keep mine]**. The next appears only after the user chooses.
   Never an open question.
2. **At most three, and only rules that apply.** If none applies, the plan is fitted at once.
3. **"Keep mine" is final.** That topic never comes back. Two rules that propose the same thing
   (1 and 2 both say "suspend after 4 idle minutes"; 3 and 4 both lower the runs) share a topic, so one "Keep mine" ends both.
4. **Then a one-line summary** with the Create button:
   `Fitted. 1 change accepted · 1 tip noted · ≈ $1.08 / month` (advice is counted
   as a tip noted, never as a change)
5. **After Create, the dashboard lists the runtime** with an "Est. cost / mo" column: Tailor's
   estimate stays with the runtime. The budget shows as a warning from Tailor, not enforced by
   Runta.

Rules, in priority order (the first that applies and is not answered yet):

1. **Paying for idle time.** An always-on runtime with short runs (a few minutes), a few times a
   day → suggest suspending after 4 idle minutes instead of 15. The wait before suspending is
   billed as running; idle time itself is assumed free (see Honesty). It stays always-on and
   keeps its state, so nothing depends on a shut-down runtime restarting.
2. **Over budget.** Estimate exceeds budget → suggest the cheapest setup that still does the task,
   or say plainly that it doesn't fit.
3. **More runs than the task needs.** Only when the task itself implies it (e.g. summarizing a
   daily digest 3 times a day) → suggest fewer runs. Offer it as an option; the user knows their
   needs. Skipped when the chat already asked (slot-filling rule 9); it then only comes up when
   the frequency was changed on the card.
4. **Start small while trying.** A trial that runs more than 3 times a day → "try 1 run a day
   for a week; go up once it proves useful". Never "you run too often": the user may keep theirs.
   Shares its topic with rule 3, so only one of them is ever shown.
5. **Open network.** Task touches specific websites (scraping, fetching pages) → suggest allowing
   only those domains. Advice: accepting it changes no price.
6. **Secrets.** Task needs credentials (inbox, API keys, repo access) → suggest storing them as
   Runta secrets. Never ask the user to paste a key into the chat. Advice, as above.

If no rule applies, don't push back. A recommendation without a concrete reason is worse than none.

## The plan card

Built to be scanned. Cover the bottom half: the top three lines must say what it costs, what it
saves, and what to press.

```
≈ $1.08 / month  [estimate · runtime only]
instead of $86.72 left on 24/7 · 99% less · fits your $10 budget
Idle time (suspended or shut down) counted as free: based on Runta's daily billing; not confirmed
[ one suggestion card: change → price, one sentence, Accept / Keep mine ]
Task size · Runs per day · Lifetime · Budget         (editable)
Fitted. 1 change accepted · ≈ $1.08 / month
[ Create runtime and do a first run ]
▸ Details & assumptions   (sizes, policies, every assumption and "not applied" note)
```

## Honesty

- Every cost is an estimate. Runtime cost only; model (token) fees are not included. Say so once,
  briefly.
- The estimate counts idle time (suspended or shut down) as free, based on Runta's daily billing
  for Dec 3-5, not confirmed by Runta. Say so next to the price, with the source, because the
  price rests on it more than on anything else.
- Label anything this prototype recommends but does not apply (e.g. network allowlist, secrets,
  scheduling) as "recommended, not applied in this prototype". Such notes may sit under
  "Details & assumptions"; the price always keeps its visible "estimate · runtime only" tag.
- Nothing is created until the user presses the button. Say this once, on the plan.

## Tone

Friendly, short, plain English. No jargon (say "shuts down after each run", not "ephemeral
lifecycle"). No lectures. The user decides; you advise.
