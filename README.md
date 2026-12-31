# Tarnfield submission desk

Agents read each broker submission, prove what they found, check it against the appetite guide and suggest an outcome. A person settles what is missing, and a person makes every decision to quote, decline or refer. Every step is on a record that can be exported for audit.

**Live site:** https://tarnfield-desk.onrender.com (pick a portal, then "Use a demo account"; no code needed). It runs on a free host that sleeps when idle, so the first visit can take a minute or more.

**Demo video:** https://tarnfield-desk.onrender.com/demo.mp4 (under 2 minutes, with sound), or "Watch the demo" on the sign-in page.

Tarnfield Commercial Insurance is fictional. All submissions, people and systems here are invented.

## How it works

1. **A submission arrives.** It comes from the sample inbox or an upload of PDF, XLSX, CSV or text files.
2. **Three agents prepare it.** This happens in the background and needs no one to start it.
3. **An assistant settles only the exceptions:** values that are missing, in conflict or not proven. They edit and send the drafted broker email, then create the policy system entry in one click. They can correct any value, location or claim, and enter a scan by hand.
4. **An underwriter decides,** with the reasons, the checks and the source documents on one screen. Referrals go to a senior underwriter, who can also return them. An underwriter can ask the broker for more first.
5. **The broker is told.** The person who decided checks and sends a standard reply. The first response time counts from arrival to the first email sent.
6. **Compliance opens the record** of any submission and exports it.

**When things change:** late documents bring a file back to the assistants. If they disagree with something a person settled, that item opens again. A closed file can be reopened with a reason. A broker who has not replied for three days comes back to the assistants with a reminder to send.

Anyone can **search** all submissions by insured, broker, policy system reference or the people involved. The first person to act on a submission **holds it**. Colleagues see who has it and cannot change it unless they take it over, which goes on the record.

A submission that breaks a firm appetite limit skips step 3 and goes straight to an underwriter, so the broker can have an answer without waiting for paperwork that would not change it.

**Trying it:** use "Receive a sample email" to put any of the ten samples through the real agents, as often as you like. Each arrives as a fresh copy, so you do not need to share one with other visitors.

## The agents

The agents run on [Lyzr](https://www.lyzr.ai) through its Python SDK. Their instructions and output formats are in [definitions.py](backend/app/agents/definitions.py), and the order of work is in [pipeline.py](backend/app/agents/pipeline.py).

| Agent | What it does | Tools |
|---|---|---|
| Reader | Extracts the facts, each with a quote and the page or row it came from | None |
| Risk analyst | Chooses what to look up, classifies the business, weighs both sides and suggests an outcome | Appetite guide, policy system, location hazards, loss summary (all read-only) |
| Broker correspondent | Drafts one email asking for what is missing | None |

### What is deliberately not left to an agent

| Job | Where | Why |
|---|---|---|
| Checking each quote is really in the document and contains the value | [verify.py](backend/app/agents/verify.py) | A made-up value must not look like a real one |
| Appetite limits, totals, conflicts, quoting authority | [rules.py](backend/app/rules.py) | These have exact answers |
| Making a suggestion more cautious when a rule fails | [rules.py](backend/app/rules.py) | A rule can move quote to refer or decline, never the other way |
| Sending email, writing to the policy system, deciding | [main.py](backend/app/main.py) | No agent has a tool for any of these |

If Lyzr fails twice, or files cannot be read, the submission goes to a person with the reason shown. They can enter the details by hand, and the same fixed checks apply. The product never fills the gap with invented output.

## The record

- Each entry holds a fingerprint of the entry before it, so a changed or removed entry shows up.
- A database trigger rejects updates and deletes.
- Each time a record is opened, the stored files and the decision are compared with what was recorded.
- Each decision stores a copy of what the underwriter had in front of them: facts, sources, corrections, checks and the agents' suggestion.
- Each agent run stores its answer, its lookups, and the exact version of the instructions and model used. Changing an agent creates a new version and leaves the old one in place.

**Limit:** someone with full control of the database could remove the trigger and rebuild a whole chain. In production, the latest fingerprint should also be copied to storage that the database administrators cannot change.

## Assumptions

- **Appetite guide.** The brief did not include one, so the limits, classes and states in [appetite_guide.json](backend/standins/appetite_guide.json) are invented.
- **Authority** is based on total insured value: $10 million, $25 million and $75 million in the sample team.
- **Referral.** When a guide check says "refer", such as hotels, older buildings or a duplicate, only a senior underwriter can quote. Any underwriter can still decline.
- **The reply to a broker** never gives the reason or mentions the guide. Tarnfield's compliance team should approve the wording.
- **"Quote" means approved to quote.** Pricing and issuing stay in the policy system.
- **Loss runs** for five years are needed before a quote. Without them, only a senior underwriter can quote.
- **When the stated total and the location schedule disagree,** the higher figure is used until a person settles it.
- **When two brokers send the same business,** the first one received has priority.
- **Stand-ins:** the inbox, policy system and hazard grades are simulated. Emails are recorded but not delivered.
- **Demo accounts:** these replace single sign-on for the demonstration. Each role has its own portal, and the shared password is shown on the sign-in page, so anyone with the link can use the site. Permissions are still enforced on the server, and `DAILY_RUN_CAP` limits what visitors can spend on agent runs.

## Left out on purpose

Live mailbox and policy system connections, pricing, reading scans (they go to a person), single sign-on, and management reporting. The queue and search load every submission at once, which suits this demonstration. At 1,200 a month they would need paging and a search on the server.

## Where the data goes

Files and records stay in this product's database. The text of each document is sent to Lyzr and, through it, to the model provider. We ask Lyzr not to store the messages. The site is a demonstration, so use invented data only.

**Before real submissions are used,** it needs single sign-on, a paid host with backups, agreed retention terms with Lyzr and the model provider, connections to the real mailbox and policy system, and a trial on past submissions.

## Agent evaluation

[evals/run.py](backend/evals/run.py) puts all ten samples through the real agents and compares them with [expected answers](backend/evals/expected.json).

Latest full run, 28 December 2026, using `anthropic/claude-sonnet-4-5` through Lyzr:

| Measure | Result |
|---|---|
| All checks: fields, locations, claims, class, open items, suggestion | 181 of 181 |
| Values matched to their source in the document | 141 of 141 |
| Analyst's suggestion right before any rule was applied | 9 of 9 |
| Unreadable scan passed to a person | 1 of 1 |
| Typical time: reader, analyst, correspondent | 13 s, 25 s, 3 s |

**How far to trust this.** The samples are few, invented by us, and share similar layouts. The run before this one scored 180 of 181, and the instructions were adjusted after reading its output, so this is not an independent test. Real broker files will be harder. The evidence checks were made stricter on 30 December 2026 (month, year built and claim dates). All 139 values the agents had recorded on the live site still passed. The full evaluation was not run again, because the instructions did not change. Before any live use, Tarnfield should run a few hundred past submissions through the agents and compare the results with what its underwriters decided.

The full answers are in [evals/results](backend/evals/results).

## Run it locally

You need [uv](https://docs.astral.sh/uv/), Node 22 and a Lyzr API key.

```
cp .env.example .env            # add your LYZR_API_KEY
cd frontend && npm ci && npm run build && cd ../backend
uv run uvicorn app.main:app     # http://127.0.0.1:8000, password: tarnfield-demo
```

The first start puts seven samples through the agents, which uses Lyzr credit. Set `SEED_ON_START=0` to skip that.

```
uv run pytest                   # no key or credit needed
uv run python -m evals.run      # uses Lyzr credit
```

## Deploy

[render.yaml](render.yaml) describes one web service and one Postgres database. In Render, create a Blueprint from this repo and enter `LYZR_API_KEY` when asked. Run a single instance, because the job worker runs inside the web process. `DAILY_RUN_CAP` limits agent runs per day.

It uses Render's free plans, which have two limits:

- **The site sleeps** after 15 minutes without visitors. The next visit takes a minute or more to load. Nothing is lost, and interrupted agent work resumes.
- **The free database expires** 30 days after it is created.

## Credits

Sign-in photo: [Melbourne skyline at sunset](https://commons.wikimedia.org/wiki/File:Melbourne_skyline_at_sunset_(Unsplash).jpg) by Arnaud Mesureur, CC0. Company signs were removed.
