# Pilgrim AI Intern: Build Challenge

Pick a project, design your own solution, build it, and submit it by **Monday 21 December, 11:59 pm IST**. Every project is a real kind of problem a company like ours faces. All data we give you is made up, but shaped like the real thing.

We don't tell you what to build step by step. Each project describes the problem, who has it, the outcome we need, and how we'll test your work. Choosing the approach, deciding what matters most, and handling cases we didn't spell out is the assignment.

## The projects

| # | Project | What it's really about |
|---|---|---|
| 01 | Marketing autopilot | Full-stack product with real social media and AI integrations, scheduling and background jobs |
| 02 | Payment reconciliation | Messy financial data, webhooks, getting every rupee right |
| 03 | Pack artwork checker | File uploads, rule engines plus AI, approval workflows, audit trails |
| 04 | Support case console | A real store API, a third-party courier API with webhooks, business rules |
| 05 | GEO visibility engine | Data collection pipelines, scheduled jobs, measuring AI search visibility |

Pick a track and download its zip. You may do more than one track if you want; each submission is scored on its own.

## The engineering bar (every project)

These projects are for people who build software. Every submission must have:

- **Your own backend code**, in any language or framework (Python, Node, Go, Django, FastAPI, Express, Next.js API routes, anything). It should expose an API you designed.
- **A real database** for anything that needs to persist (Postgres, MySQL, SQLite, MongoDB, Supabase, Firebase; your choice).
- **At least one real integration over HTTP** with a third-party service.
- **Secrets in environment variables**, never in the repository.
- **A deployed, working link** we can open.

No-code tools (n8n, Make, Zapier) are fine for a supporting piece, but the core logic must be code you wrote and can explain.

## Using AI

Use Claude, ChatGPT, Cursor, Copilot, or anything else. We expect you to. But in the interview we'll go through your code with you, and you'll need to explain how it works and why you built it that way. If you can't explain something you submitted, it counts against you.

## Time

Plan for about **10–15 hours of work** over the weekend. If you hit that and aren't done, stop. Write down what's missing and what you'd do next. A small tool that reliably solves the core problem beats a big one that half works.

## What to submit

Submit on the challenge portal (https://hiring.discoverpilgrim.com), one entry per track. Log in with the same email you applied with. You can update an entry until the deadline. Put any logins we need to try your app (test accounts, store URL, sample user) in the portal's reviewer-access field, never in your repo.

1. **Live link** to your working app (Vercel, Render, Railway, Fly.io, Streamlit Cloud, Hugging Face Spaces, or similar).
2. **Code repository** on GitHub or GitLab, public or shared with us. We read the commit history, so commit as you go. Don't squash everything into one commit at the end.
3. **A 3–5 minute screen recording** of your app working on our data.
4. **`BUILD_LOG.md`** in the root of your repo, covering:
   - The problem in your own words, and who you designed for.
   - How your system works: a simple diagram of the parts and how data flows between them.
   - Key decisions: what options you considered and why you picked yours.
   - Cases you handle, including any you found that we didn't mention.
   - What didn't work, and where you had to correct the AI.
   - What's missing or fragile, and what you'd do next.
   - Rough running cost (API spend per run or per month).
5. Any **required output files** your project's brief asks for.

## How we evaluate

| Area | Points | What we look for |
|---|---|---|
| Coverage | 25 | How many of our test cases you handle correctly, plus sensible cases you found yourself |
| It works | 25 | The live link runs on our data, end to end, without hand-holding |
| Engineering | 20 | Sensible architecture, data model, error handling, retries, security basics |
| Problem understanding | 15 | You solved the real problem for the real user, and your BUILD_LOG explains your choices |
| Product sense | 15 | Someone on the team could use it tomorrow without training |

Shortlisted candidates get a **45-minute interview**. You'll walk us through your code and make a change to it while we watch.

## Rules

- **All data is made up.** Don't look for or use real Pilgrim data, customers or accounts.
- **Use free tiers.** Every project can be built with free hosting and free or trial credits. Use sandbox and test accounts for third-party services, never real customer-facing accounts.
- **Stuck or unclear?** Make a reasonable assumption, write it in your BUILD_LOG and keep going. Deciding what to do when the brief doesn't say is part of the test.
- **Your own work.** Use any AI tools, but no other person may write your code. We'll know in the interview.
- **Deadline:** Monday 21 December, 11:59 pm IST (also in your invite email). Submissions close then, and nothing after it is reviewed.
