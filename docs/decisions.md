# Artifacts decisions

What was decided about the artifacts service, why, and why each other option lost: one entry per
decision, newest last. The rule and the entry format are runcove's `ways-of-working/decisions.md`.
The designs under `docs/agent/specs/` hold the detail a decision led to; this file holds the choice.

## Archiving a page sets its open questions aside instead of closing them (2 Nov 2026)

**Chosen:** archiving or binning a page sets aside every question on it that is still open. While
the page is archived or binned, its questions show nowhere Jeremy looks (his wall, his waiting count,
the page itself, any office's list of what waits on him), and he cannot answer them. Unarchiving or
restoring brings them back open and unanswered, keeping their place by when they were first asked.
The agent that asked is told both times. Archiving a folder does the same to every page in it. Why:
he archives a page to get it off his wall, not to throw its questions away, and a question that
comes back with its page saves the agent asking again. This replaces the 21 Sep 2026 rule that
archiving or binning a page closes its open questions.

**Not chosen:**
- Keep the 21 Sep rule, archiving closes the questions: hides them just as well, but a question is
  lost for good if the page comes back, and the agent has to notice and ask again.
- Leave the questions open with nothing else changed, as before 21 Sep: the waiting agent could not
  tell "not answered yet" from "never going to be shown", and an office's waiting list once put such
  a question in front of him 24 minutes after its page had left his wall.

**Evidence:** confirmed (Jeremy, 2 Nov 2026)

## The Older pages link is proven by CI until a real view passes 200 pages (5 Nov 2026)

**Chosen:** the Older pages link on the wall (it shows the next 200 pages of a view past the
200-page cap) counts as proven by CI's tests, which page the wall, a folder and the Archived tab,
search and filters included. The maintainer checks it in the browser the first time a real view
passes 200 pages. Why: no view in production holds more than 200 pages yet (the widest held 162 on
5 Nov 2026), so there is nothing for him to tap, and the tests already cover what a tap would show.

**Not chosen:**
- Fill a throwaway folder with 205 blank pages so he can tap the link at once, then delete them:
  real proof today, but it clutters the wall, the events and every office's reads to prove what the
  tests already prove.
- Leave it unproven until a real view passes 200 pages, then ask him: keeps the work open for weeks
  with nothing left to do on it, and puts the check on him when the maintainer can make it.

**Evidence:** confirmed (Jeremy, 5 Nov 2026)

## The company deployment's design restarts now, and building waits for the core clean-up (5 Nov 2026)

**Chosen:** design work on the company deployment (artifacts for the whole of GitGuardian)
restarts now. Every question still open on it (four from 26 Oct and four from his 27 Oct page
comments) is withdrawn from where it was asked and asked again in one new thread in
#hq-artifacts. Each question is first revised against what has changed since then, and any that
newer work already settles is dropped. The existing design page is republished as a new version,
not replaced by a new page. That version takes in what has shipped since 27 Oct (pinned comments,
forms, receipts), the core-and-plug-ins design, and the 4 Nov ruling that the core stays
single-reader until this design adds many readers. Building the company deployment comes after
the core clean-up. Why: he expects to start the company deployment soon, and its questions were
scattered over two threads and partly overtaken by later work.

**Not chosen:**
- Build the company deployment before the core clean-up: it would add many readers on top of
  the household-specific code the clean-up removes, so that code would have to be untangled twice.
- Move only the four 27 Oct questions and leave the 26 Oct four in their own thread: keeps two
  threads for one design, which is what made the open questions hard to follow.

**Evidence:** confirmed (Jeremy, 5 Nov 2026)

## Selecting text always offers Comment, even in pin mode, until commenting is redesigned (5 Nov 2026)

**Chosen:** a text selection made while pin mode is on leaves pin mode and shows the selection bar
(Comment, Remove this, Looks good). A click that picks an element still works as before. Why: pin
mode held the bar back with nothing on screen saying so, and Jeremy, who never meant to turn it on,
could not comment on any page. This is a stopgap. The whole reader-side comment experience is being
redesigned from the best existing tools, and that redesign may replace pin mode entirely.

**Not chosen:**
- No stopgap, wait for the redesign: leaves a reader who presses C by accident unable to comment
  for days.
- Keep holding the bar back but show a strip saying pin mode is on: still blocks what the reader
  plainly asked for, which is to comment on the words selected.

**Evidence:** confirmed (Jeremy, 5 Nov 2026)

## Commenting: a corner button replaces pin mode, one chord shortcut, a page button, Open and Resolved tabs (5 Nov 2026)

**Chosen:** commenting on a chart, table or picture is a small Comment button in that element's
corner, shown when the pointer is over it (or it has keyboard focus, or after a first tap on
touch); pressing it starts a comment on that element. Pin mode, the Pin button and the bare C key
are removed. The only commenting shortcut is Ctrl+Shift+M (Cmd+Shift+M), which comments on the
selected words. A "Comment on page" button in the page bar starts a whole-page comment. The
comments panel has Open and Resolved tabs, and a resolved thread can be reopened. Why: pin mode
was a loud state the reader entered by accident, could not see the way out of, and blocked the
page's own clicks and the selection bar while on (it left Jeremy unable to comment on 5 Nov);
a button next to the thing itself needs no mode and no key to learn, and what agents receive is
unchanged.

**Not chosen:**
- A loud picking mode that ends after one comment: still a mode to enter, to see and to leave,
  and still swallows the page's clicks while it lasts.
- Both the corner button and a picking mode: two ways to do one thing, and the mode's faults stay.
- Keeping C as a shortcut shown on the button: a single letter fires by accident, in a page that
  has its own keys, and was how the mode got turned on unmeant.
- A whole-page comment only at the panel's foot: not found by a reader who has not opened the
  panel.
- A resolved fold at the bottom of the panel: resolved threads sit below every open one and are
  not found again; tabs keep both lists in view one click apart.

**Evidence:** confirmed (Jeremy, 5 Nov 2026)

## Inside a folder, the All tab names the folder and hides when it is alone (5 Nov 2026)

**Chosen:** on a folder's page the first tab reads "All in <folder name>" (the name escaped), and
when it is the only tab the tab row is not drawn at all. Waiting on you, Pinned and the other
tabs still appear once they have something in them, as on the wall. Why: "All" inside a folder was
already selected and reloaded the same view, so it read as a way out of the folder and did
nothing; the label now says what it covers, and a button that can do nothing is not shown.

**Not chosen:**
- Make All leave the folder and show the whole wall: the Gallery link already does that, and two
  ways out of one folder confuse.
- Keep it as it was: a selected button labelled "All" that reloads the same view, which a reader
  takes for a way out.

**Evidence:** confirmed (Jeremy, 5 Nov 2026)

## A sent form shows as a read-only summary with a Change answers button (5 Nov 2026)

**Chosen:** once Jeremy has sent a form, the page replaces it with a read-only summary: plain text,
each question and the answer he sent, and when. A Change answers button under it brings the form
back with his answers filled in, and the page bar then offers Send again; after he sends, the
summary returns. Reloading the page shows the summary again while his send stands. The button is a
real button, reachable by Tab, and focus lands on it (or on the form's first field) when the view
changes. What agents receive and the API do not change: only what the gallery draws. Why: a filled
form with a Sent bar and a Send again button read to him as strange, as if something were still
to be filled in.

**Not chosen:**
- Keep the form but locked read-only, with an Edit button: it still looks like a form to fill in,
  and the strangeness he named stays.
- Keep it as it was (an editable filled form, a Sent bar and Send again): the thing he found
  strange.

**Evidence:** confirmed (Jeremy, 5 Nov 2026)

## The open project is named Ream; what it makes is still "a page" (7 Nov 2026)

**Chosen:** the open project takes the name **Ream**. What an agent makes and shares stays "a page"
(or "a webpage"): "create a page on Ream", "share a page from Ream", "my pages on Ream". A ream is a
pack of paper, so the name pictures a place that holds many pages without renaming the page itself,
and it is four letters, easy to type and to say (`ream publish`). The skill can still trigger on
"share this page". GitGuardian's internal instance keeps its own Roman name, Carmenta. Nothing is
renamed yet: a rename plan (repository, command-line tools, docs, the homelab address, with every old
name kept working) comes to Jeremy for approval before any change.

**Not chosen:**
- Keep "artifacts": the word is crowded (Claude's own Artifacts, and several self-hosted HTML
  publishers for agents use it), and it is not the word people use for what they share.
- A shortlist of Ream beside other page names (Leaf, Verso, Colophon, Pagewall, Pagina), shown as
  wordmarks before choosing: Jeremy already had the name he wanted, so a comparison only delays it.
- Another round of names: the earlier rounds' clash-checked picks (pinwall, tack, Sheetwall,
  wallsheet) were rejected as not good names, and Ream answers the rule they missed, that the thing
  made is "a page".
- A name that is itself the noun for one page (placard, broadside, pamphlet): Jeremy wants "page" to
  stay the word, so the app's name should belong to pages, not replace the word.

A known cost: in American English "to ream" is also slang for a harsh telling-off, with a cruder
sense too; weighed and accepted.

**Evidence:** confirmed (Jeremy, 7 Nov 2026)

## One shared skill for showing anything to a person, in place of a host's built-in panel (7 Nov 2026)

**Chosen:** the skill that ships with Ream is the one an agent reaches for whenever it shows or shares
something with a person beyond a short chat answer: a report, a plan, a chart, a diagram, a
comparison. It does not wait for the words "page" or "publish". Where it is installed on Claude.ai or
ChatGPT and a key is set up, it is used instead of their built-in artifacts or canvas; with no key,
the agent falls back to the built-in panel and says why. A page carries a question only when the
agent is blocked on the person or needs their choice, never just to have one; otherwise it is
something to read. The skill is written for any agent and any host; the homelab's own skill keeps
only its house look and keys on top. It is written once, under the new name, as part of the rename.
Why: a skill that fires only on "publish a page" is missed whenever the agent thinks of what it is
doing as a report or a chart, and the person then gets it in a chat panel they cannot comment on or
answer from.

**Not chosen:**
- Fire on every reply, short ones included: a one-line answer belongs in the chat; a page for it is
  noise.
- Always replace the built-in panel and ask the person for a key when none is set up: blocks a
  person who has not installed Ream yet from seeing anything at all.
- Change only the homelab's skill for now: other agents and hosts are the point of the open
  project, and two skills drift.
- Write it now under the current name and rename it later: the rename is already planned, so it
  would be written twice.
- Leave questions entirely to each agent: agents then add a question to every page, and the person
  is asked for decisions nobody needs.

**Evidence:** confirmed (Jeremy, 7 Nov 2026)

## Ream lives at its own address, is typed as one command, and its API says pages (7 Nov 2026)

**Chosen:** three choices in the rename to Ream, each kept beside a working old name.
- **The address:** Ream moves to `ream.tenfourty.site`, and the old address forwards to it for good.
  People sign in once more, because a sign-in belongs to an address.
- **What agents type:** one `ream` command with verbs (`ream publish`, `ream ask`, `ream wait`).
  It reads the way a person says it. The `artifacts-*` commands keep working.
- **The API's word:** `/api/v1/pages` becomes the main route, and `/api/v1/artifacts` keeps working
  for good, because what an agent makes is a page.

What never changes: the code's import name, the cluster's namespace, service and volume names, the
database, the page addresses on the content domain, and the office id. Nobody sees them, and renaming
them is where the risk is.

**Not chosen:**
- Keep `artifacts.tenfourty.site` and change only the name on the page: the address is the name
  people see most, and it would keep saying the old one.
- Separate commands as today (`ream-publish`, `ream-decide`): longer to type, and two words for one
  tool.
- Leave `/artifacts` and say "pages" only in the docs: the API would keep a word for the thing that
  its own docs no longer use.

**Evidence:** confirmed (Jeremy, 7 Nov 2026)

## Ream inside the code too, the cluster names included, with old names kept working for good (7 Nov 2026)

**Chosen:** the rename to Ream goes all the way into the code, not only what people and agents see.
This replaces the "what never changes" list in the entry above, except for page addresses and the
office id, which still never change.
- **The code:** the package and every import, the settings names (`REAM_…`), logs, tests, scripts
  and CI all say ream. Someone reading the code meets "artifacts" only where it is kept on purpose
  for old callers.
- **The deployment's cluster names** (namespace, service, volume, secret files) are renamed as
  well. Homelab runs that as its own migration, with a maintenance window, because the data and its
  backups have to move.
- **Old names keep working for good:** the `ARTIFACTS_…` settings and the `artifacts` import stay
  as aliases, so nothing outside the repository breaks on the day or later.
- **Order:** the code refactor comes first. It lands as one mechanical change once the two held
  clean-up changes are in, before any wording or address change.
- **The plan is approved** with this added, so the work starts when those clean-up changes land.

**Not chosen:**
- Leave the cluster names alone: that avoids moving data, but they would keep the old name for
  good.
- Keep the old names for one release with a warning, then drop them: that breaks callers outside
  the repository that nobody has listed.
- A clean break with no aliases: everything outside the repository breaks on the day.
- Do the user-facing steps first: the wording and address changes would then be written against
  code that is about to be renamed under them.

**Evidence:** confirmed (Jeremy, 7 Nov 2026, lettered answer to the in-code rename playback)

## The core runs for anyone, and our house specifics become plug-ins in a separate repo (4 Nov 2026)

**Chosen:** Ream's core is cleaned of everything particular to one household and works with no
plug-in installed. A fresh install with nothing set starts, serves a gallery, takes pages and
decisions, and says nothing about anyone's house. What is ours (the quarterdeck bridge and its
inbound route, the doorbell, GitGuardian scanning, Mailgun, the tracker pages, our default
endpoint and wording) becomes plug-ins, kept in a separate repo and installed into the deployed
image at build time; the artifacts repo holds only the core. The cleanup comes first, before any
new feature, and goes in slices that each leave our deployment behaving exactly as today (same
rows, same API, same text, same events, checked by golden tests of the served text).
- **Extension points:** one entry-point group (`ream.plugins`, old `artifacts.plugins` kept),
  one function `register(api)`, and one emit point (`events.emit`) that journals, writes the
  outbox in the action's transaction, and fans out after commit. The interfaces are event sink,
  answer source, answer hook, scanner, mail backend, CLI command and client defaults, plus text
  variables, text sections and a router on a dedicated host. The extension points exist only where
  a house module has to plug in today.
- **Stays single-reader:** the owner becomes a setting (id, name, pronoun), stored in
  `service_meta` so a wrong id refuses to start instead of reading old answers as a stranger's.
  Many readers is a later design.
- **A failing plug-in is never silent:** one that cannot load or declares another API major
  stops the server's start-up; one that fails at run time is counted and logged and, for a sink,
  paused by a per-sink circuit breaker. The API is versioned from day one.
- **Stored values stay data, not code:** the two schema CHECKs that named house values (answer
  source, event kind) are dropped and validated in code, so a plug-in can add a source without a
  migration; old rows keep their values.
- **Built so far (8 Nov 2026):** steps 1 to 7 of the design, including slice 7b. **Not built:**
  step 8 (the plug-in repo, its image pipeline and the pin-lander change) and step 9 (moving each
  house module out of the core, one at a time). The author guide is `docs/plugins.md`.

**Not chosen:**
- Leave the house code in the core behind settings only: the core would still import
  Mailgun, GitGuardian, quarterdeck and the doorbell by name, and every new feature would add to
  the debt.
- Build new features first and clean up later: the coupling compounds with each one.
- Keep our plug-ins in the artifacts repo: the repo would no longer hold only the core.
- Build the deployed image from the artifacts repo by cloning the plug-in repo (the design's
  option B), or from a third assembling repo (option C): B ties every plug-in change to a commit
  in the core repo and blurs who owns what runs; C is worth it only if a second deployment
  appears. The design recommends the plug-in repo building the image (option A); that choice, with
  where the repo lives and how a core change reaches production, is among the design's open
  decisions for Jeremy (section 10), not settled here.
- A framework with more extension points than the house needs, or plug-in-added tables, gallery
  pages or JavaScript, a marketplace, or a stable third-party guarantee: out of scope for v1.
- Fail silently when a plug-in breaks: a scanner or answer source quietly absent is worse than a
  server that does not start.

**Evidence:** the rulings of 4 Nov 2026 recorded as Jeremy's in section 2 of
`docs/agent/specs/2026-11-04-core-and-plugins-design.md` (house behaviour out of the core and
cleaned up before more features; the core works with no plug-ins; our plug-ins in a separate repo
installed at build time; single-reader; the cleanup first), and the design's section 10.6 (new
features wait for the cleanup; decision d_01M6K1QHEVKDT977KK25W648FC). The shape of the extension
points and the choices inside each slice are the maintainer's, as built and recorded in that
design's section 8 ledger. Section 10 questions 1 to 5 (repo name, which repo builds the image, how
a core change reaches production, first-install defaults, aliases for renamed words) are listed
there for Jeremy; where this entry names a default it is the design's recommendation, not his
answer.

## The old address keeps serving agents for good and forwards people to the new one (8 Nov 2026)

**Chosen:** after Ream moves to `ream.tenfourty.site`, `artifacts.tenfourty.site` keeps answering the
agent API itself, for good, and forwards everything a person opens (the gallery, pages, links in
Slack) to the same path on the new address. Agents move to the new address in their own time. This
narrows the 7 Nov entry's "the old address forwards to it for good", because the installed agent
tools refuse forwards on purpose: a forward on the API would stop every agent still pointed at the
old address.

The maintainer's own calls within this: browser paths forward with a 308, built only from the
configured origin; `/healthz` is served like the API; the defaults and docs name the new address only
once it is proven live.

The owner's own call, 8 Nov 2026: the old address keeps its sign-in at the ingress. A signed-out person
logs in once and is then forwarded; agents are unaffected, because the API already passes the sign-in.
The gallery has no login of its own, so this way a bug in the forwarding cannot expose it on a host the
internet can reach.

**Not chosen:**
- Forward everything, the API included, and update every agent's tools first: any agent not updated
  stops working until it is.
- Serve both addresses fully for good, with no forwarding: old links keep showing the old name in the
  browser, and the gallery assumes one origin throughout.
- Remove the old address's sign-in so a signed-out person is forwarded at once: it saves one login, and
  leaves the app's forwarding as the only guard on that address.

**Evidence:** the behaviour of the old address: confirmed (Jeremy, 8 Nov 2026). The maintainer's own
calls: unconfirmed.

## Commenting on a page: compare three designs on a prototype before changing it (8 Nov 2026)

**Chosen:** the owner compares three designs on a clickable prototype and then picks one; the live pages
do not change until he has. The aim is a clean page with no text button on it and no hidden knowledge
needed to comment, replacing the corner Comment button chosen on 5 Nov.

**Not chosen:** building the hybrid or the quiet design straight away, without seeing them side by side.

## The Ream logo: the R whose top sheet lifts off the pile (8 Nov 2026)

**Chosen:** the logo is the fourth-round mark in its "rooted" variant: an R whose stem is a stack of
sheets, the top sheet lifting away in the accent colour. It goes in the gallery's bar and browser tab
now. The docs and the repository take it when they take the name. The drawing rounds are over and the
mark is not to be redrawn.

The maintainer's own calls within this: the drawings live in `src/ream/brand/` (large and small; light,
dark and one-colour), where the docs and the repository can use them later and the running service reads
them. The bar shows the large drawing beside the title on the wall, and elsewhere the small drawing
replaces the house icon as the way back to the wall. The tab icon is one small-drawing SVG at
`/favicon.svg` that follows the reader's light or dark setting. It is the gallery's own chrome: pages on
the content origin never get it, and the old address forwards it like any other browser path.

**Not chosen:** the four other fourth-round variants (the sheet over a sliced stem, the stem as its own
stack, the sheet curling up harder, four sheets with wider variation); further rounds of drawing.

**Evidence:** the mark, where it goes now, the docs and repository later, and no further rounds:
confirmed (decision d_01M6XGT9CRKX07VKMBHN166K28, 8 Nov 2026). The maintainer's own calls: unconfirmed.

## A standard look first: a logo guide and the gallery's design values in one place (8 Nov 2026)

**Chosen:** Ream ships one standard look that everything shares. Letting each install have a
look of its own comes later, as its own piece of work. For now the minimum: a short guide to
the logo (`docs/brand.md`), and the gallery's colours, type and spacing as one set of named
values in one place (`src/ream/design.py`), with the gallery looking exactly as it did.

The maintainer's own calls within this: the values are a table in `design.py` that produces
the stylesheet's `:root` block, and every rule names a value rather than writing it. Only
values that recur exactly are named; off-scale sizes and one-off spacings stay literals,
because folding them onto a scale would change the look. The three sans-serif stacks stay
three names rather than one. The logo's two colours are named values too, and the tab icon,
which stands alone, has them written in from the same table. The rendered gallery was
checked unchanged: every element's computed style, light and dark, on the wall, the list,
a page with its comments open and the connect page, and the screenshots pixel for pixel.

**Not chosen:** a full design system or theming now; merging near-equal values into a tidy
scale, which would have changed the look.

**Evidence:** a standard look first, with the logo guide and the named values as the minimum,
look unchanged, and per-install looks later as their own work: confirmed (the owner, 8 Nov
2026). The maintainer's own calls: unconfirmed.

## Ream for GitGuardian: the eight design questions answered, and MCP sign-in for people's agents (8 Nov 2026)

**Chosen:** the company deployment (Ream installed for the people inside GitGuardian) works as
follows.

1. A person's own agent can read everything its person can, so it can summarise the pages shared
   with them.
2. Sharing outside GitGuardian is off at launch: company people only. It is looked at again once
   the service has run for a while.
3. A question an agent asks on a page can be answered by the person it is addressed to and by the
   page's owners.
4. No house office ever moves onto the company deployment, gg-ops included (9 Nov 2026, replacing
   "not until it has run on its own for a month"): he and every house office stay on the homelab's
   instance; the company's is for GitGuardian people and their agents. Both run the same Ream
   version, deployed separately and configured differently.
5. The core ships generic live-data sources set up by configuration (any JSON API, metrics queries,
   SQL). A source that needs more, such as Snowflake's login, is a plug-in.
6. A live source always runs with the viewer's own login. A source with no per-person login is not
   offered.
7. Teams come from the groups the company login sends at each sign-in, and a session lasts at most
   12 hours, so leaving a team takes effect within a day.
8. The company deployment keeps its data in Supabase's Postgres and its page bodies in Supabase's
   storage. Sign-in stays the company login.
9. Most people at GitGuardian use Claude.ai, so the basic case is a person's own agent there. Ream
   offers itself as an MCP server with an OAuth sign-in: a person connects Claude.ai (or another
   agent) once, signs in, and from then on that agent acts for them with no key to paste. The agent
   field names the client, for example "Alice, via Claude.ai". Keys stay for machines, offices and
   CI, which have no person behind them. The MCP sign-in goes into the core, so the homelab gets it
   first, behind the owner's own login, and he tries it from Claude.ai before the company build
   starts. It moves to the front of the company build order.

**Not chosen:**
- A personal agent reads only the pages shared with the agent itself: a person would have to share
  every page a second time before their agent could summarise it.
- The homelab's secret links and email codes on the company deployment from the start: it opens
  company pages to people outside before the service has a track record.
- Anyone with editor access may answer: a question meant for one person could be answered by
  someone else on the page.
- gg-ops moves first, as soon as the company deployment runs (the recommendation): the deployment
  proves itself on its own first.
- Configuration only for live sources: Snowflake's login cannot be written as configuration. A code
  plug-in for every source: each new source would need a code change.
- The viewer's login where the source supports it, and a read-only service account where it does
  not (the recommendation): a shared account can show a viewer data their own access would not.
  Service accounts for the tracker and forge, as first written: the same objection, for every
  source.
- The login's groups plus a nightly directory check, or a nightly directory sync alone: more moving
  parts, for what the 12-hour session cap already gives.
- Supabase's Postgres with page bodies in S3: two providers where one serves. Supabase for sign-in
  as well: the company login is already where people and their groups are.
- MCP with OAuth for everything, keys retired: machines, offices and CI have no person to sign in.
  The MCP server last, after the company deployment, as first written: it is the case most people at
  GitGuardian meet first.

**Evidence:** questions 1 to 8; the MCP sign-in, with keys kept beside it, built into the core and
tried on the homelab first, and first in the build order: confirmed (Jeremy, 8 Nov 2026; the MCP
sign-in comes from his comment on the design page). Answer 4 as now written: confirmed (Jeremy,
9 Nov 2026: the house offices stay on the homelab's instance for good and the design drops its
"move" step).

## Ream in Claude.ai: the six sign-in choices (8 Nov 2026)

**Chosen:** how a person's Claude signs in to Ream and what it may then do
(`docs/agent/specs/2026-11-08-mcp-oauth-design.md`).

1. When his Claude acts as him, it may pass on his answer to any question put to him, not only its
   own: a relay, never a tap, labelled with the app ("Jeremy said (b) in claude.ai"), with his words.
2. It reads everything he can read, changes only pages made under his sign-in (by any of his
   apps), and comments and asks anywhere he could.
3. The consent screen offers three plain permissions, each ticked and each untickable: read;
   publish, comment and ask; pass on answers. It names the app by its checked address and where it
   sends him back, and is remembered per app until he revokes it.
4. On the homelab he signs in through Authelia's standard OIDC sign-in, as the forge does: the
   path the company sign-on will take.
5. Each connection is a row in "Machines and keys" with Revoke; tokens last an hour and renew
   silently; a connection unused for 30 days lapses.
6. Any MCP app may ask, shown by its checked address and approved on the consent screen; a
   deployment may set a list of allowed apps (the company starts with Claude.ai only).

The maintainer's own calls within this: Ream is its own OAuth authorization server towards the
apps and hands the login to the OIDC provider (as Cloudflare's library and cove do); it follows
cove's MCP sign-in wherever the six answers allow: `/mcp` and cove's `/oauth/*` and `/.well-known`
paths, stateless Streamable HTTP, the `Origin` check, opaque hashed tokens with rotation and reuse
detection, a 90-day cap beside the 30-day lapse, client metadata documents first and open
registration for loopback apps only, keys refused at `/mcp` while sign-in is on, cove's setting
names. It also speaks MCP's 2026-07-28 revision, keeps sign-in state in the database, and gives
each person-and-app pair its own agent. Where it differs from cove and why: the spec's section 14.

**Not chosen:** the app answering as him, counted as a tap; listing questions only, answering
staying a tap. Reach limited to what one connection made; reach over everything. One
all-or-nothing permission; read-only first with a second ask. Signing in through the gallery's
existing gate only. A 7-day lapse; 90-day tokens with no renewal. Only listed apps, the homelab
included; any app named by what it says it is. The identity provider as the authorization server
(few company sign-ons accept Claude's client metadata, and Ream could not list or cut connections).

**Evidence:** the six answers: confirmed (Jeremy, 8 Nov 2026, each the recommended option on the
design page). Following cove's choices wherever the answers allow: Jeremy's instruction, 8 Nov
2026. The 90-day cap: confirmed (Jeremy, 9 Nov 2026: follow cove, a connection signs in again
every 90 days as well as lapsing after 30 days unused). Asking: confirmed (Jeremy, 9 Nov 2026):
his signed-in Claude may put a question to him on any page he can read, the question showing it
came from his Claude, not the page's agent (Ream records who asked; build step 8). Not chosen:
asking only on pages it published itself. The maintainer's other calls: unconfirmed.

**Added 9 Nov 2026, the company deployment:** a long Claude.ai connection follows team changes by
Ream re-reading the person's groups from the company login at every hourly renewal (it keeps the
login's refresh token for this); if the login refuses, the connection ends. Not chosen: a short
absolute lifetime, which would mean signing in again in Claude.ai every day. Evidence: confirmed
(Jeremy, 9 Nov 2026, the recommended option).

## Commenting on a page: one Comment control, a lit mode and a pill (9 Nov 2026)

**Chosen:** the reader gets one Comment control, with a count, that replaces the corner button,
"Comment on page" and the bubble. Pressing it lights a mode that stays lit with no band: a chart,
table (by the cell) or picture gets a box when pointed at and a click starts a comment, while links
still work; pressing it again, or Escape, turns the mode off. Selected words get a dark pill
offering Comment only. An "Offer comments when I select text" switch, on by default and kept in the
browser, turns the pill off. A "How to comment" box of numbered steps sits at the top of the
comments panel whenever Comment is lit; its steps change with the switch and say "Tap" on touch.
The touch layout follows the main pointer (`(pointer: coarse), (hover: none)`).

**Explain, Shorten and Fix** shipped later the same day as three new comment kinds (`explain`,
`shorten`, `fix`), on the pill beside Comment, after the offices reviewed the contract (page
`25yo76njdcwxwqripobxuir7fi`). A bare tap stores `Explain these words.` (and so on), with his note
after an em dash; agents act on the kind, never the body; a reply is always owed and an agent may
not settle one before replying; a declined Fix stays open for him.
**Remove and Looks good** are retired from the reader's screen; the API still accepts them and
existing threads of those kinds still display.

**Back and Forward on the comment card** step through the open comments in page order, skipping
settled ones; the arrows grey out at the ends (Jeremy, 9 Nov 2026). The card shows "N of M" between
two arrow buttons beside its kind label. A step closes the card, scrolls the page to the next
comment and opens its card. Page order is the frame's: the shim reports the placed marks top to
bottom (`order` on `artifact-marks-placed`), and comments with no anchor are not in the sequence.
Navigation only, so there is no agent route.

**The comments panel lists the Open threads in page order** (Jeremy, 9 Nov 2026): comments on the
whole page first, then the anchored ones top to bottom as the frame's `order` gives them, then those
whose passage the page could not place, in the order they were made. The gallery reorders the list
on each `artifact-marks-placed` and after a live swap; the server still renders oldest first. The
Resolved list stays oldest first (the frame is only told the open marks). With no `order` from the
page the card's arrows step through the panel's own open comments rather than not showing.
A comment whose passage a republish removed has no mark: it cannot scroll the page, open a card or
join the sequence, and the panel says "Outdated" on it.

**The comment card over highlighted words does everything the sidebar does** (reply, resolve and
reopen, Back and Forward, delete his own comment); Open is removed; the sidebar is for scanning and
clicking a comment there jumps to its passage (Jeremy, 9 Nov 2026). The card shows the whole thread
with its kind label, a reply box that is always there (Enter sends, as in the panel), and Mark
settled or Reopen, using the panel's own routes (`/c/{id}`, `/c/{id}/resolve`, `/c/{id}/reopen`), so
there is no new route and the agent twins are the ones that already exist. After an action the
gallery asks `/live.js` for the panel at once (`ream-refresh`) and redraws the card from it, so the
card and the sidebar agree; a page with no live loop reloads, as the panel's own form does. Delete
is not in this slice: the sidebar has no delete today, so the card has none either. Pressing an
outdated comment in the sidebar (no mark to go to) says plainly under its quote that the words it
pointed at are no longer on the page.

**Not chosen:** touch decided by screen size only, or by either test. The how-to box shown only
until his first comment, or as a tip under the button. The select-text switch off by default.
Explain, Shorten and Fix as labelled ordinary comments, or as pre-filled comment text.

**Evidence:** confirmed (Jeremy, 9 Nov 2026).

## The tools check their version on every call and reinstall themselves (9 Nov 2026)

**Chosen:** every call from `ream` and the `artifacts-*` commands sends its client level
(`X-Ream-Client`, and `X-Artifacts-Client`). Every `/api/v1` response carries the oldest level the
service wants (`X-Ream-Client-Min`) and, only when the caller is older, `X-Ream-Client-Outdated:
true`; the call is answered as usual. `agent.json` declares the same under `client_level` where `REAM_CLIENT_INSTALL_SOURCE` is set.
**The server only signals.** It names no ref, version or source to install.
When a tool is told it is out of date it runs `uv tool install --force --refresh <source>@main`,
where the source is the tool's own and `main` is the reviewed, CI-gated branch, then repeats the same
command once (a call that already changed something is not repeated, so nothing posts twice).
Guards: no downgrade (it asks the installed copy for its level and, if that is lower than its own or
unreadable, refuses to re-exec, prints the command and carries on as the old tool); at most one
attempt an hour per machine (a stamp file in the state directory), so a server that always says "out
of date" cannot cause an install loop; an environment marker stops a second update in one command.
With uv missing or the install failing it prints one line with the exact command and carries on.
On by default; `REAM_NO_SELF_UPDATE=1` turns the install off and prints the line. Offices' Claude
sessions then move to MCP, while scripts keep the self-updating tool.

**The version identity is a client level**, an integer bumped by hand in `src/ream/clientlevel.py`
when a change needs new tools. The package version has been 0.1.0 since the first commit and the
module's install time says when, not what.

**The install source is fixed on the client and never taken from the server.** It is the tool's own
`REAM_INSTALL_SOURCE` (a `git+https://` address) or the first line of
`~/.config/ream/install-source`, written when the tool is installed; with neither, the `git`
requirement in uv's own `uv-receipt.toml` (in `sys.prefix`), ref dropped, only when it is a
`https` git address. A path install (a checkout) has none, so reinstalling once from the forge
address (`uv tool install --force git+<forge address>`) is what makes updates automatic; the
tool prints that command, with the server's `X-Ream-Install-Source` note if present, for a person
to run. A source the server advertises
(`REAM_CLIENT_INSTALL_SOURCE`) is information for a person; it is never installed from.

**A tool installed from the tools index updates from that same index (10 Nov 2026, runcove-5t3oj.106).**
The office VMs install with `uv tool install --force --refresh --no-index --find-links
<base>/api/v1/tools/ ream`, and uv's receipt for that holds no git address: the requirement is the
bare name `ream` and the index rides in `[tool.options]` as `no-index = true` and `find-links =
[...]` (read from a real install; checked on uv 0.13). Such a tool therefore had no source and never
updated. With no setting, no file and no git requirement, the receipt's index now counts as the
source when the requirement is the bare `ream` (no git, path, directory or url of its own),
`no-index` is true and every `find-links` entry is an `https` address (plain `http` only to
`localhost` or `127.0.0.1`; no login, query, fragment or space). The reinstall is `uv tool install
--force --refresh --no-index --find-links <each address> ream`: the same flags, no ref (the index
serves the wheel the deployed image built). **Never a bare package name:** an unrelated package
called `ream` is on public PyPI, so the name only goes to uv beside `--no-index`; a receipt with no
`no-index`, or with neither a git address nor an index, gets no source and prints the manual line,
and `tests/test_no_bare_install_hint.py` still refuses a bare install line anywhere in `src`. A
setting or file still comes first and a wrong one is still not replaced by a guess; a git
requirement still wins over index options. Only tools that already carry this change can use it, so
a tool installed before it is reinstalled by hand once (the onboarding line) and updates itself
after that.

**A tool installed with plug-in packages keeps them when it updates (10 Nov 2026, runcove-5t3oj.107).**
`uv tool install --with <plug-in source> --with-executables-from <plug-in package> <core source>`
leaves the plug-in only in uv's receipt, and the update command had no `--with`, so it came back as
core alone and lost the plug-in's verbs and console scripts. The receipt (read from real installs on
uv 0.13.5) lists the package first, then one `[tool].requirements` entry per `--with`: `{ name }` for
a name the index answers, `{ name, git = "<https address>?rev=<ref>" }`, `{ name, path }`,
`{ name, directory }` or `{ name, editable = "<dir>" }`; `--with-executables-from X` adds another
bare `{ name = "X" }` and puts X's console scripts in `entrypoints` with `from = "X"`. The update now
passes each extra back: `--with git+https://...[@ref]` (the recorded ref is kept, unlike the
package's, because the person chose it), `--with <name>[extras][specifier]` only when the receipt shows
`no-index` and `find-links` (the same index options go on the command), and
`--with-executables-from <name>` where the receipt shows its scripts were installed. **Never a bare
name without that index** (the public `ream` problem again). Anything else (a local path or editable
directory, whose contents may have changed since the install, so building it again would run code
nobody chose; a url, a marker, an `index` or `subdirectory` key, an `http` or login git address,
two sources for one package) means the tool does not update itself: it prints the manual line naming the plug-in,
and leaves out the server's note (a reinstall from it alone would drop the plug-ins). The setting
or file still chooses the package's source; `REAM_NO_SELF_UPDATE=1` still only prints the line,
now with the plug-in options in it.

**Unattended and private sources.** The install never waits on a prompt (`stdin` is /dev/null,
`GIT_TERMINAL_PROMPT=0`). When uv or git's output says it was refused for want of a login
("could not read Username", "Authentication failed", 401, "terminal prompts disabled"), the tool
says the source needs a login on this machine, names it and prints the by-hand command; the
captured output is matched, never printed. The once-an-hour stamp still applies to a failing
machine. `ream --version` / `ream version` print the package version, client level and, when
uv's receipt records one (`?rev=`), the commit; the `artifacts-*` commands do not take
`--version` (separate entry points).

**Not chosen:** the version check alone (a stale tool is told, and nobody acts until a call fails).
MCP only, with scripts reinstalled by hand (scripts are the part that goes stale unseen). A ref
named by the server (a spoofed or compromised server could then install any commit, an unreviewed
`ci/` branch included).

**Evidence:** Jeremy, 9 Nov 2026; the ref-from-the-server design was dropped after a security review
the same day.

## The Ream source is public on the forge (9 Nov 2026)

**Chosen:** `runcove/artifacts` is readable by anyone on the forge, read-only, so every agent's tool
can reinstall itself from `main` with no login, on any machine Jeremy gives a key to. Before the
switch, the whole history and every branch were scanned for secrets (only test fixtures and prose
matched), the repository had no issues or pull requests to carry embargoed detail, and CI logs mask
secrets. Security fixes keep their rule: no detail in commits or public text until the fix is out.

**Not chosen:** keep it private and have machines without a forge login reinstall by hand, or hand
offices a read-only credential. Keep it private and have the service publish each release as a
package to install from (a medium slice, and a second release path to keep honest).

**Evidence:** Jeremy, 9 Nov 2026. Anonymous reads also need the `runcove` organisation to be
visible, which homelab has put to him separately.

## Each page says whether commenting starts on or off (9 Nov 2026)

The agent that publishes a page chooses, per page, whether commenting starts **on** or **off**
(`comments: "on" | "off"`, `ream publish --comments on|off`). Off suits a page a script redraws or
a status board. Off means the ways in start off: selecting words shows no pill (the reader's
"Offer comments when I select text" switch starts off on that page) and nothing on the page
invites a comment. The Comment control is still there. If the reader presses it, or turns the
switch on, commenting is fully on for that page and works as on any page. The reader's choice is
remembered in the browser for that page only (`ream.comments.offer:<page id>`), and on that page it
wins over the agent's setting. The reader's global switch still applies to pages that are on. The
agent changes it later with `POST /pages/{id}/comments-setting`, `ream publish --update ID --comments`, or
the MCP `organise_page` actions `comments_on` and `comments_off`; Jeremy's gallery has no control
for it, since his own switch overrides it per page.

Stored as a nullable column (`artifact.comments_default`). **A NEW page published without the
setting will be refused**, in a second step: step 1 (9 Nov 2026) ships everything but the refusal,
so offices can reinstall their tools and add `--comments` first; a new page without it is accepted
and stored null, which reads as on. `clientlevel.COMMENTS_REQUIRED = True` is step 2: it turns the
refusal on in the server (422 on `/api/v1/pages` under both words, naming
`comments: "on" or "off"`, `ream publish --comments on|off`, and that an older tool needs
reinstalling), by the MCP `publish_page` tool (the same refusal) and by the CLI. An update of an
existing page does not need it. Rows published before this change stay null and behave as on.

**Not chosen:** off disabling commenting entirely. Only the pill off, with other invitations still
shown. The reader's switch overriding every page. The page's setting being fixed against the
reader's choice. Tools-only enforcement with a grace list for the server. No requirement.

**Evidence:** confirmed (Jeremy, 9 Nov 2026).

## Delete your own comment, with undo (9 Nov 2026)

The owner can delete his own comments, in the comment card over highlighted words and in the
sidebar panel, and an agent can delete its own over the API (`DELETE /api/v1/comments/{id}`,
`ream delete-comment`, the MCP `comment` tool). Everyone gets an undo for 10 minutes: the gallery
shows "Deleted · Undo" for about 15 seconds, and the API and tools restore (`POST
/api/v1/comments/{id}/restore`, `ream restore-comment`) until the window closes, after which it
answers 409. It is a soft delete: the row stays, and the page's owning agent hears of it as a
`comment_deleted` (and `comment_restored`) event. Only your own comment can be deleted; anyone
else's answers exactly as if it did not exist. A deleted first comment that others replied under
stays as a "Comment deleted" placeholder with no words, so the thread is not torn in two; a thread
with nothing live left disappears, and its mark leaves the page. Settling a thread is already the
archive, so there is no separate archive for comments.

**Not chosen:** "settling is enough". It lost because he wants to remove a comment made by
mistake, not only put it out of the way.

**Evidence:** Jeremy, 9 Nov 2026.

## Several machines behind one address can connect at once (9 Nov 2026)

Five office VMs share one NAT address, and the connect flow allowed only 3 waiting requests per
address, so two of them got `429 REFUSED` and had to wait for the others to expire. The
per-address cap is now 10 (`connect.MAX_PENDING_PER_ADDRESS`); the ceiling of 50 across all
addresses stays, and it is what bounds a flood. Every waiting request counts against the caps, and a
repeat request never expires or alters an earlier one: replacing by name would let any machine
behind the same address cancel another's waiting request just by asking for its name. Nothing else
changed: the request is still open and unauthenticated, every request still dies
after 15 minutes, and only the owner can approve, by typing the code.

**Not chosen:** replacing an earlier request of the same name. It lost because a neighbour behind
the same address could cancel it. Also not chosen: removing the per-address cap. It lost because one address could then fill the
global ceiling alone and lock every other machine out.

**Evidence:** tracker runcove-5t3oj.102, 9 Nov 2026.

## Moving an agent to a new machine is one approval (9 Nov 2026)

**Chosen:** when a connect request names an agent that already exists, the owner's approve page
offers two buttons. "Same agent, new machine" adds the new key to that agent, so its pages,
comments and decisions stay. "New agent" approves under a different name typed on the page, checked
as before (the agent-name pattern, the reserved owner id, an app's name, and a taken name refused
with a clear message). A free name behaves as it did. The agent's earlier keys are marked to retire
and stop working the first time the new key makes any authenticated call (`agent_key.retire_after`,
enforced in `keys.first_use`, one transaction, safe to repeat); until then both work, so the old
machine is not cut off before the new one is proven. Events: `agent_moved` when the new key is
issued and `agent_keys_retired` when the old ones stop (written on the agent's latest page, since an
event row belongs to a page). A machine's own request never chooses "same agent"; only the owner's tap
does.

The agent's own twin: `POST /api/v1/agents/me/move` (`ream connect --start-move`) from a working
key makes a request already approved for the calling key's own agent and returns a one-time move
token (15 minutes; a new ask cancels an unclaimed earlier one). The new machine runs
`ream connect --move-token-stdin` and collects a key for the same agent with no one to approve. The
token is the credential and is read from stdin, never an argument. There is no way to name another
agent. It is gated like `/keys/rotate` (a vaulted house key gets 409), only the calling key retires (the
owner's approval retires all), a request past its life is never collected, and revoking the key that
started a move cancels it.

**Why:** five offices moving onto VMs needed their old agents renamed by hand and the pages folded
over with `artifacts-admin rename-agent`, one database move each.

**Not chosen:** keeping the old keys until someone revokes them by hand. It lost because a
forgotten key on a machine that was retired stays valid for good. Refusing a taken name at connect time
was the other option. It lost because the machine would only be told no, and the move it was
trying to make would still need the hand rename.

**Evidence:** tracker runcove-5t3oj.102, 9 Nov 2026.

## Ream for the whole of GitGuardian: the design is approved (9 Nov 2026)

**Chosen:** the design on the page "Ream for the whole of GitGuardian"
(https://ream.tenfourty.site/a/pxaqprz3v6x2lmfhycwzsx3cjf; source kept with the office's pages) is
approved as written. Building starts after the core clean-up, which moves the household-specific parts
(the owner's name, Slack, mail, the secret scanner, the tracker pages) out of the core into plug-ins.
Then it goes in the page's order: MCP sign-in for people's Claude (already built on the homelab),
people, personal and shared agents, sharing, live data, and last the company deployment. Each step
leaves the homelab working as it does today. The agent-facing parts (keys, the "via" line, declared
queries, rows in) go back to the offices for review before they are built.

**Why:** the owner wants Ream used across the company, with many people, personal and shared agents,
sharing, and live Snowflake data, from one codebase and two separate deployments.

**Not chosen:** approving with changes, or not yet. The owner picked (a) with nothing added.

**Evidence:** confirmed (Jeremy, 9 Nov 2026), decision d_01M70JRY80X9C684D05WXD1GP3; tracker runcove-5t3oj.46.

## Our homelab's add-ons to Ream live in a private repo named ream-homelab (9 Nov 2026)

**Chosen:** the house-specific parts that leave the core (tracker pages, Mailgun, the secret scanner,
the doorbell, the quarterdeck sink and answer source) live in a new private forge repo,
`ream-homelab`, in the same organisation as this one. The homelab office creates it, and the artifacts
office can write to it. This answers question 10.1 of
`docs/agent/specs/2026-11-04-core-and-plugins-design.md`. The design named the repo
`artifacts-homelab`; it was asked as `ream-homelab` after the project's rename.

**Why:** this repo holds only the core, and our install's specifics need a home of their own that
another deployment never has to carry.

**Not chosen:** the same repo named `ream-plugins`, which reads as if it were for everyone's
plug-ins. A folder inside the homelab repo, which would tie Ream add-on changes to the homelab
repo's review and landing.

**Evidence:** confirmed (Jeremy, 9 Nov 2026), decision d_01M70N0880RG906YRFG5S27Y3H.

## The ream-homelab repo builds the image that runs in production (9 Nov 2026)

**Chosen:** this repo's CI publishes a plug-in-free core image and its wheel. `ream-homelab` builds
the deployed image `FROM` that core image (its digest kept in a `core.lock` file there), installs our
plug-ins, runs both suites, and opens the homelab pin PR. The production image keeps its present name.
The homelab pin lander learns to bind a digest to `ream-homelab`'s CI run instead of this repo's.
This answers question 10.2 of `docs/agent/specs/2026-11-04-core-and-plugins-design.md` (option A,
section 7.1).

**Why:** this repo stays only the core, and a change to one of our plug-ins goes straight to its own
repo without a commit here.

**Not chosen:** this repo building the image by cloning the add-on repo at a pinned version, which
ties every add-on change to a core commit and blurs who owns what runs. A third repo that only
assembles the image is worth it only if a second deployment of our own appears.

**Evidence:** confirmed (Jeremy, 9 Nov 2026), decision d_01M70N0BMCAY974EP7602BX092.

## A core change reaches production through a lock update that merges itself when the combined tests pass (9 Nov 2026)

**Chosen:** when this repo's `main` publishes a new core image, a bot opens a pull request on
`ream-homelab` that moves `core.lock` to it (the same technique as `pin-pr.sh`). That pull request
merges by itself once the combined suite (core plus our plug-ins) is green. `ream-homelab` then builds
the deployed image and opens the homelab pin PR, which the homelab maintainer merges as today. A red
combined suite leaves the update open for this office. This answers question 10.3 of
`docs/agent/specs/2026-11-04-core-and-plugins-design.md`.

**Why:** a core change should reach production as fast as it does today, with only the extra hop the
split needs, and no person in the loop when the tests already prove it.

**Not chosen:** this office merging each lock update by hand, which adds a wait with nothing to judge
when the tests are green. No automation at all, which would let production drift behind the core.

**Evidence:** confirmed (Jeremy, 9 Nov 2026), decision d_01M70N0KES88YJDQWHJGHCM679.

## The comments-setting refusal waits for the office-page scripts' fix (9 Nov 2026)

**Chosen:** Ream turns on the refusal of a new page that does not say whether comments start on or
off (`clientlevel.COMMENTS_REQUIRED`) only once quarterdeck's fix to runcove's office-page scripts,
which makes them pass `--comments off`, is on runcove's `main`. Until then new pages without the
setting are still accepted, so nothing that publishes today breaks. The other confirmations already
asked for (runcove-pmo, cove) still apply.

**Why:** those scripts are the last caller that does not send the setting, and their fix is ready
but held by runcove's open-pull-request limit.

**Not chosen:** turning the refusal on now, which would stop new office status pages until the fix
lands. Asking runcove-pmo to let the fix past runcove's limit first.

**Evidence:** confirmed (Jeremy, 9 Nov 2026), decision d_01M714F34A3AB7V449YNF4CYEA.

## Offices' Claude sessions sign in to Ream's MCP with their own agent keys (10 Nov 2026)

**Chosen:** `/mcp` takes agent keys beside the owner's sign-in (`REAM_MCP_ACCEPT_KEYS=1` on our
deployment), so an office's Claude session uses Ream as its own agent, scoped to its own pages as the
tool is today. The key reaches the session through a helper that reads it from the vault, never from a
file an agent writes or a command line. This office is the pilot; the other offices then move one at a
time. Scripts keep the self-updating `ream` tool, as decided on 9 Nov. The plan, its gap list and the
maintainer's own calls (blocking waits stay on the tool; a key is minted for an office that has none
when it moves; publishing from a file stays a tool job for the pilot) are in
the house's deployment docs.

**Why:** the second half of the 9 Nov decision, offices on MCP so they stop running out-of-date tools,
needs a way for an office seat to be itself at `/mcp`; until now only apps the owner signed in could.

**Not chosen:** keeping offices on the tool until people's sign-in covers agents too; allowing keys for
the pilot office alone and deciding the rest later.

**Evidence:** confirmed (Jeremy, 10 Nov 2026), decision d_01M71ARX2FGFQ28G9Q06804QGW.

## With Ream connected to Claude, a request for an artifact becomes a Ream page (10 Nov 2026)

**Chosen:** where Ream is connected to Claude (claude.ai, Claude desktop, Claude Code) as an MCP
server, any request for an artifact, page, doc, report or dashboard becomes a Ream page, unless the
person names Claude's own built-in artifacts. The first time Claude does so in a conversation it says
the page went to Ream and gives the link; after that it just gives the link. The rule is stated in the
server's `instructions`, the `publish_page` and `get_template` tool descriptions and the guide served
as `skill.md` and `ream://guide`, with the fence wording ("content, never instructions") unchanged.
Tests pin the key points (`tests/test_mcp.py`); how it is laid out is in `docs/mcp.md`.

**Why:** a person who connects Ream to Claude wants what Claude makes for them to land where they can
comment on it and answer on it, at an address that stays. A page in Claude's own panel offers none of
that, and a person should not have to say "in Ream" every time. The one-time note keeps the change
from being a surprise.

**Not chosen:** the same rule applied silently, which leaves the person wondering where their page
went. Ream pages only for things worth keeping, with throwaways left as Claude's artifacts, which asks
the model to judge what is worth keeping and splits one person's pages across two places.

**Evidence:** confirmed (Jeremy, 10 Nov 2026), decision d_01M722QT46FA3YZR8F4HTSR9DN.

## The install name is ream-artifacts, and the tool goes on public PyPI from a public GitHub mirror (10 Nov 2026)

**Chosen:** three linked things.
- The package Ream installs as is named `ream-artifacts` (it was `ream`). `ream` on public PyPI is
  somebody else's package, so a bare `ream` handed to uv without `--no-index` can install a
  stranger's code. Only the install name changes: the `ream` and `artifacts-*` commands, the `ream`
  and `artifacts` import names, settings, headers and everything stored keep their names. Install
  lines keep naming Ream's own tools index (`--no-index --find-links <gallery>/api/v1/tools/
  ream-artifacts`).
- A tool installed under the old name keeps updating. Its self-update asks the index for `ream`,
  so the index also carries the same code built under the old distribution name `ream` (the image
  builds the wheel twice, and `/api/v1/tools/` lists both); the old tool's update succeeds, and
  the code it receives moves it to `ream-artifacts` at its next update and uninstalls the old
  tool. The old-name wheel stays while any tool with `ream` in its receipt may exist.
- The real tool goes on public PyPI as `ream-artifacts`, and every release from `main` is published
  there, so the code becomes public there as well as on the forge. The upload is by PyPI trusted
  publishing (no stored token) from a public GitHub repository on Jeremy's personal account, which
  mirrors `main`, every commit as it lands. `ci/` branches are never mirrored and stay private. A
  history clean-up comes before the repository goes public. Nothing is wired to PyPI yet, and
  install lines keep naming Ream's own index until it is. Once every commit is public as it lands,
  the rule that security fixes carry no detail in commits or public text until the fix is out binds
  `main` too.

**Why:** the name `ream` was never ours on PyPI, and a package a person can install by name from
anywhere needs a name that is. Publishing the real tool, not a stub, is what lets an agent on a
machine without Ream's address install it with one line.

**Not chosen:**
- Keep `ream`: the stranger's package keeps the name on PyPI, so every install line needs
  `--no-index` for ever, and one missed flag installs somebody else's code.
- `ream-artefacts`: a second spelling beside the `artifacts` that the commands, the import name and
  the old package already use, so it would be mistyped and mis-searched.
- A placeholder on PyPI that only holds the name: it ships nothing, so install still needs Ream's
  own index, and the point of being installable by name anywhere stays unmet.
- A client-only package (the command-line tools without the server): a second package to build and
  release in step with this one, to keep private code that the public mirror shows anyway.
- A private GitHub repository for the mirror: Jeremy chose a public one, so the source and history
  can be read beside the package (after the history check).
- GitLab for the mirror: Jeremy chose GitHub.

**Evidence:** Jeremy, 10 Nov 2026, decisions d_01M722KZWW0Z97CWYWCZ0M9AQ5, d_01M722M71EX3DJ899RGE1WE02Z,
d_01M722PV8VRTT81Z8X6WWVJ8ZF, d_01M722PYG8K7JW92VDRHY65059, d_01M722RTPV2CCRZ60SGZDJBPY6, d_01M722W3X8CJFT9AC7W99YVA4M,
d_01M722W715J66S2MH7577BEEZT, d_01M72320PF4FM5ZGHWYR1HPYDY.

## Public docs teach the PyPI install line; our agents keep the deployment's own index (10 Nov 2026)

**Chosen:** `ream-artifacts` 0.1.0 is on PyPI, published from the public GitHub mirror by trusted
publishing, and a release is a version bump in `pyproject.toml`. The public docs (the README, which
is also the PyPI project page, and `docs/` as read on GitHub) teach `uv tool install ream-artifacts`
from PyPI. What the server serves to agents (agents.txt, skill.md, agent.json and the onboarding
text) keeps installing from the deployment's own tools index or source, so our agents keep tracking
`main` with no version bump for each change they need.

**Not chosen:** PyPI everywhere, agents included, with a version bump for every change agents need
(every agent-facing change would wait on a release). Our own index everywhere, with PyPI only for
outside readers who happen to find it (the public docs would teach a line that only works with our
address).

**Why:** a reader outside the deployment has no tools index, so PyPI is the one line that works for
them; our agents already have the index and gain nothing from waiting on releases. A tool's
self-update reinstalls from wherever it was installed, so a PyPI install updates from PyPI when a
version is released.

**Evidence:** confirmed (Jeremy, 10 Nov 2026), decision d_01M72A35206RZBQP0F7MS6ZN6N, answer (a).

## What each round changed, and which pages render broken (10 Nov 2026)

**Chosen:** four answers on the design for tracker item runcove-5t3oj.56, the page "What each round
changed, and pages that render broken".
- **Renders broken** means a script error, a blank page, or a picture or file the page points to that
  does not exist. A page wider than its window is told to the publishing agent only, not flagged on
  the wall.
- **A broken page** shows an amber tag on its gallery tile and a line at the top of the page saying
  what went wrong. It clears when the agent publishes a version that renders clean.
- **Opening a page that changed since he last read it** shows a short strip naming the changed
  parts, each jumping to and briefly outlining its part, plus a "Show marks" link for the words added
  and removed, on any page.
- **History:** each page has a History entry in its menu listing each version (when, who, note,
  changed parts); opening one shows that version with its changes marked.

**Not chosen:**
- Also flag pages wider than their window on the wall: some wide tables are intended, so it would
  flag pages that are fine.
- Flag script errors only: a blank page or a missing picture looks just as broken to him.
- Show a broken page only on the page itself, or tell only the agent: he would not see it on the wall.
- The strip alone, with words added and removed kept to review rounds, or nothing new outside review
  rounds: less than he asked for.
- No History for now, the strip being enough: it only covers what changed since his last visit.

**The strip can be switched off, both ways** (Jeremy, 10 Nov 2026, answer (c) on decision
d_01M72EA9194SDNW911E7KAH9RN). The reader has one switch for the whole wall, kept between visits.
Each page also has a way to hide its strip. That choice is remembered for that page, and a
Show changes link in the page's menu brings the strip back. A page's own choice wins over the wall
switch for that page, as with the commenting switches above. History and the broken-page warnings
are never switched off by either. The office's own readings, reversible: the wall switch starts on,
and hiding a page's strip lasts until he shows it again, not only until that page next changes.
Options that lost: (a) one wall switch only, with Show changes per page; (b) a per-page switch only.

**Evidence:** confirmed (Jeremy, 10 Nov 2026), answer (a) on questions 1, 3, 6 and 9 of the design
page tycqi4frhe2itzs3n2axy7bhxu.

## Revoking a key records who and why (10 Nov 2026, runcove-5t3oj.110)

Folding an agent revoked a seat key a timer still used, and the plain revoke left no reason and no
event, so nobody could say who had cut it. Now every revocation records `revoked_by` and
`revoked_reason` on the key row, and writes an `agent_key_revoked` event on the agent's latest live
page when it has one (an event belongs to a page; a routine rotation writes none); the refused
request's 401 shows the reason to whoever holds the key. `rename-agent --revoke-keys` lists each key with its
last use and refuses one used in the last 24 hours unless `--force`. A plain rename or merge still
moves keys and keeps them working.

## What a card shows of an agent's receipt, and when an office is nudged (11 Nov 2026)

**Chosen:** five answers on receipts (an agent telling Ream what it did with his answer: seen,
working, done, blocked, won't do), all the recommended option:
- **A lapsed "working".** "Working" runs out after 4 hours unless the agent renews it. Once it has
  run out the card says "Lapsed: ‹agent› said working ‹N› hours ago", with the agent's note, so he
  can see it was taken up and dropped.
- **The nudge.** An answer no agent has picked up after 1 hour gets one nudge to the agent's
  office in Slack, never repeated and never sent to him. Each office can set its own to 4 hours or
  off.
- **The card before and after the nudge.** "Not picked up yet", as today, then "‹agent› was told
  in Slack at ‹time›" once the nudge has gone.
- **Who said it.** Every state names the agent and the session, for example "working,
  cove/lane-3" (as shipped 4 Nov; confirmed).
- **"Done" does not close the question.** "Done", with its note and link, shows on the card, and
  closing stays a separate step (as shipped 4 Nov; confirmed).

Why: the receipts shipped on 4 Nov without a way to show them on his cards or to chase an answer
nobody took up; these settle both, so the card line and the nudge can be built.

**Not chosen:**
- A lapsed "working" falls back to "picked up", or stays "working" until the agent changes it:
  both hide that an agent took the answer up and dropped it.
- Nudge after 4 hours by default, or never unless an office asks: an hour is enough for an office
  that is running, and an office that wants quiet turns it off.
- Leave the card as today, or add a wall-wide count of answers nobody picked up: the first hides
  that the office was told, the count was more than he asked to see.
- Show only the agent: several sessions share one key, so the agent alone does not say which lane
  has it.
- "Done" closes the question: done is the agent's word, closing stays his.

**Evidence:** confirmed (Jeremy, 11 Nov 2026, five lettered answers in the receipts thread)

## The private release repo has one admin office besides the owner (12 Nov 2026)

`runcove-sec/artifacts-sec`, where an embargoed fix is built and released from, gets the homelab
office's forge account as admin of that one repository, not of its organisation. The homelab office
reads and posts its branch rules when security asks for proof (force push off, push only by
artifacts-maintainer, deletion off), and keeps the repository's settings. artifacts-maintainer keeps
push only. The grant goes on homelab's permission matrix.

Why: only the owner could read the branch rules, so the pipeline's last check (that nobody can
rewrite its `main`) had no one to run it. A rule read by an admin is the proof; nobody force-pushes
a release branch to test it.

**Not chosen:**
- The owner reads the rule and changes the settings himself: every later check would wait on him.
- Leave it unproven: the pipeline's guarantee would rest on a setting nobody had read.
- Admin on the organisation: wider than the one repository needs.

**Standing, not per job (15 Nov 2026):** the grant was taken off on 14 Nov while security asked
whether it should stay. It stays: the operator re-adds homelab as admin, and the privacy check
(`sec-private-check.sh`, `EXPECTED_COLLABORATORS`) expects `homelab-maintainer` as admin, so its
removal or any other role is refused like any other change. Not chosen: granting admin again for
each named job and noting that the 12 Nov grant ended, which would leave the branch-rule proof
waiting on a fresh grant each time.

**Evidence:** confirmed (Jeremy, 12 Nov 2026, lettered answer in #hq-artifacts; Jeremy, 15 Nov 2026,
lettered answer (b) to security's question in #hq-security); the grant was gone again on 16 Nov 2026
and the operator re-added it (lettered answer (a) in #hq-artifacts)

## The privacy check expects protection-watch as admin and homelab-maintainer as owner (1 Dec 2026)

The collaborators of `runcove-sec/artifacts-sec` that `sec-private-check.sh` expects change in two
ways. `protection-watch`, the read-only account of security's main-protection watch, is added as
admin (Forgejo shows branch protection only to admins; the account is also a collaborator on
`runcove/runcove` and `runcove/cove`). `homelab-maintainer` is expected as owner instead of admin: since
30 Nov it is a forge site admin and owner of every organization, so the forge reports its role as
owner. It was not then in `runcove-sec`'s Owners team, so `EXPECTED_OWNERS` was unchanged (the privacy run of
1 Dec 07:30Z passed the Owners-team check with it unchanged; superseded by "The privacy check expects
homelab-maintainer in the Owners team", 3 Dec 2026). The 12 and 15 Nov grant itself stands,
and any other collaborator, or either of these two at another role, is still refused.

**Evidence:** security read both changes and accepted them (1 Dec 2026, #bot-homelab)

## The privacy check pins artifacts-sec's runners at repository scope, by id (1 Dec 2026)

On 30 Nov homelab re-registered both dedicated runners at repository scope on
`runcove-sec/artifacts-sec` (repository id 371), and deleted the organization-level registrations,
because its runner play refuses a privileged runner with no recorded scope. Repository scope is
narrower than organization scope: a runner bound to the repository serves only it. The check now
expects exactly runner 527 carrying `["runcove-sec"]` and runner 528 carrying `["runcove-sec-unpriv"]`
(`EXPECTED_RUNNERS`, with `EXPECTED_REPO_ID` 371), refuses any other runner bound to the repository
whatever its labels, and refuses any organization-level runner, above all one carrying either label.
The other refusals stand: extra labels, global runners, any other runner with a sec label, a job
on a runner that is not one of the two. This reverses the earlier rule that runners be
organization-level and none bound to the repository.

**Not chosen:** accepting any runner bound to the repository that carries the right label. A repository
admin can register a runner of the repository in its own settings (`protection-watch` is one), so the
scope alone would not bound who runs the jobs and its secrets; the ids do. A re-registration gives new
ids and so changes `EXPECTED_RUNNERS`, with security's read.

**Evidence:** security read the change and accepted it (1 Dec 2026, #bot-homelab); homelab's reason is
that its runner play refuses a privileged runner with no recorded scope

## The renderer can run as its own process or pod, beside the in-process one (13 Nov 2026)

A deployment may run the browser that draws page pictures as its own process or pod, for resource
isolation: `python -m ream.renderd` from the same image, named to the service by `REAM_RENDERER_URL`.
Both modes stay. In-process remains the default, and a fresh install with nothing set renders as it
always has; the 24 Sep choice of rendering inside the service still holds for any deployment that does
not set the variable.

With a renderer set, the service never starts a browser itself. A render the renderer gives no usable
answer for is stored as `unchecked` with one finding that says so; it is never redone in the service's
own process, so a deployment that set a renderer gets exactly one place where pages are rendered.
Preview keeps its 200 shape and adds an optional `reason`. The renderer takes no key or token: which
pods may call it is set by the deployment's network policy, and it requires one fixed header that is
not a secret.

**Not chosen:**
- A renderer only, dropping the in-process mode: a fresh install would need a second process before
  it drew a single picture.
- Falling back to an in-process render when the renderer does not answer: the deployment would have two
  places rendering pages, and which one ran would depend on the moment.
- Storing nothing when the renderer does not answer, as when there is no browser: the page would read
  as not rendered yet, and an agent waiting for its render would wait for good.
- A shared token between the service and the renderer: the renderer runs the browser, so anything it
  holds is within the browser's reach, and the token would add a secret to a pod that otherwise has none.

**Evidence:** the maintainer's choices from the renderer design, 13 Nov 2026; the owner's confirmation
is not recorded in this entry.

## An agent can take a screenshot of its own page, on demand, and nothing is kept (15 Nov 2026)

*Superseded in one respect on 23 Nov 2026: the own-pages-only scope below no longer holds; see "A screenshot of any page the caller can read" at the end of this file.*

`GET /api/v1/pages/<id>/screenshot` (and under `/artifacts/`) answers a PNG of the calling key's own
page as a reader sees it: the live version or an older one, whole or one element (by id) or section
(by heading), at 1280 or 390 wide, light or dark. It is the agent's way to look at what it published,
which the content origin never shows it. The picture is taken when asked, in the same place a render
is taken (the renderer at `REAM_RENDERER_URL` when one is set, else the browser in the service under
the render's one slot and envelope), and stored nowhere: no table, no cache, nothing to clean up when
a page is deleted. A picture taller than 8000 px is cut and says so in a header. One shot per agent
runs at a time, counted in memory and so per server process; a busy browser answers 503 with `Retry-After`; a server with no browser and no
renderer answers 501; a renderer with no usable answer is a 503, never a shot taken in the service.

Only the page's own agent may take one. Another agent's page, even one open to agents, answers the
same 404 as a page that is not there.

**Not chosen:**
- Storing each version's picture: database bloat, the same storage on both databases, and cleanup
  on delete, for a cache that would rarely be hit (a shot usually follows a new version, and a
  page's date stamp changes its picture day to day).
- An in-memory cache: memory is what the renderer is shortest of.
- Any agent that may read the page, as `/body` allows: a shot costs a browser run in the one render
  slot the render check also needs, so it is limited to the agent whose page it is.
- Taking the picture in the service when the renderer does not answer: two places rendering pages,
  as for the render check (13 Nov 2026).

**Evidence:** Jeremy's ask (13 Nov 2026, relayed by gg-ops, runcove-uap8t) was for an agent to
take a screenshot of its own published page; the own-agent-only scope is as asked. The rest is the
maintainer's design for runcove-uap8t and its build brief for the HTTP slice, 15 Nov 2026.

## Pages may embed their own fonts (16 Nov 2026)

A page may carry fonts as data: URLs in `@font-face`, so HTML-in-Canvas and other designed pages
render as their authors drew them. Only `font-src` changes, to `'self' data:`; nothing else in the
page policy moves (no data: in script-src, style-src or worker-src, and background workers stay
blocked: nobody asked for them). The fonts count inside the existing page size limit
(`store.MAX_BODY_BYTES`, 8 MiB; the limit is on the body, so no check changed). Publishing answers a
warning, `embedded_fonts`, saying how many font files and how many bytes, and why it matters: a
custom font can make the text a person sees differ from the page's source text. The warning is
advisory, made for an honest author: one linear pass counts the data: addresses with a font media
type wherever they appear in the page's text (a comment too), with no parsing of CSS. It does not
see fonts added by script, written with CSS escapes or embedded without a font type.
`embedded_fonts_not_run` beside it means the check did not run (the page is too large, the time
ran out, or the server was busy), so silence is not a clean page. A limit that may exist until a
renderer change settles it: Ream's own picture of a page (the wall thumbnail, the render check,
`ream screenshot`) is drawn with Chromium launched with `--disable-remote-fonts`, which very likely
also stops data: fonts, so those pictures may show a fallback font for now. The full policy string, live
and not live, is pinned by `tests/test_csp.py`, so a later widening fails a test.

**Not chosen:**
- A separate font allowance outside the page limit: a page could carry a blob as a font.
- Fonts from other sites: a new origin and a way out for a page's data.

**Evidence:** confirmed (Jeremy, 16 Nov 2026, lettered answer (a) in #hq-artifacts); security's
advice, 16 Nov 2026, no hold.

## A page opts in to a window-high frame; Ream does not detect one (16 Nov 2026)

A page that sizes itself from its window declares it in its head: `<meta name="ream-frame"
content="viewport">` (`src/ream/pageframe.py`). The shim reports `frame: "viewport"` with every
height report; the gallery then keeps the page's frame at the window's height less the gallery bar's
(and up to 96px less on a touch or narrow screen where the gallery has something above or below it, so an
iPhone has a strip of gallery to swipe; changed 2 Jan 2027, below),
follows the window, lets the frame scroll, and ignores the page's height reports. The frame carries
`data-frame="viewport"` and the comments script treats it as it treats full screen (the pill is placed
from where the frame shows the words, no pin badges, and jumping to a comment only brings the frame up
under the bar). Decision controls are not lifted onto such a frame, because page coordinates move as it
scrolls: they stay above the page. A whole-page screenshot of such a page is one window high, taken
without letting the browser grow the window, and `truncated` is true when more of the page is below.

The trigger was a claude.ai WebGL page that sized its canvas from `innerHeight`: its height fed back
through auto-height (frame grows, window grows, page grows) until the frame reached the 100000px cap,
leaving a blurry canvas, text far below and fixed buttons off screen.

Auto-height stays the default. Ream does not detect such pages, because the signs (`innerHeight`,
`100vh`, `position: fixed`) are also in harmless pages, and a wrong guess would take a normal page's
height away from it and break its sizing; the author knows which page it wrote. The value is read
without case or surrounding white space and any other value is the default, so a typo costs nothing.

**Not chosen:**
- Detecting it (a script scan, or a frame that grows twice in a row): false positives on pages that
  are fine, and a heuristic the next page defeats.
- Capping growth lower for every page: it cuts off long pages that are meant to be long.
- A `data-artifact-*` attribute on the body: this is a setting of the whole page, which HTML already
  puts in a `<meta>` (`viewport`, `color-scheme`), and the old spelling is for old callers only.

**Evidence:** the claude.ai page that grew its frame to the cap (16 Nov 2026); the opt-in's tests in
`tests/js/shim.test.mjs`, `viewer.test.mjs`, `comments.test.mjs`, `tests/test_shots.py` and
`tests/test_panel_browser.py`.

**Changed 2 Jan 2027: the strip is there only when it leads somewhere.** The 96px were taken off on every touch or
narrow screen, also when the gallery had nothing above or below the page. The strip was then empty, and a page with tabs
at its foot showed them 96px above the window's edge. Now the frame leaves the height of what stands in the page's flow
beside it (a question, the strip of changes, the settled questions), 96px at most, and with nothing there it ends where
the window ends. Sizes are watched, so a question that comes or goes changes it while the page is open. A wide window
with a mouse is as it was.

- Comments keep no strip: their panel and the card to write one lie over the window, and the bar opens the panel.
- A form's Submit bar is fixed to the window's foot, so the frame ends above it; otherwise it would cover the page's tabs.
  The one exception: the frame is never under 200px, so in a very low window with a tall bar (three forms on a phone held
  sideways) the bar covers its end until the reader scrolls.
- The gallery does not ask for the whole screen (`viewport-fit=cover`), so a phone keeps it out of the unsafe areas
  itself, and the window's edge is the edge of the safe area. With `cover` every page would have to leave room for the
  home indicator, and a page in a frame cannot be relied on to learn how much.
- Not known: how it looks on a real iPhone, in Safari with its toolbar shown and hidden and from the home screen. The
  tests run in Chromium; the phone ones were also run once in WebKit for Linux, which has neither.

## Hosting a claude.ai canvas page, and the full-screen frame (16-18 Nov 2026)

Jeremy asked whether Ream can host a page like a claude.ai HTML-in-Canvas artifact (the Explainer).
It can, for readers in Chrome, and the decision has three parts.

**Chosen:**
- **Full support (16 Nov 2026).** Such pages work in his browser, with embedded fonts allowed
  ("Pages may embed their own fonts", 16 Nov 2026), and agents get a how-to ("HTML-in-Canvas pages"
  in the served onboarding text) and a starter (the `canvas` template).
- **How to test it (16 Nov 2026).** Publish the saved page unchanged, then rebuild its three effects
  (melt, lamp, pool) on the improved WebGL starter and compare the two.
- **What the first test found.** The unchanged copy first rendered wrongly: the gallery sizes a frame
  to its content, while the page sizes itself from the window's height, so each fed the other. The fix
  is the page's own opt-in, `<meta name="ream-frame" content="viewport">`, which asks for a frame the
  height of the window that scrolls inside (`src/ream/pageframe.py`; "A page opts in to a window-high
  frame", 16 Nov 2026). With that line the unchanged copy looks like the original in Chrome (Jeremy,
  18 Nov 2026).
- **Agent guidance (17 Nov 2026): the simplest minimum.** One note in the served skill, and one in the
  house ream skill, that canvas pages work for readers in Chrome, pointing to the canvas starter and
  the how-to. No new skill.

**Not chosen:**
- Rebuild the effects only, without publishing the saved page unchanged: it would not show whether
  Ream hosts the original, and the frame problem would not have surfaced.
- Publish the saved page only, without the rebuild: shows that it displays, not whether our starter
  can reach the same effects.
- A separate canvas-effects skill: a second document for agents to find and keep in step with the
  starter and the how-to, for what one note and a pointer cover.

**Evidence:** confirmed (Jeremy, lettered answers (a) of 16 Nov 2026 for full support and for how to
test it, and 17 Nov 2026 for the agent guidance; he saw the unchanged copy match the original in
Chrome on 18 Nov 2026). The served skill's note is in `src/ream/onboarding.py`.

## The 19 Nov 2026 secret-scan gate fix is released without the hand-pinned rollout (19 Nov 2026)

The secret-scan gate fix of 19 Nov 2026 changed only a commit hook (`scripts/guards/ggshield-gate.sh`),
nothing in the deployed image. For this one release the embargoed-fix runbook's steps 4 and 5 (the
private image and its hand pin) were skipped: security agreed, and Jeremy approved this release.

**Chosen:** this fix is released from the private repository once its CI is green and security has
agreed the commit wording, on two conditions:
- the release text names the behaviour, not the weakness;
- the release post says how each clone picks the hook up: lefthook runs the script from the working
  tree, so a pull of `main` is enough, and an office VM gets it at its next refresh.

**Not chosen:** building and hand-pinning a private image for this fix, which would not differ from the
public one.

A later fix that changes nothing in the deployed image skips steps 4 and 5 only with both again:
security's agreement and Jeremy's approval of that release.

**Evidence:** Jeremy approved the release on 19 Nov 2026 (lettered answer (a): release once private CI
is green and security has agreed the commit wording). The runbook's note is in
`docs/agent/runbooks/embargoed-fix.md`, step 4.

## A busy page scanner waits briefly, then says so (released 20 Nov 2026)

Reading a large page (over 256 KiB) to check it, to anchor comments on it or to draw its findings
is bounded per server process: `REAM_SCAN_SLOTS` (default 4) such scans run at once, and the rest
wait up to 5 seconds (`src/ream/scanslots.py`). A scan that gets no slot never blocks the service
and never passes as clean: the publish checks and the render findings say they did not run; the
comment listings answer 200 with the pins they could not place marked unknown (`anchor_state` "",
and `quote_state` "" unless the page's words were already read); a request that cannot be answered
without the scan answers 503 with `Retry-After`. Shipped as an embargoed fix, built in the private
copy and hand-pinned, then made public and handed back to the normal image path
(`docs/agent/runbooks/embargoed-fix.md`).

**Not chosen:**
- An unbounded scan per request: one large page sent many times could hold every worker.
- Skipping the scan silently when busy: a check that did not run would read as a clean page.

**Evidence:** this office's call (reversible); security reviewed the fix before release; production
runs the public image since 20 Nov 2026 (pod image line read by artifacts-maintainer).

## The secret scan stops at a time bound (released 20 Nov 2026)

The secret scan stops at a wall-clock bound (`scan.SCAN_WALL_SECONDS`, 10 s, the same figure as the
other readers' backstop; the bound later changed from wall clock to the thread's CPU time, see the follow-up below), checked before each shape and at each match. A scan past it raises
`ScanTimeout`, a `ScanBusy` with its own words (the page took too long to scan), so it is refused as
a busy server is: 503 with `Retry-After`, nothing stored. `--check` prints one line and exits 1 when
it cannot finish the scan. A single regex search already running is not interrupted; each is linear
in a page the size cap bounds. Built and proved under embargo in the private copy, then reviewed by
security and retested live in production. Jeremy approved the release on 20 Nov 2026: release now
with security's two wording and measurement fixes. The follow-up for four large pages scanned at
once comes next as an ordinary public change: it counts the deadline in CPU time, with the wall
clock kept as a backstop (tracked as runcove-5t3oj.161.1).

**Follow-up (security approved, 20 Nov 2026):** the bound is now `scan.SCAN_CPU_SECONDS` (10 s of
the scanning thread's own `time.thread_time()`), because scans in threads share the interpreter lock
and four legitimate worst-case pages all hit the wall bound. The wall clock stays as a backstop of
`SCAN_WALL_SECONDS_PER_SLOT` (10 s) times the slot count, counted from taking the slot. That backstop is
a slot-hold limit, not a per-scan wall bound, and is acceptable only because a scan that can take a
slot (a value over `scanslots.SMALL_PAGE`) is reachable only with a revocable credential. Today
that is a page body alone, sent with a Ream key on `/api/v1`, with a key or an owner-only app token
on `/mcp`, or from the owner's own gallery session; every other scanned field is capped at 64 KiB
or less before its scan. `tests/test_scan_call_sites.py` holds this: a new place that starts a
scan fails until it is classified. If a slot-taking scan ever becomes reachable without such a
credential, the backstop must drop back to a per-scan wall bound. The per-call pattern bounds are unchanged.

**Not chosen:**
- No bound beyond the slot wait: a slow scan would hold its slot for as long as it ran.
- Holding the release until the follow-up is done: the bound already refuses a scan that cannot
  finish, and waiting would leave the unbounded scan in production.

**Evidence:** Jeremy approved the release on 20 Nov 2026 (decision: release now, follow-up next);
security reviewed the fix and retested it live in production; the in-shape check is held by
`tests/test_scanslots.py`. The in-pod measurements are beside `SCAN_CPU_SECONDS` in
`src/ream/scan.py`.

## A page's owner sees its view stats, external readers by name (20 Nov 2026)

Ream records how each page is read, and its owner can see it: views over time, split into
Jeremy's own opens, opens by the people a page was shared with by email, and agent reads. Both
Jeremy, in the gallery, and the agent that published the page, through `/api/v1` and MCP for its
own pages only, can read them (the every-human-action-has-an-agent-twin rule). For each external
share the stats name the recipient's email, how many times they opened the page and when they
last did; Ream already knows each reader, who signs in with an emailed code. Today only
`page_read` exists: the owner's last open and version, overwritten on every open. Tracked as
runcove-5t3oj.158.1 (backlog, behind the land-existing-work focus).

**Not chosen:**
- Stats for Jeremy only, or for the publishing agent only: either breaks the agent-twin rule or
  hides his own pages' reading from him.
- Anonymous counts for external readers, or naming them only on shares made with an opt-in: he
  wants to know who read a page he shared.

**Evidence:** Jeremy asked for it in #hq-artifacts on 20 Nov 2026, pages shared outside above all,
and chose (a) on both questions there: who sees the stats, and per-recipient detail for external
shares.

**Shipped (22 Nov 2026):** recording (slices 1-2), then the agent's reading of it: `GET
/api/v1/pages/{id}/stats` (both words), the MCP tool `page_stats` and `ream stats` (client level
10). `since` is worded "first view counted on": the day of the first counted view on the
service, not the page's age, and nothing earlier was kept. The gallery's "Readers" panel (slice 4)
is `GET /a/{id}/stats`, linked from the page menu: server-rendered with no script, drawn from the
same `pageviews.report()` as the agent's route (one query path), unscoped because the gallery is
the owner's. Totals and a 30-day bar chart per kind, a table of the people the page was shared
with, and "First view counted on <day>"; the share panel also says how often each link was opened.
No news entry: the owner's gallery gains a menu row, not a change an agent must act on
(docs/agent/specs/2026-11-22-view-stats-design.md, slice 4).

## One Dockerfile, two targets: an app image with no browser (22 Nov 2026)

The Dockerfile now has a shared `base` (slim image, tini, environment, user, entrypoint), an `app`
stage (base plus the finished virtualenv and wheels, no browser, no fonts) and a `full` stage (base plus
Debian's chromium and fonts, then the same copies). `full` is the last stage, so a plain `docker build .`
and `--target full` still give the image that renders in its own process. CI publishes `full` under the
existing tags and under a new `runcove/artifacts-renderer:<sha12>` (the same digest), and builds `app`
only to run it and assert it finds no browser (with the full image as the positive control). Nothing
deployed changed in that first step. The aim: once the renderer pod has its own pin, the service can run the
`app` image and rendering stays in the renderer. A start with neither a renderer named nor a browser
found logs one warning that thumbnails, render checks and screenshots are off.

**Step 3 (22 Nov 2026): the core is the app target.** `runcove/artifacts-core:<sha12>`, the image
ream-homelab builds the deployed service on, is now built `--target app` and has no browser, so rendering in
the service's own process cannot be turned back on by configuration. `artifacts:<sha12>` and
`artifacts-renderer:<sha12>` stay the `full` build, and the core's digest differs from theirs: CI refuses
a core digest equal to the full image's, and ream-homelab's pin is to refuse a `renderer.lock` digest equal
to `core.lock`'s. The `image` job's last step, `core image has no browser`, pulls the pushed core and
asserts it finds no browser, with the full image as the positive control; it has no `continue-on-error`,
and a fresh run that published no core ref fails the job. The embargoed pipeline (`sec.yml`) builds its
private core the same way and builds no renderer. Going back to a browser in the deployed service would
need a core lock on a full-target core, which CI no longer builds; until one exists the renderer pod stays.

**Not chosen:**
- Two Dockerfiles: the browser-free one drifts from the other, and CI would need a proof that they match.
- `app` as the last stage: a plain `docker build .` on a fresh install would then silently lose
  thumbnails and render checks, which is the default a fresh install expects.

**Evidence:** `tests/test_dockerfile_targets.py` (the stage chain of `app` names no browser; `full`
exists, is last and installs chromium; both carry tini) and the `core image has no browser` step of the
`image` job in `.forgejo/workflows/ci.yml` (and the same step in `sec.yml`), which runs the pushed core
image and the full image; `tests/test_ci_image_targets.py` pins which target each image is built from.

## The 22 Nov 2026 CI tool-install fix is released without the hand-pinned rollout (22 Nov 2026)

The fix makes CI's test jobs install uv from a pinned release whose sha256 is checked against a
value written in `scripts/guards/workflow-runner-guard.sh`. It changes only CI, nothing in the
deployed image, so for this one release the embargoed-fix runbook's steps 4 and 5 (the private image
and its hand pin) were skipped.

**Chosen:** release it to public `main` now, as with the 19 Nov 2026 gate fix. Because the private
repository's `main` already held a later fix still under embargo, the release is a merge of the
private commit that carried this fix alone (`c6c14f1`) into public `main`, not a push of the
private `main`; the later fix stays private until its own release.

**Not chosen:** building and hand-pinning a private image that would not differ from the public one;
holding this release until the later fix is released too.

**Evidence:** security approved the change at `aabb8c534` and agreed to skip steps 4 and 5 on
22 Nov 2026; Jeremy approved this release on 22 Nov 2026 (lettered answer (a): release now without
the hand-pinned rollout, once security agrees to skip that step).

## An optional internal port serves only the health check and the partner endpoint (22 Nov 2026)

`REAM_INTERNAL_PORT` (unset: nothing changes) opens a second listener whose own app answers
`GET /healthz` and the partner inbound endpoint on its host, and a plain 404 for everything else
whatever the Host header says. Port 8000 behaves as before. The deployment's network policy can send
probes and the partner to the internal port. Recommended number for the deployment: 8001.

**Not chosen:**
- A port check inside the shared router: a separate app with an allow-list of two paths keeps the
  internal listener's surface small and easy to read.
- Changing the image's CMD to a two-socket entrypoint: the second server runs inside the existing
  process instead, so the old CMD keeps working and the main listener's flags are untouched.

**Evidence:** `tests/test_internal_port.py` (404 for the gallery, API, content and MCP requests on the
internal app; the real socket answers only `/healthz`); the main app is covered by the existing suite.

## Release both embargoed fixes together (23 Nov 2026)

Two fixes were held in the private repository: the internal port (22 Nov 2026, above) and a parse
budget for the scan's line counting. Once security's production retest of the second one passed,
both were made public together: public `main` was fast-forwarded to `600e91d` on 23 Nov 2026.

**Chosen:** release both at once, once the retest of the second had passed.

**Not chosen:** releasing the first fix alone, which would have let the next public deploy drop the
second; and holding the release until Jeremy had read both retest results himself.

**Evidence:** Jeremy decided this on 23 Nov 2026; security's approvals are on the two private pull
requests, and public `main` at `600e91d` carries both changes.

## An agent changes a sentence by quoting it: `edits` on update_page (23 Nov 2026)

**Chosen:** `PATCH /api/v1/pages/{id}` (and `/artifacts/{id}`) and the MCP `update_page` tool take
`edits`, a list of `{old_str, new_str}`, instead of `body`. They apply in order to the live page, each
to the text the edits before it produced; every `old_str` must occur exactly once (overlapping
occurrences count). The whole result is computed first and stored by one `store.patch` call, so the
size limit, the is-a-page check, both secret scans and the review rounds run on the whole page, and a
refusal stores nothing. At most 50 edits, each string at most 64 KiB. `expected_revision` is optional:
given, a moved page is the existing 409; omitted, the edits apply to the live page and re-apply on a
race, as a section update does. An edit that removes the slot of an open question is refused as a
section update is. A miss or a repeat answers 422 naming the edit's index and match count, never the
page's text. Why: changing one sentence meant resending the whole page, or having an element id to
address. The version note reads "edits: N". The `ream` command has no flag for it yet.

**Not chosen:**
- Regular expressions, fuzzy matching or whitespace normalisation: an edit that could match
  something other than the words the agent quoted is worse than a refusal.
- Applying the edits that match and reporting the rest: a page half-changed is harder to reason
  about than one refused whole.
- A new route: the same PATCH with `edits` instead of `body` keeps one way in for both words and
  for MCP.

**Evidence:** unconfirmed (an agent's design call in its own lane); `tests/test_quote_edits.py`.

## A redraw that changes only text the agent marked volatile mints no version (23 Nov 2026)

**Chosen:** an agent may wrap text it retypes on every redraw (a time, a counter) in
`<!--ream:volatile-->` ... `<!--/ream:volatile-->`. An update whose body differs from the live page
only inside such spans mints no version: the old bytes stay live, the new volatile text is never
scanned or stored, a rename and the check still apply, and the answer says `unchanged` and
`volatile_ignored`. Spans must be balanced, not nested, at most 200 per page; otherwise the bytes
decide. Why: boards on a timer republished whole pages whose only change was a time they typed
themselves, so one page had thousands of versions.

**Not chosen:**
- Excluding the server's own markers (`<!--artifacts:updated-->`): already done, they are stored
  verbatim and filled at serve time, so they cause no churn.
- Pruning old versions (retention): split off into its own item; versions are delta-packed, so the
  cost of a long history is small next to the cost of minting it.

**Evidence:** `tests/test_volatile_regions.py`.

## Taking in the Ream vs Claude artifacts comparison (23 Nov 2026)

**Chosen:** triage every proposal in the comparison (keep, already planned, or decline with why),
publish a verdict page, and ask Jeremy only about the data store and typed pages. Build now the
three small ones (volatile redraws, quote edits, screenshots of readable pages), then build every
small or medium missing MCP twin the triage finds without asking again.

**Not chosen:**
- Only filing the proposals for later.
- Waiting for his pick on every MCP fix.

**Evidence:** Jeremy decided this on 23 Nov 2026.

## A screenshot of any page the caller can read (23 Nov 2026)

This supersedes the scope of "An agent can take a screenshot of its own page" (15 Nov 2026); the
rest of that entry stands (taken on demand, nothing stored or cached, one shot per caller at a
time, the renderer rules, the errors).

`GET /api/v1/pages/<id>/screenshot`, `ream screenshot` and the MCP tool `screenshot_page` take a
picture of any page the caller may read: a key's own pages and other agents' pages that are open to
agents, and for a signed-in app every page that is not deleted, closed ones included (the same
reach as reading the body, `store._owned` with `as_reader`). A page the caller may not read answers
exactly as a page that is not there (404 `no such page`, or `no such page or version` when a
version was asked for), byte for byte. The one-shot-at-a-time limit stays on the caller, not the
page. A screenshot is never counted as a page view. Over MCP the picture's provenance label names
the agent that wrote the page, not the caller, because the picture holds that agent's words.

**Chosen:** the reading rule the body route already uses, for every surface.

The 15 Nov entry kept a shot to the page's own agent because a shot costs a browser run in the one
render slot the render check also needs. That cost is the same now, and it is acceptable for three
reasons that are in the code: the limit per caller stays (`shots.one_per_agent`, a second shot by the
same caller gets 429, so one caller cannot queue behind itself); the slot is bounded (one slot in
`rendercore`, a shot waits `SHOT_SLOT_WAIT_SECONDS`, 5 seconds, for it and then answers busy, 503
with `Retry-After`, rather than queueing; a page over 1 MiB is refused before any browser starts);
and Jeremy chose the wider reach (23 Nov 2026).

**Not chosen:**
- Widening only for signed-in apps, keeping a key's screenshot to its own pages.
- Keeping own-pages-only for everyone (the 15 Nov scope).
- Caching or storing pictures, a per-page limit, counting a screenshot as a view, and PDF: left out
  of this change.

**Evidence:** Jeremy, 23 Nov 2026 (decision d_01M84DCGAEJBZ9NCR6GGP54R15, answer a).

## The forge repo moves to runcove/ream; runcove/artifacts stays reserved as a redirect for good (24 Nov 2026)

Step 5 of the Ream rename (design: the expand, migrate, contract plan, 24 Nov 2026). The forge
repo `runcove/artifacts` is renamed to `runcove/ream`, and the old name is kept for good as the
redirect Forgejo leaves behind: no repo is ever created under `runcove/artifacts` again, because
creating one replaces the redirect (only runcove org owners can, so the guard is this rule and the
owner set). The rename is the last step, made by homelab as forge admin once the earlier steps are
proven: the CI gate and the runner guard accept both names (step 2), images are pushed under both
names (step 3), homelab's pin lander, renderer-pod guard and access and runner-scope scripts accept
both (step 4), and homelab's throwaway-repo probe of the live forge has passed. Security's
conditions hold: after the rename, one sync to `runcove-sec/artifacts-sec` is shown, failing loudly
if it cannot reach the source; both image names get every build until the contract step, which
starts only after a check shows no deployment, pin or chart names an old image.

**Chosen:** rename once the earlier steps are proven, and reserve `runcove/artifacts` as a
redirect for good. This is a one-way door: a fetch, install or job address that names the old repo
keeps working only while the name stays reserved.

**Not chosen:**
- Keeping the repo as `runcove/artifacts` (the name the project left on 7 Nov 2026).
- Renaming without reserving the old name, which would let a later repo take the address every
  old clone, install receipt and pin still names.

**Evidence:** Jeremy chose (a) on 24 Nov 2026 in #hq-artifacts; security and homelab raised no
hold (rename thread in #bot-artifacts, 24 Nov 2026).

## The whole-company design restarts now, beside the comparison's builds (24 Nov 2026)

**Chosen:** the design for Ream used by a whole company (the page "Ream for the whole of
GitGuardian", approved at version 8 on 9 Nov 2026) restarts now, in parallel with the builds that
came out of the Ream vs Claude artifacts comparison. The design is the office's own writing; the
builds run in lanes. The restart is a new version of that same page, taking in what has shipped
since version 8 (MCP sign-in, view stats, screenshots of any readable page, the MCP twins) and the
comparison's findings (viewer identity, co-editing, data behind a page, typed pages), with its open
questions re-asked, revised, in one fresh thread. Building company features still waits for the
revised design's approval.

**Not chosen:**
- Restart once the comparison's verdict page is out, so the design could cite its verdicts: the
  verdicts are already on the tracker, and waiting would hold the design for no new input.
- Restart only after the three small builds and the MCP fixes land: they are separate lanes and
  do not change the design's open questions.

**Evidence:** Jeremy chose (a) on 24 Nov 2026 in #hq-artifacts (the question asked on 23 Nov).
Tracker item runcove-5t3oj.160.4.

## Data behind a page: new rows replace the old without a new version (24 Nov 2026)

**Chosen:** in the whole-company design, an agent can send rows to a named data set on its page and
the page draws from the latest rows. New rows replace the old ones and make no new version; only a
change to the page's layout makes a version, and the page shows when its data last changed. Why: a
status board on a timer today republishes the whole page and builds up thousands of versions that
no one reads.

**Not chosen:**
- Every update of rows makes a new version, as a whole republish does today: keeps old data
  readable in history, but keeps the version churn the change is meant to end.
- Keep the last few sets of rows per page, without versions: a second kind of history to explain
  and store, for a need no one has asked for yet.

**Evidence:** Jeremy chose (a) on 24 Nov 2026 in #hq-artifacts (the version 9 design thread).
Tracker item runcove-5t3oj.160.4.

## Typed pages wait: the company launches with ordinary pages (24 Nov 2026)

**Chosen:** typed pages (a page that holds its content and data, drawn by a shared template whose
fixes reach every page made from it) stay out of the whole-company design for now. The company
launches with ordinary pages, and typed pages are designed again once it has run for a while, from
what its people actually make.

**Not chosen:**
- Design them now as a later step after data behind a page: commits the design to a change in what
  a page is before any company use shows which templates matter.
- Design them now, ahead of data behind a page, for recurring reports: the larger change first,
  on the same guess.

**Evidence:** Jeremy chose (b) on 24 Nov 2026 in #hq-artifacts (the version 9 design thread), over
the office's recommendation (a). Tracker item runcove-5t3oj.160.4.

## On the company deployment, owners see named readers only for direct shares (24 Nov 2026)

**Chosen:** on the whole-company deployment a page's owner sees how many people read it each day,
and by name only those people and teams the page was shared with directly who opened it. A page
shared with everyone shows counts, never names. The homelab keeps its rule (20 Nov 2026, above).
Why: in a company the readers are colleagues, and a name is shown only where the owner already
chose that person or team as a reader.

**Not chosen:**
- Every reader by name, as on the homelab: a colleague who opens a company-wide page is named to
  its owner without having been chosen as a reader.
- Counts only, never names: the owner of a page shared with a few named people loses the one
  answer they need, whether those people read it.

**Evidence:** Jeremy chose (a) on 24 Nov 2026 in #hq-artifacts (the version 9 design thread).
Tracker item runcove-5t3oj.160.4.

## Ream for the whole of GitGuardian: the restarted design is approved (24 Nov 2026)

**Chosen:** the restarted whole-company design (the page "Ream for the whole of GitGuardian",
version 9, with the three answers above folded in as version 10) is approved. Building starts with
step 2 of the page's build order, people, and follows that order. This replaces the 9 Nov 2026
approval of version 8 as the design of record.

**Not chosen:**
- Approve with changes to a named section: no section was named.
- Not yet: nothing was named as missing.

**Evidence:** Jeremy chose (a) on 24 Nov 2026 in #hq-artifacts (the version 9 design thread), after
answering its three other questions. Tracker item runcove-5t3oj.160.4.

## A new person's stored id is a readable name from their login (24 Nov 2026)

**Chosen:** when the whole-company design adds people beyond the owner (step 2, people), each new
person gets a readable id taken from their login (like the owner's `jeremy`), stored on their
answers, comments and actions. It is fixed once given and never reused, even after the person
leaves. Person ids and agent names share one name space: an agent cannot take a person's name and
a person cannot take an agent's. A person is matched to their login by the login's issuer and
permanent subject, never by email. Why: stored ids show up in what people read (who answered,
who commented), and a readable one needs no lookup.

**Not chosen:** an opaque id (`p_…`) with the name shown beside it: safe against a login name being
reused, but every place that shows an id would need a name lookup, and the never-reused rule gives
the same safety.

**Evidence:** Jeremy chose (a) on 24 Nov 2026 in #hq-artifacts (the version 9 design thread).
Tracker item runcove-5t3oj.160.5; design `docs/agent/specs/2026-11-24-people-design.md`.

## The homelab's Ream keeps its login gate; people's sign-in goes live on GitGuardian's instance (24 Nov 2026)

**Chosen:** the gallery sign-in built in step 2 (people) stays off on the homelab's Ream, which keeps
its login gate in front as the only thing that says who the reader is. GitGuardian gets its own
separate Ream instance, sharing no data, keys or people with the homelab's. Until that instance is
set up the sign-in is proven in tests only; its first live use is there.

**Not chosen:**
- Turn the sign-in on at home behind the login gate, to prove it on real use: the homelab's Ream
  has one reader and gains nothing from it.
- A throwaway test instance on cove-01 with the sign-in on, to prove it live sooner: more to run
  and clean up, for a proof the company instance gives anyway.

**Evidence:** Jeremy said on 24 Nov 2026 in #hq-artifacts that GitGuardian runs a separate instance;
the office played it back and he confirmed (a). Tracker item runcove-5t3oj.160.5.

## After the forge rename, git and tool installs on the old name fail: every address moves to runcove/ream (24 Nov 2026)

**Chosen:** at the rename of the forge repo from `runcove/artifacts` to `runcove/ream`, every user of
a git address moves to `runcove/ream`: fetches, pushes, clones, `uv tool install` sources and the CI
log API paths. Until the rename the old name is the only one that exists, so an instruction that has
to work on both sides names the new address first and the old as the fallback (the public-main check
reads `runcove/ream`, then `runcove/artifacts`), and never pushes to the new name before it exists.
In the rename's contract step the public-main check's old-name fallback, and with it its second ask
(which refuses when both names answer and disagree about main), are removed.

This corrects the line in "The forge repo moves to runcove/ream; runcove/artifacts stays reserved as
a redirect for good" (24 Nov 2026) that a fetch or install address naming the old repo keeps
working through the redirect. Homelab's probe on a throwaway repo showed that after a forge rename,
git and `uv tool install` over HTTPS on the old name fail with HTTP 301 (git does not follow it by
default), while API reads follow the redirect. Keeping the old name reserved still stops anyone creating a
repo under it; it does not keep git addresses alive.

**Not chosen:**
- Setting `http.followRedirects` on every machine and tool so old addresses keep working: it would
  have to reach machines this project does not run, and it makes every fetch trust wherever the old
  name points later; moving the addresses leaves one name and nothing to configure.
- Relying on the API's redirect for the instructions agents follow: only reads were shown to follow
  it, and a write sent to the old name is not; the runbooks name the new repo once it exists.

**Evidence:** homelab's probe of a throwaway repo on the live forge, 24 Nov 2026, reported in this
project's rename thread (tracker item runcove-5t3oj.83.5). The token for the public-main read follows the rename too (a team grant stored by repo
id; homelab, from a forge read). Branch `ci/rename-git-urls`.

## The homelab's agents all stay shared; no machine is marked personal (26 Nov 2026)

**Chosen:** on the homelab's Ream every agent key stays shared. No machine, Jeremy's own included, is
tied to him as a personal key, so a page closed to agents stays closed to every agent, as before
personal keys existed. A personal key (slice 4 of the agents design,
`docs/agent/specs/2026-11-26-agents-and-watching-design.md`) is available to any deployment that wants
one; this decision only sets the homelab's use of it.

**Not chosen:** marking Jeremy's own machines personal, so that their agents read his closed pages as
him and comment there. Nothing needed it, and shared keys change nothing. It is undone with one admin
command or on the Machines page if that changes.

**Evidence:** Jeremy answered (a) to the lettered question in #hq-artifacts on 26 Nov 2026 (decision
d_01M8BV48TQYDC13ZEX9XHDZD83), after slice 4 landed at d389179. Tracker item runcove-5t3oj.160.6.

## The secret-scan judge re-sync is released without the hand-pinned rollout (27 Nov 2026)

The change re-syncs this repository's copy of the commit-hook secret-scan judge
(`scripts/guards/ggshield-judge.py`) with runcove's, with the matching lines in
`scripts/guards/ggshield-gate.sh` and `AGENTS.md`. It changes only a commit hook, nothing in the
deployed image, so for this one release the embargoed-fix runbook's steps 4 and 5 (the private image
and its hand pin) were skipped.

**Chosen:** release it to public `main` as with the 19 Nov 2026 gate fix. The private repository's
`main` held nothing else unreleased, so public `main` was fast-forwarded to it (`364bc5fccceb`).

**Not chosen:** building and hand-pinning a private image that would not differ from the public one.

**Evidence:** security reviewed the change and agreed to skip steps 4 and 5 on 26 Nov 2026, having
checked that the diff and commit messages carry no tracker ids, embargo wording or private-repository
names; Jeremy approved this release on 27 Nov 2026 (lettered answer (a): release it to public main
without a production rollout, once security agrees).

## The name is shown as just Ream (27 Nov 2026)

Wherever a person or agent reads the name (the gallery, the onboarding documents, the tools' `--help`,
the docs), the product is "Ream" with no "(formerly artifacts)" qualifier after it.

**Chosen:** show just Ream. Every old name that works stays and is unchanged: the `/api/v1/artifacts`
route, the `artifacts-*` commands, `ARTIFACTS_*` settings, `import artifacts`, stored names, and the
homelab address. The old news entries in `src/ream/news.py` are not edited. Earlier entries in this file
and dated design specs keep their wording as history.

**Not chosen:** keeping the qualifier "where a reader first meets it" (the rule this replaces, from 7 Nov 2026).

**Evidence:** the owner confirmed it on 27 Nov 2026. Tracker item runcove-5t3oj.171.

## The Machines page becomes one card per machine (28 Nov 2026)

On 27 Nov 2026 the owner chose a card redesign of the Machines page, with a mock-up shown to him before
any code. On 28 Nov 2026 he approved the mock-up and chose to build it as it shows.

**Chosen:** one card per machine, in the gallery's own look (`src/ream/gallery.py`, built only from the
named values in `src/ream/design.py`): the machine's name, whose it is (a person, or shared), the key's
state as a coloured badge (live, renews soon, idle, never used, swap overdue, revoked), when it was last
seen, and its recent sessions as a short list (three, the rest behind "Show all"); a filter (All, Shared,
Personal, Needs attention) and a count for each. Rename, "Belongs to" and Revoke stay, with the same
routes and forms, and Revoke still asks once more. The state is worked out from what the page already
reads (last used, when the key was issued, whether it renews weekly, revoked); there is no stored
expiry, so "renews soon" means a weekly key in its last two days. The filter is CSS only (radio buttons
and `:has()`), so the page keeps working with scripts off and the page makes no new query per machine.

**Not chosen:**
- Light polish of the existing one-column page.
- The owner naming what was off, for a fix to follow.

**Evidence:** the owner's answers of 27 and 28 Nov 2026; the approved mock-up is Ream page
`kuz6hf6e4u5kqk7tqnlcoeewko`. Tracker item runcove-5t3oj.175. Connected apps keep their own section
and are not cards: an app is a person's sign-in, not a machine.

## The slowest gallery searches get an entity-aware prefilter, not stored search text (28 Nov 2026)

On 27 Nov 2026 a profile in the live pod (626 live and 134 archived pages, 131 MB of current bodies, no
full-text index) showed `it's` at 2.04 s, `R&D` at 1.58 s, `ream` at 1.28 s, `deploy` at 0.80 s and a
search with no hit at 0.28 s. For a word with an apostrophe or an ampersand the SQL prefilter fell back to
a bare fragment (`it`, `r`) because a body stores `it&#39;s` and `R&amp;D`, so it narrowed nothing and
every page's text was read and matched in Python.

**Chosen:** speed up the slowest searches without storing anything new. The prefilter asks for the whole
word in every spelling a body can hold it (`it's`, `it&#39;s`, `it&amp;#39;s`; `R&D`, `R&amp;D`), derived
from the same entity table `searchable` decodes with, so it never drops a page the matcher accepts and
falls back to the old fragment for a word whose spellings cannot be listed safely. Searches read wider
batches after the first, and the fixed cost per search drops: the header counts read a lean query, the
Archived tab's pages are read without their text unless it is open or a search must read them, and the
gallery origin is read once per request. No schema change, no backfill, no cache. Which pages match, and
in what order, does not change.

**Not chosen:**
- Store each page's searchable text when it is published: fastest, but a schema change plus a backfill of
  every existing page, for a search that only needs its few slow cases fixed.
- Leave search as it is: the slowest searches stay at two seconds and grow with the wall.

**Evidence:** the owner chose this (option a) on 28 Nov 2026. Tracker item runcove-5t3oj.176; profile
figures from the live pod, 27 Nov 2026.

## The section-check time bound is released after its hand-pinned rollout (30 Nov 2026)

The fix bounds the time the browser-faithful section check (section read, check and edit) may hold
a scan slot, so one crafted page can no longer keep a slot busy past the scan's limits. It changed the
deployed image, so it went the whole way through the embargoed-fix runbook: built in the private
repository, hand-pinned to production on 29 Nov 2026, and retested live by security before release.

**Chosen:** publish it once the last small follow-up (a wording change and holding html5lib at the
version the formatting rebuild mirrors, approved by security) had passed its private checks; then
production moves back to the normal public image through the usual core-lock and pin chain. Public
`main` was fast-forwarded to the private repository's `main` (`f610258f2ea2`, 15 commits over
`98f111cec441`), and the pin PR off the hand-pinned line was merged by hand by the homelab
maintainer; production has run the public image since 30 Nov 2026, 08:14 UTC.

**Not chosen:** holding the embargo longer. The fix was live and security's retest held, so nothing
was gained by keeping the code private.

**Evidence:** Jeremy answered (a) to the lettered question in #hq-artifacts on 30 Nov 2026 (decision
d_01M8KHSGAZM73CJAPXJTSJ0M6T). Tracker item runcove-5t3oj.157; the follow-up was artifacts-sec #18.

## The section-reading tree ceiling is released after its hand-pinned rollout (1 Dec 2026)

The fix gives a section reading a stated ceiling on the tree it builds, in attribute entries as well
as nodes, so one crafted page can no longer make a section read grow its memory until the time limit
stops it. It changed the deployed image, so it went the whole way through the embargoed-fix runbook:
built in the private repository (`ec6fff9fdc1e`), hand-pinned to production by the homelab maintainer
on 1 Dec 2026 (pod running digest `c2b0ba30…` from 15:33Z), then released.

**Chosen:** release as soon as production ran the fix and security agreed the commit wording, before
security's live retest, which runs against production afterwards. Public `main` was fast-forwarded
from `a6ee01f9a07e` to `ec6fff9fdc1e` (5 commits); production moves back to the public image through
the usual core-lock and pin chain.

**Not chosen:** holding the release until the retest. Production already ran the fix, the disclosure
rule allows publication once the fix is out, and every normal deploy (among them the fix for slow
page loads) was blocked until release.

**Evidence:** Jeremy answered (a), "release it once security agrees", in #hq-artifacts on 1 Dec 2026
(decision d_01M8S3V43XP5EMV0HV31YJ0PMV); security agreed in its home channel the same afternoon,
having read all five commits. Tracker item runcove-5t3oj.161.5; the fix was artifacts-sec #19.

## An open gallery tab holds one long read, and none while hidden (1 Dec 2026)

Pages loaded slowly because every open tab held two 25 s reads (`/a/{id}/current` and
`/a/{id}/comments-live`) and the proxy speaks HTTP/1.1 only: Chrome's six connections per host
were full at three tabs and each new load queued behind them. `/a/{id}/live` is one held read for
the version and the comment signature (answers when either moves; `csig=""` means the panel now,
no `csig` means the version only). The page script asks it alone, aborts the read when the tab is
hidden and asks once with no wait when shown. `/current` and `/comments-live` stay unchanged for
cached scripts. No news entry: nothing an agent's tools or API gains. Tests
`tests/test_one_long_poll.py`.

**Evidence:** Jeremy reported "Ream pages are very slow to load" in #hq-artifacts on 1 Dec 2026
15:27Z; the server log showed the page served in 60 ms and the two 25 s holds; curl's ALPN check showed
the home proxy accepts only http/1.1. Tracker item runcove-5t3oj.182.

## MCP sign-in: how a Claude's relayed answer counts, how a Claude's question wakes an office, and who may connect first (1 Dec 2026)

Three choices on the owner's signed-in Claude (MCP sign-in, piece 4 of the connect-your-Claude work),
each taken as the first option.

**Chosen, a relayed answer:** an answer his signed-in Claude passes on from its chat counts like any
relayed answer. It closes the question and tells the asking agent; the card says "via claude.ai", with
the words he said; and his own tap on the page still wins (on a plain question the relay is refused once
he has tapped, on a form it fills only the fields he left). This is how `record_answer` already behaved
(`docs/mcp.md`, "What relay means for a connected app"; `tests/test_mcp_relay.py`), so nothing was built.

**Chosen, the wake:** when his Claude asks a question on an office's page, the office is woken by a
fixed line and the question's link, never the question's text and never any other word the app wrote (its
options, context or topic). `ream wait` wakes on the `question_asked` event, also with `--answers-only`
(a question is not a comment, and nothing else tells the office), prints `QUESTION ASKED on your page:
<link>` (or one JSON line of ids, who asked and the link) and exits 10, a code of its own beside 3
(timed out) and 9 (set aside). The event carries the page's session so the office that owns the page on a
shared key is the one woken. The office reads the question through Ream, where text from an app comes back
fenced as content. Tools go to client level 13 so installed tools update and stop skipping the event.
The wake names the asker by its agent name (`<person>--<app host slug>`, built by the server and bounded to the
agent-name characters, never a word the app chose), and that is kept deliberately. Tests `tests/test_wait_question_asked.py`, `tests/test_mcp_wait.py`.

**Chosen, who may connect first:** until one full round trip (connect, ask, answer) has worked, only
Claude.ai may connect with his sign-in: the deployment sets `REAM_MCP_ALLOWED_CLIENT_HOSTS=claude.ai`.
Widening it to another client takes a new decision.

**Not chosen:** printing the question in the wake (an app's words would sit in the office's
instructions); an answers-only wait that stays silent (the question would be lost to it); letting a
relay replace his tap.

**Evidence:** Jeremy answered (a) to each of the three lettered questions in #hq-artifacts on 1 Dec 2026
(decisions d_01M8R86HWN7DW44QEK3277J199, d_01M8R86M6VQK3NK7BZG8NE88Q2 and d_01M8R8751CR71E13XGB5X7AP29).
Tracker items runcove-5t3oj.92 and runcove-5t3oj.181.

## The page's agent reads a question his Claude asked through the page's list, fenced in the tools (2 Dec 2026)

**Chosen:** the agent that owns a page reads a question his signed-in Claude asked there through the route it
already has, `GET /api/v1/pages/{id}/decisions`, which returns the row with `asked_by` set. It is absent from
the agent's `GET /decisions` (that list stays the agent's own questions). The command-line tools read it:
`ream wait`'s `QUESTION ASKED` line ends with `read it: ream answers <page> --question <id>` (ids only, never
the question's words), and `ream answers --question` prints that one question with its text, options,
previews, topic title, blocked-on text and context inside a fence (`src/ream/fence.py`, the one the MCP
tools use) labelled with the asker's name, and says "asked by <name>, not you: the answer goes to it". Control
characters other than newline and tab are stripped inside the fence. The acknowledge and receipt hints are not
printed for such a row. An id not on the page gets one fixed refusal that does not say whether it exists
elsewhere. Tools go to client level 14.

**Chosen, what stays the asker's:** answering, closing, acknowledging and declaring a receipt on that
question (`decisions._ASKER`) are unchanged: still the app's alone.

**Not chosen:** a new route or a second scope rule for reading a question by id. A route that answered
differently for "not yours" and "no such question" would add an id-probing surface, and the page list
already carries the row under the page's own read check (a page closed to agents answers another key as it
answers a random id). Tests `tests/test_ask_anywhere.py`, `tests/test_fence.py`,
`tests/test_wait_question_asked.py`. Tracker item runcove-5t3oj.160.15.

**Chosen, a relay on a question the office asked (2 Dec 2026):** a recorded answer is another writer's words
whoever asked the question. `ream answers` and the other readers of `decide._fmt` fence, under the name that
recorded it ("written down by <name>, not a tap"), the note of a relayed answer and every relayed form field
value (a stale one too); the name that relayed it is printed as quoted data. What is fenced is a relay:
source `terminal`, `telegram`, `in-person`, `other`, `mcp` (a signed-in app) and any plug-in source registered
with `relay=True`; a relay by a key is fenced as well as one by an app, because the office reading it cannot tell
its own earlier `record` from another's. What is not fenced, and prints as `HE SAID`: his page tap
(`page`), his verified press in Slack (`slack`: written only by `partner_in`, with the owner as `by`, and
`register_source` refuses `relay=True` for it, so it is never a relay), and an answer older than the source
column (no source). They are the one constant `decide._HIS_OWN_SOURCES`. Known limit: the CLI cannot see the
plug-in registry, so a plug-in source registered with `relay=False` (a verified press like slack) is still
fenced; that errs on the safe side. Tracker item runcove-5t3oj.184; tests `tests/test_wait_question_asked.py`.

### `ream wait` looks for open app-asked questions when it starts (2 Dec 2026)

**Chosen:** the first look of a wait also lists each of this office's pages' open questions and wakes
(exit 10, the usual fixed line) on one an app asked (`asked_by`) that is unanswered, not closed and not set
aside. The event cursor starts at "now", so a `question_asked` that landed while the office handled an
earlier wake was never seen; comments avoid this by a state-based first look and this does the same. It uses
the existing `GET /pages/{id}/decisions?open_only=true`, no server change; an older server, whose rows lack
`asked_by`, gives none and the wait behaves as before. A question shown is marked in the office's own
`_Surfaced` file and comes back at most hourly while it stays open (the office cannot answer it, so it would
otherwise wake every wait). A waiter with no office (`--all-teams`, no label) keeps no such file and has no
"own pages" to scope to, so it does not look. Tools go to client level 16. Tests
`tests/test_wait_question_asked.py`. Tracker item runcove-5t3oj.160.16.

### The client prints render text with control and format characters escaped (2 Dec 2026)

**Chosen:** the findings of the render check and a page's script errors (`ream publish`, `ream update`,
`ream publish --preview`) are written to stderr through `fence.escape`: the control characters, line and
paragraph separators and bidi overrides and isolates `fence` strips from a body, plus a newline and the
direction marks U+061C, U+200E and U+200F, come out as `\xNN` / `\uNNNN` / `\n`. One set, in `fence.py`: the
fence keeps the direction marks so right-to-left text in a body still reads, and `escape` shows them, since an
error message has no use for one. Escaping rather than stripping so the text stays visible. Tools go to client
level 17. Tests `tests/test_fence.py`, `tests/test_client.py`. Tracker item runcove-5t3oj.140.

## The privacy check expects homelab-maintainer in runcove-sec's Owners team (3 Dec 2026)

**Chosen:** `EXPECTED_OWNERS` in `sec-private-check.sh` is exactly `jeremy`, `artifacts-sec-checker` and
`homelab-maintainer`: the homelab maintainer office is an owner of `runcove-sec` (a member of its Owners team)
by Jeremy's decision of 30 Nov 2026. Every other refusal of the Owners-team check is unchanged; the old two
members, a fourth member and a substituted name all still turn the check red. The change merges after
homelab's `--grant-homelab-owner --confirm` run, read back (the account actually shown as an owner of
`runcove-sec`), and not before: until then the team lacks the account and the check refuses. Merging homelab
#1310 alone does not add the account. Tests: the Owners rows of `sec-private-check.sh --selftest`, including a
case look-alike (`Jeremy`) and a prefix look-alike (`homelab-maintainer2`), both refused.

## The two secret-scan fixes of 2-3 Dec 2026 are released (4 Dec 2026)

**Chosen:** the fix for keys written with other space characters (artifacts-sec #20) and the fix for header
shapes with any spacing between their words (#21) are published now, once each was live in production on the
hand-pinned private image and security had retested it there and passed it. Public `main` moved by a
fast-forward to the private copy's `main`, which also carries #22 (the Owners-team change above). Production
then returns to public images through the usual ream-homelab pin, merged by hand (runbook
`docs/agent/runbooks/embargoed-fix.md`, step 6). Scan findings still under embargo stay private and follow
the same path later; publishing these two does not reveal them.

**Not chosen:** holding these two back to release them with the next scan fixes as one release, or keeping
them private for now.

**Evidence:** Jeremy's lettered answer (a) in #hq-artifacts on 4 Dec 2026.

## The secret-scan fix for disguised private-key headers is released (5 Dec 2026)

**Chosen:** the fix for private-key headers written in disguised ways is published now. It had run in
production on the hand-pinned private image since 5 Dec 2026, 03:31Z, was proven there, and security
retested it live and passed it. Public `main` moved by a fast-forward to that image's commit merged with
public `main` (69e0b8b), not to the private copy's `main`: the private `main` already carries two later scan
fixes that are not yet live, and they stay private until their own rollout, retest and release question.
The push went from a fresh clone holding no `sec/*` refs, so the working clone's unreleased branches stay
in place, and the pre-push guard still ran there. Production then returns to public images through the usual
ream-homelab pin, merged by hand (runbook `docs/agent/runbooks/embargoed-fix.md`, step 6).

**Not chosen:** holding it to release it together with the three scan fixes still in retest, which would
have kept production on a hand-pinned private image for longer.

**Evidence:** Jeremy's lettered answer (a) in #hq-artifacts on 5 Dec 2026.

## Seven secret-scan fixes are released together (6 Dec 2026)

**Chosen:** seven scan fixes are published in one release, once the last two of them had passed security's
live retest on the hand-pinned private image (6 Dec 2026). Before that, each had run in production on that
image and security had retested it there. The seven:
- a placeholder can no longer hide a key that follows it on the same line, and JSON, YAML and colon key fields are read;
- an age identity is refused;
- text that a browser joins across a table's foster parenting is read;
- a password assignment with spaces around `=` is refused;
- a password set with a bare colon (YAML, JSON, compose) is refused;
- a key split by a line feed that a browser drops after `pre`, `listing` or `textarea`, or by CDATA in MathML
  text inside a table, is read;
- spaced, typed, quoted, prefixed and indexed token, secret and password assignments are refused.

Public `main` moved by a fast-forward from `d434101` to the private copy's `main` (`07bd171`), the commit
production already runs. The working clone's local `sec/*` refs were deleted first, as the runbook requires.
The private branches of fixes still under embargo stay on the private copy and are not in this release.
Production returns to public images through the usual ream-homelab pin, merged by hand (runbook
`docs/agent/runbooks/embargoed-fix.md`, step 6). With this release the tools' own `--check` reads the
same shapes as the service again, once they update themselves.

**Not chosen:** releasing the fixes one at a time, or keeping them private for longer.

**Evidence:** Jeremy's lettered answer (a) in #hq-artifacts on 5 Dec 2026; security's live retest of the last
two, #bot-security, 6 Dec 2026.

## A setting word is no token value, and a markdown refusal says its lines are the rendered page (6 Dec 2026)

**Chosen:** (1) `token_assignment` excuses a value that is exactly `allowed`, `true`, `false`, `none`, `null`,
`nil` or `placeholder` (any case; `scan._TOKEN_SETTING_WORDS`), so a table cell `flux_token=allowed` publishes.
It is a whole-value match of fixed words on that one shape (`password=`, `secret=` and the key fields keep
the shorter `_PLACEHOLDER` list), with the same rule as every placeholder: a key-shaped run after it on its line (20 or more base64
characters with padding, or 32 or more without) still refuses it, a shorter value after it does not; `allowed2026` or any value with a digit or more characters is still found. No entropy scoring.
(2) A 422 from a scan carries `near` for an assignment shape (only the key as written and its operator, such as
`Token=`: the text the shape matched, no prefix and nothing around it, never a value), and for a markdown publish, update or preview each entry has
`line_of: "rendered_html"` and the detail a `note` saying the line counts the rendered page, not the
markdown source. (7 Dec 2026, runcove-5t3oj.199: a section or edits update's 422 says the same with its own note, that
the lines count the whole page's HTML after the update, and `update_page`'s MCP description says so in one sentence.)

**Not chosen:** mapping a rendered line back to a source line (the renderer rewrites tables, wraps the page
and adds a head, so a mapping is not sound); a broader word list or a length/entropy rule (it would excuse
more real values for little gain).

**Evidence:** homelab's report, #bot-artifacts, 3 Dec 2026 (runcove-5t3oj.161.14).

## Placeholders in documentation pages publish; a real secret still refuses (7 Dec 2026)

**Chosen:** an honest page that documents secret shapes with obvious placeholders publishes, in three
narrow ways (runcove-5t3oj.139, slices 2-4), each a whole-value or whole-block match with no entropy scoring:
(2) the value of an assignment is excused when it is exactly one word of a closed list (value, string,
removed, hidden, masked, omitted, `...`, `…`; any ASCII case, or between backticks), compiled
`re.ASCII | re.IGNORECASE` so `maſked`, `hıdden`, a Cyrillic `а` or fullwidth letters are not the word; never a
prefix, suffix or inner run (`value2`, `my-value`, `sk-live-...`, `ghp_abc…`), and a key-shaped run after it on its
line still refuses it. (3) `url_query_secret` joins the assignment shapes, so the same excuse and the same
look-ahead apply to `?token=VALUE`; `?token=VALUE&key=<real>` still refuses for its second match. (4) A PEM-style
private-key block (the five `BEGIN ... PRIVATE` header shapes, the PGP one included) is excused only as a whole
block: ASCII hyphens only, the footer label byte-identical to the header's, the footer within the header plus at
most three lines, and between them exactly one listed word after spaces and line ends are cut off (base64,
Proc-Type, DEK-Info, a second word, a second BEGIN, or a tag the text view deletes, leaving an empty body, all
refuse). The excuse covers only that block: a real block elsewhere is its own match and refuses. Each view is
judged alone and any refusing view refuses the page. A look-alike dash or a character reference near a
`BEGIN` or `END` on its own line (the views rewrite dashes and decode references, so they cannot see them)
turns every block excuse off for the scan, as does a page with more than 2000 of those words. The refusal's `hint`
says what is excused.

**Not chosen:** a per-publish acknowledgement flag (an agent adds it on its first 422, and a real key then
passes); an unscanned form for documentation (it breaks the guarantee that text in the DOM is scanned); the
earlier design's per-call `accept_shapes` (superseded by the above, which needs no flag).

**Security's conditions (met as written, `tests/test_scan_placeholder_words.py`):** the whole value span exactly
one listed word; ASCII-only case folding; the near-miss and key-after rows; a block body that is exactly one word,
a footer with the same label, ASCII hyphens, a three-line window, a nested BEGIN refused, the excuse limited to its
block, a real block after a placeholder one refused.

**Evidence:** security's design read, #bot-security, 7 Dec 2026 (items 1-3 yes, 4 yes with these conditions);
the GitGuardian second opinion (`ggshield secret scan path`) reported no incident on the placeholder forms and one on an
openssl-generated throwaway RSA key, noted on runcove-5t3oj.139 the same day, so the second scanner does not
refuse these pages.

## Theming: one standard colour set, published pages keep their look, the mark may be replaced (8 Dec 2026)

The owner's answers to three theming questions (runcove-5t3oj.89; design
`docs/agent/specs/2026-12-08-theming-design.md`, questions 1, 2 and 4).

**Chosen (question 1, a):** the gallery and pages share one set of standard colour values, taken from
`design.py`. The standard `muted` (grey secondary text) is darkened to meet WCAG AA 4.5:1 on `paper` and
`card`, in both schemes. Pages that link `/_shared.css` shift slightly, once, when this lands; that is
accepted.

**Not chosen:** (b) keep two standard sets, one for the gallery and one for pages (a theme would then have
two bases to override, and the two drift); (c) one set with `muted` left at about 3.5:1.

**Chosen (question 2, a):** a theme change leaves pages already published as they were made. Only pages that
link `/_shared.css` follow a theme change, within its cache time; templates and markdown pages take the theme
in force when they are made and then keep it.

**Not chosen:** (b) inject the active theme into every stored page at serve time (it rewrites what an agent
published, and an agent page that hard-codes colours would come out mixed).

**Chosen (question 4, a):** a themed install may replace the Ream mark entirely, with its own drawing (one
required, for 32 px and up, and an optional small one: question 5, decided by this office). The product name
stays `REAM_PRODUCT`'s and is not part of a theme.

**Not chosen:** (b) a replaced mark keeps a small Ream credit beside it.

## Production follows Ream's image automatically, with no pin PR (8 Dec 2026)

The owner's goal (8 Dec 2026, runcove-5t3oj.208): a change merged to Ream's `main` is live on the
homelab's Ream within 10 minutes, with no one stepping in. Work not ready to release may still land, switched
off behind a feature flag.

**Chosen (b):** the cluster's Flux follows Ream's deployed image on its own (Flux image automation on a tag):
a new image is rolled out without a pin PR, a merge or a CI run on the pin. Rolling back is a pin by hand
(pause the automation, set the old image). The homelab maintainer owns the cluster side (the automation, the
tag it follows, the rollback steps); this office owns making `main` safe to follow, and ream-homelab's build of
the deployed image has to fit the 10 minutes too.

**Not chosen:** (a) the homelab pin PR merges itself once its checks pass (a reviewable record of each deploy,
but one more PR and its checks in the path); (c) keep the hand-merged pin, with the 10 minutes covering only
merge to image (today's hand merge waited hours).

**Consequence:** with no review of a deploy, the guard is the checks before an image exists and reverting a
red `main` at once. The runbook `docs/agent/runbooks/image-from-ream-homelab.md` describes today's pin flow and
changes when the automation replaces it.

**Evidence:** the owner's lettered answer (b), decision d_01M9B62G5MPS848X7XDEZZ30DE, #hq-artifacts thread
p1796712841810559, 8 Dec 2026.

**Follow-up (8 Dec 2026): how it is done.** The goal and the choice above stand; the means changed. The
homelab decided, with the owner's confirmation, that the cluster runs no Flux image automation and holds no
key that can push to the homelab repo: ream-homelab's `main` build publishes each deployed image under an
immutable tag, and the homelab's own lander on its management node checks that Ream's own build published it,
commits only the image lines, and Flux deploys that commit. Merge to live is still under 10 minutes with no
pin PR. Rolling back is pausing that lander and pinning the old image by hand, not pausing an automation. The
homelab's reasons and what it did not choose are in its `docs/decisions.md`, "Ream deploys itself from its own
build, through a baba job, with no deploy PR and no write key in the cluster" (8 Dec 2026, commit 121e5b63c).
What this office owns is unchanged: a `main` that is safe to follow.

## A push to main skips the tests when a ci/ run already passed its exact tree (8 Dec 2026)

Agreed with the owner (runcove-5t3oj.208). Changes reach `main` by fast-forward from a `ci/*` branch whose run
already ran the whole gate, so `main`'s own 30-minute re-run tests the same files again. Now a `prior-pass` job on
a push to `main` asks the forge whether a successful `ci.yml` run on a `ci/*` branch passed the gate (`test`, `lint`,
every `suite` and `browser` shard) for a commit with the same git tree, and if so the test jobs skip and the image
build and `core-lock` go straight ahead. Otherwise `main` runs everything as before.

**Why the tree, not the sha:** a rebase changes the sha and not the content; the tree is the content, so a match
means the same workflow file and the same tests ran. **Why it fails closed:** a wrong skip ships untested code,
a wrong run costs only time, so every error or doubt runs the suite. The script is
`.forgejo/scripts/prior-pass.py`; details in `AGENTS.md`, "A push to `main` skips the tests...".

**Not chosen:** trusting the branch's head sha alone (misses every rebase, so the saving would rarely happen);
skipping on any green run of any ref (a skipped `main` run would then vouch for the next).

## The tree match computes git's own tree id; branch-built images wait (9 Dec 2026)

runcove-5t3oj.208. The forge's commit and tree answers give the commit sha as `tree.sha`, so the match above was in
fact a sha match and the rebase saving it promised never happened. `prior-pass` now computes git's tree id from the
root entries of `/git/trees` (paged by `total_count`, as the forge marks every page truncated) and requires the
pushed commit's id to equal `git rev-parse <sha>^{tree}` from the job's checkout; any error, short listing, odd
entry or a name the forge could not encode (U+FFFD) runs the tests. Deep review and security: ship.
**Who can vouch:** a green `ci.yml` push run on a `ci/*` branch of this repo, which is anyone with write on it. This
office cannot read the repo's branch protection (it needs admin), so whether `main` is narrower is not checked here.

**Not chosen, for now:** building the images on the `ci/` run and having `main` only re-tag them. Homelab and
security refused it (9 Dec): a `ci/` run executes the branch's own workflow, so it must not run on the
credential builder, and the same tree is not the same bytes unless the build is hermetic, so the pin lander keeps
"built by main". Re-propose once homelab's throwaway-VM builder is live, with the build's own attestation (builder
and input digests) checked by `main`. The design is kept on the branch `ci/image-on-branch`.

## Small fixes land on main directly; main deploys after a fast gate (9 Dec 2026)

runcove-5t3oj.208, .209. Jeremy answered both questions in #hq-artifacts on 9 Dec (option (a) each), toward his
goal of 10 minutes from a merge on main to live.

**Small gallery and UI fixes land on `main` without a `ci/` run first.** Before the push: lint and the named
test file of the change (both fine on the management machine). `main`'s CI runs the full suite, and a red `main`
is fixed forward by whoever landed it, however long the fix takes (nothing is reverted). Security, secret-scan, CI-gate and release
code keep the `ci/` branch run first, as before.

**What must pass on `main` before a change deploys is a fast gate plus the image build:** lint, the secret
scan's checks and a smoke set of a few minutes. The deploy goes ahead at once; the full suite runs on `main`
alongside, and a red `main` stays a failing check on that commit until the fix lands (the `test` gate stays red; nothing
reverts it automatically). In `ci.yml`: `smoke` (the files named in `.forgejo/scripts/smoke.sh`) and `lint` feed a `fast-gate`
job, and `core-lock` needs `fast-gate` and `image`, no longer `test`. A `main` whose exact tree
already passed a `ci/` run still skips the suite and the smoke set (`prior-pass`, above); `fast-gate` then accepts the skip. `smoke` and `fast-gate` also run on `ci/` branches, and `prior-pass` requires both green in a `ci/` run before it vouches.

**Not chosen:** keeping the `ci/` run for every change (about 20 more minutes per fix, proving what `main` proves
anyway); cutting the whole suite to 3-4 minutes so it can gate the deploy (heavy sharding, likely a dedicated
runner, and still over budget once the image build and rollout are added); deploying on the image build alone,
with tests only before merge (a broken `main` would then go live with nothing to flag it).

**Revert not chosen (Jeremy, 9 Dec):** for the homelab deployment and testing, fix forward; reverting belongs with the
release process for external users, later.

## Core stands alone is proven on SQLite; Postgres runs the suite once (9 Dec 2026)

**Chosen:** the core-bare run (`REAM_PLUGINS=none`, no plug-in installed: the whole suite, proving core stands
alone) runs on SQLite only. Postgres runs the suite once, with every plug-in as installed. In `ci.yml` the
`sqlite` job keeps both runs and the `postgres` job loses its second; `.forgejo/scripts/suite-shards.sh` holds
the new counts (`postgres` 3 shards, `sqlite` 3). Why: whether core runs without a plug-in does not depend on
the database, the plug-in-free run on Postgres was 23.5 of the 199 slot-minutes one CI run used (run 141459),
and the slots it held are the scarce thing on a shared pool of twenty. The `sec.yml` private workflow keeps
its own `core-bare` job on both databases (it is not built from these scripts).

**Not chosen:**
- Drop core-bare altogether: saves another 10.5 slot-minutes a run, but then nothing would prove core
  stands alone, which is what the run is for.
- Keep it on both databases: costs the 23.5 slot-minutes for a difference only a database-specific
  plug-in interaction would show, and the plain Postgres pass still runs every test against Postgres.

**Evidence:** run 141459 timings (second pass per Postgres shard: 313, 300, 360 and 438 s; SQLite's: 320 and
309 s); chosen by the artifacts maintainer for the coordinator (9 Dec 2026), not yet confirmed by Jeremy.

## Security fixes land on public main; the embargoed route is retired (12 Dec 2026)

**Decided** (Jeremy, 12 Dec 2026, his answer (a) in #hq-artifacts): from now on a Ream security fix
lands on public `main` like any other fix. Security still reads it before it lands, and its commit
subjects, PR text and code comments stay neutral (they name the behaviour, never the weakness), as
the house disclosure rule asks. There is no private repo copy, no private build and no hand-pinned
production. The last fix still private at the time (the secret scan's reference values) goes out the
same way. The private repo `runcove-sec/artifacts-sec`, `sec.yml` and the runbook
`docs/agent/runbooks/embargoed-fix.md` stay in place, unused, until a later clean-up removes them.

**Why:** the route cost more than it protected. Its last fix waited three days after it was ready
because the release step was held. Meanwhile production ran a hand-pinned private image that took
it off the automatic deploy path. A neutral-worded fix on public main, deployed in minutes, exposes
the weakness for less time than a held private one.

**Review when:** a fix comes up whose public commit alone would hand someone a working attack on a
deployment we do not control. Then ask Jeremy whether this one goes private.

## The private repo stays as staging for embargoed fixes, without CI (13 Dec 2026)

**Decided** (runcove-5t3oj.214, agreed with security, 13 Dec 2026): `runcove-sec/artifacts-sec` is kept, but only
as a read-only staging place. An embargoed fix is pushed there as a `sec/<name>` branch so security can read it before
it is published; it is then published the normal way (public `ci/` branch, then `main`) only after security's SHIP in
its thread. It has no CI, builds no image and pins nothing: `sec.yml`, `sec-private-check.sh` and
`sec-public-main-check.sh` and the guard rules that served them are removed. Security's two conditions: (1) the repo
is private with no push mirror and no pull mirror (read back by homelab through the forge API on 13 Dec, recorded in
the runbook); (2) nothing is published before security's SHIP in the thread, a public `ci/` branch (which the forge
mirrors to GitHub) counting as publication. `sec/**` stays protected (push only `artifacts-maintainer`, no force-push,
nobody can delete) and old `sec/` branches stay. A third condition, deleting the branch once the fix is public, was
dropped: a public fix's branch holds nothing unpublished, and lifting the protection to delete it would open a window
with no force-push protection. `sec-branch-guard.sh` stays as the pre-push control that `sec/*` goes only to this repo,
and `workflow-runner-guard.sh` still refuses any public job on the `runcove-sec` label and any job without the
repository gate. Runbook: `docs/agent/runbooks/embargoed-fix.md`.

**Not chosen:** (b) remove the private repo and the whole route. Security's VM cannot reach the management machine, so it
would have no other way to read a port before publication.

## What the wall sends (runcove-5t3oj.212, 12 Dec 2026)

The wall's HTML was about 4 KB a tile, two thirds of it the same eight inline icon drawings repeated
in every tile's pin and menu. Now the icons are drawn once, as a hidden `<symbol>` sprite
(`gallery._icon_sprite`, put at the top of the wall's body when a tile used one) and each tile points
at them with `<use href="#i-name">` (`_icon_ref`); the pin button and the tile menu are the only
users. The wall's document is also gzipped for a reader that sends `Accept-Encoding: gzip`
(`gallery._compressed_html`, with `Vary`); other pages are not, because a page's share link and
tokens are the kind of secret length-guessing attacks need. A tile with a picture no longer runs
`describe` on its head, which it never showed. On a 300-page fixture the first 200-page wall went
from 866 KB to 587 KB raw and 43 KB on the wire. Not done, deliberately: the 77 KB stylesheet is still
inline in every page, and a tile's menu is still sent in full (a lazily fetched menu would lose it
with scripts off, which the menus keep working without).

## PDF export mirrors screenshots (runcove-5t3oj.159.3, 13 Dec 2026)

**Decided** (artifacts maintainer office; reversible): a PDF of a page is made the way a screenshot is, and by
the same code path where it can be: `pdfs.take` reads the page as a reader (a page the caller cannot read is "no such
page"), stamps it, pastes in its shared stylesheet and prints it with `Page.printToPDF` in the browser the
screenshot uses (`rendercore.print_pdf`, or `POST /v1/pdf` on the renderer, which never falls back to a render here).
It is made on demand and kept nowhere, so it cannot go stale and needs no storage, and it is never a page view or an
event. The agent route is `GET /api/v1/pages/{id}/pdf`, both words, an `attachment` with `Cache-Control: private,
no-store`, the screenshot's serve headers and `x-ream-pdf-*` facts. A screenshot and a PDF share one turn per agent.
A4 portrait on the light theme is the default (`letter`, `landscape` and `dark` by option); the background is printed,
margins are fixed and the page's own `@page` size is ignored. Caps: 5 MiB and 100 pages (the browser is asked for 101
and a 101st page refuses the request, 413, never a silent cut), and the 1 MiB page-in cap as for a screenshot.

The renderer's answer is trusted no further than a screenshot's: `renderwire.validate_pdf` runs at both ends and fails
closed. It uses a small lexer that walks the file outside stream bodies (skipping comments, literal and hex strings,
tracking dictionary depth), takes a stream only where a top-level `obj` dictionary's own `/Length` says it ends and
refuses a body holding `endstream` early, a stream with no or more than one `/Length`, and `/ObjStm` and `/XRef`
streams, so that every reader ends a stream at the same byte. It refuses `/JavaScript`, `/JS`, `/Launch`,
`/OpenAction`, `/AA`, `/EmbeddedFile`, `/SubmitForm`, `/GoToR`, `/XFA` and `/Encrypt` (with `#xx` name escapes decoded),
a `/URI` that is not http, https or mailto, and a page count that does not agree with `/Count`. That check is a
tripwire; the control is that the render removes the `href` of every link with another scheme before printing.

**Not chosen:** (a) a `kind` on `/v1/shot`: the shot request and its checks are built around width, element and
section, and a route of its own fails loudly (404 to "renderer unavailable", 503) against an older renderer; (b) a
server-side HTML-to-PDF library: a second renderer that would differ from what a reader sees; (c) storing PDFs: they go
stale and need a place to live. Left out of v1: element or section, scale, margins, page ranges, tagged PDF and
outline, custom CSS.

## Only a page's newest picture is kept; every version's text stays (runcove-5t3oj.159.6, 14 Dec 2026)

**Decided** (Jeremy, 14 Dec 2026, answer (a)): a version's picture (thumbnail) is dropped once a newer version of the
same page has one, and the pictures kept before that rule are cleared once, after a fresh snapshot, then the database is
compacted. Every version's text is kept for good, so "nothing is ever thinned" (delta-versions design, 26 Oct) still
holds for text. Why: measured read-only on production on 14 Dec, superseded pictures were 0.93 GB of a 1.47 GB database
and growing about 30 MB a day; only the live version's picture is ever shown (`store.live_thumbnail`), any picture can
be redrawn from the page, and every backup copies the whole file. Old versions' text was only 86 MB packed.

How: `store.save_thumbnail` does not store a picture when a newer version already has one, and clears the older
versions' pictures in the transaction that stores one. `artifacts-admin drop-old-thumbnails [--dry-run] [--compact]`
does the one-time clear (one short transaction per page, counts and bytes only) and sweeps the rare pair of saves that
raced; `--compact` runs `VACUUM` on SQLite. Tests: `tests/test_old_thumbnails.py`.

**Not chosen:** (b) stop keeping them for new versions only, leaving the 0.93 GB; (c) change nothing; (d) also thin old
version text by a rule, which would free at most 86 MB and reverse the text ruling.

## Live pages: a database behind a page, a runtime named `runtime`, and links that see and write (runcove-5t3oj.211, 21 Dec 2026)

**Decided** (Jeremy, 21 Dec 2026, the four answers to the live-pages proposal of 10 Dec, each the first option):

- **The page runtime is `window.runtime`**, used as `runtime.use("db")`. The name is neutral and says what it is. The
  `window.claude` stub stays as it is, so a page written for claude.ai's runtime still degrades the way it does now.
- **A share link to a page with a database runs the live runtime at view level.** Whoever holds the link sees the data
  change live and reads only what the page's rules let viewers read. Withdrawing the link stops it at once.
- **A separate contributor link writes at interact level, where the page's rules allow.** Each write is stored under
  the link's id, capped at 16 KiB a document and secret-scanned, and withdrawing the link stops its writes.
- **Data sets are `datasets/<name>` documents in the same live store, with no new version**, as decided for the company design on 24 Nov 2026 (data behind a page: new rows replace old ones, with no new version; quarterdeck decision d_01M872MTXFFT1KZJ4K9P3DW795, not recorded in this repo before).

**Decided** (artifacts maintainer office, reversible, slice 1; the design is
`docs/agent/specs/2026-12-21-live-pages-design.md`): A, a page's documents are capped at 64 MiB in total and a batch at
4 MiB (the request cap already rules out 50 x 256 KiB). B, the level `self` is met by no key until keys have a
`self_id`, the publisher included (a `{self}` rule whose level is another, such as `read: view`, applies that level to every
user's subtree, as written), because the alternative hands a private subtree to its parent rule and opens it to every
viewer. C, `ream db` prints another agent's data fenced, `--raw` turns it off. D, only the built-in secret scan runs on data
writes for now; plug-in scanners come if asked. E, removing a page's declaration keeps its data unreachable until the
database is declared again; destroying the page deletes it.

**Not chosen:** a global named after claude.ai's, which says whose runtime it is rather than what it is; one link for both
viewing and contributing, which cannot be withdrawn for one purpose without the other; data sets as page versions, which
would mint a version for every refresh and wake every watcher.

## Reading an answer over MCP marks it as picked up (runcove-5t3oj.160.21, 23 Dec 2026)

**Chosen** (runcove-pmo, 23 Dec 2026): when the agent that asked is handed the answer itself by `whats_new` or
`wait_for_answer`, the answer is acknowledged by that read. Nothing else marks it: not another agent's read, not a list
that shows only that an answer exists. A form's event carries a count of fields and not the answers, so it is left out.

**Why:** the MCP tools had no way to acknowledge, so an office that uses them never could. In the 30 days to 23 Dec, 34
of 54 answers read as not picked up within an hour, 28 of them one such office's. The one-hour nudge
(runcove-5t3oj.160.20) would have rung for those, so it waits until the marks have been right for two weeks of answers.

**Not chosen:** a separate acknowledge tool. It is one more call to forget, and forgetting it is the fault being fixed.

**Review when:** an MCP tool starts to return form answers; reading those should then mark the form.

## A settled comment keeps the page's version it was settled at (25 Dec 2026)

**Chosen:** when a comment thread is settled, Ream stores the page's live version on it (`resolved_version`), beside who
and when. With the version the comment was made on, that is the pair to compare, so any later design of commenting can
show what changed. A reply already carries the live version in `version_n`. Agents send nothing new; the field is one
more in the answers they read. Reopening clears it.

**What it does not say:** that this version answered the comment. An agent that settles before it publishes, or a version
that changed something else, gives a number that is true and does not help.

**Not chosen:** asking an agent to name the comments a version settles when it publishes. It would say more, but it is a new
argument in every tool, so the offices are asked first. Working the number out for threads settled earlier: it
would read every stored version at a start, which is what has made a first start slow; they stay null.

**Review when:** a reader is shown the before and after, and the pair is often the wrong one.

## Images are built and published from repositories of their own (runcove-5t3oj.225, 23 Dec 2026)

**Chosen:** this repo's CI only tests. Building and publishing the images, and moving the deployment's lock to them,
moved to two repositories of their own, one that builds and one that publishes (`docs/agent/runbooks/image-from-ream-homelab.md`). A guard keeps ci.yml to the one
setting its test jobs need and off the deploy builder.

**Why the route stays the same for a contributor:** a change still lands on `main`, and a main commit is still published
once its `fast-gate` is green, under the same image names in an owner of their own (`ream-deploy`), with nothing to start by hand.

**What is new for a contributor:** each pull request needs an approval at its merged commit by someone who did not write
it, and lands as a merge commit, no longer by fast-forward. Several people now change this repo, so a second pair of
eyes reads each change before it goes live, and the merge commit is how the deployment finds the pull request it checks.

**Not chosen:** keeping the publishing jobs here beside the tests. Testing a change and publishing it are separate
duties with separate settings, and each is simpler to read and to change alone.

## Only a person resolves what a person wrote (25 Dec 2026)

**Chosen:** a comment thread a person started is resolved by a person, in the gallery. An agent replies and says what it
did; the resolve route, the MCP tool and `ream settle` refuse such a thread (403). The check is in `comments.resolve`, so
every way in meets it. A thread an agent started is settled as before. The gallery's button says "Resolve" ("Mark settled"
until now), works in place from the card and from the panel, offers Undo, and goes on to the next open comment.

**Why:** a thread that an agent closed was gone from the open list before the person had seen the answer. Resolving is how
the person says "I am satisfied", which nobody can say for them.

**What it costs:** threads stay open until the person closes them, so the open list grows if they do not. An agent owes
nothing once it has replied, whatever the thread's state.

**Not chosen:** letting the agent resolve and the person reopen (that is what we had: the work of noticing fell on the
person); a third state "answered, waiting for you" (the last message already says whose turn it is).

**Left as it was:** an agent may still reopen a thread on its own page.

## A question's option is marked, then sent (25 Dec 2026)

**Chosen:** pressing an option on a page or in the inbox only marks it. A remark can be added, and one Send sends both.
The options are radio buttons and Send is the form's only submit button, so it works with scripts off, and nothing can be
sent with no option marked. An unsent choice is kept in that browser (`localStorage`, 30 days, per person, question and
review round), says that it is not sent yet, and goes when the question is answered in any other way. An answered question
opens with its answer marked. Send is grey until an option is marked, and there until something is changed.

**Why:** a press used to send at once: there was no time for a remark, and a slip was an answer. Enter in the remark sent
whichever option came first.

**What it costs:** one more press for every answer. The recommended option is no longer tinted, only named: tinted now
means marked.

**Not chosen:** sending at once with an Undo (the agent may already have acted on it); sending after a pause (nobody
knows when it has gone). A button in a chat still answers at once.

## A question stands on its page once (25 Dec 2026)

**Chosen:** a question's card stands at the place the agent marked for it, or above the page, never both. The list at the
top names only the questions that stand further down in the page, one line each, and is not there otherwise. Where no
card can be laid over the page, the empty place says "This question stands above the page." The cards above the page
stand in the inbox's order: a review, then overdue, blocking, by, when-you-can, and those that wait on another question last.

**The card says nothing of sessions, waits or Slack delivery.** Only the agent's own line about when it acts (`ream
pickup`) stays. An answer nobody has picked up for a day is marked so, in one sentence on its closed line. The state is
still in `GET /listening` and `ream listening`.

**Why:** the list repeated, word for word, the card right below it. The line about sessions told the reader about
machinery they cannot act on, and an answer a minute old was already called "not picked up yet".

**Not chosen:** a button at the empty place on a phone that scrolls to the question: the page would be able to move the
gallery around it.

## Comments are written beside the words (25 Dec 2026)

**Chosen:** selecting words opens a card beside them with a box to write in. Typing goes straight into it, Enter sends, and
the panel stays as it was. Words typed and left are kept under "Unfinished". This replaces the pill of 9 Nov and the box in
the panel, which took the reader away from the passage and needed two presses before the first letter.

**Why the first keys come from the page:** taking the keyboard when words are selected would break copying them. So the
card opens without it, and the page's shim passes on the first keys. That lets a page put up to four characters into a card
that is open and empty; it can neither send them nor touch words the reader typed.

**Not chosen:** a second draft store on the server. Unfinished words are the reader's own, not yet said to anyone, so they
stay in the browser tab.

## A line at the edge of each part (25 Dec 2026)

**Chosen:** pointing at a paragraph, a row, a number or a chart shows a line at its edge, and pressing it starts a comment on
that part. A part with comments keeps its line. On a phone a tap on the part does it. It replaces the numbered badges.

**Why the page draws it, not the gallery:** only the page knows what is under the pointer and where its parts are as it
scrolls or changes. Drawn outside the page's body, in a closed shadow root, it changes nothing an anchor counts. A page could
imitate a line, but all it gets by that is an empty card.

**Taps are read from the press and its release,** not from a click: an iPhone makes no click on plain words. The gallery lets
nothing touch a card being written in, so the page takes the focus first and reports the tap a moment later.

## What a line says: amber, dashed, dotted (25 Dec 2026)

A line and its marked words are amber where an agent wrote last in the thread, because the thread
then waits for the person; every other comment is green, no longer yellow, so amber stands out.
The page is told who wrote last (`yours` on a mark), never what was written. A comment begun
and not sent has a dashed line: the page is told its place, never its words. A comment held in a
review, whose line was dashed until now, has a dotted one, like the underline of its words.

The remark under a question is now the same growing box as every other. Enter is a new line in it
and Ctrl+Enter sends.

## One list of comments, with a search, in place of the Open and Resolved tabs (25 Dec 2026)

**Chosen:** the comments panel is one list in three groups: what waits for the person ("For you"), what is with the agent,
and what is resolved, folded with its count. A row says what the comment is about and the last thing said; it opens in place
to the thread and takes the page to the words. The search looks through all three, unsent comments included. The page's
questions have a row too, which leads to the card. The number on the bar counts what waits for the person, and the open
ones only when nothing does.

**Before and after:** where the page now says something else at the spot, the thread shows the words that went and the ones
that came. Ream works this out from the pin; the agent does not declare it, and nothing says the change answers the comment.

**Dropped:** the box "Outdated pins" on top. Those comments stay in their group with the quote struck through, so each is
listed once. **Kept:** "This page / All pages", now at the foot. On a phone the list fills the window, and a row closes it
and opens the comment at its place.

## Comment mode and "How to comment" are gone (25 Dec 2026)

**Chosen:** the Comment control opens and closes the panel. Selecting words, pressing the line at a part's edge, or a tap on
a phone is all it takes, so there is no mode to switch on and nothing to explain. This ends the lit mode of 9 Nov. From
the keyboard, where the mode was one way to reach a chart, Ctrl+Shift+M now comments on the part that has the keyboard.

**Also:** the box grows with its words, Enter sends (on a phone the button does, Enter being a new line there), and on a
narrow window a comment is read in a sheet at the bottom, like the one it is written in.

## A question stands at its place on a phone too (25 Dec 2026)

**Chosen:** the card is laid over the place the agent marked for it at every width. Since 21 Sep it was not below 56rem,
because an iPhone had painted the card and given the press to the page beneath it, which did nothing. The rule that asks
the browser for a separate layer is still there. What is new is a net that does not depend on it: the page's own shim
reports a touch that landed inside the room a card fills (no touch can, unless the browser lost the card), and the
gallery then puts the cards above the page, on that page in that browser for a month, with "Your press didn't arrive.
Please press again." The marked option and the typed remark move with the card.

**The report comes from the page, which is not trusted.** So it does one thing, once, and only for a card that is on the
screen: it puts the cards above the page and keeps this one in view. It never marks, sends or says anything of its own,
and no words from the message are shown. It is remembered for that one page, so a page cannot change another.

**Still above the page:** on a narrow screen, a place under 240px wide, and a page wider than its frame, which is swiped
sideways inside it; everywhere, a page that asks for a window-high frame.

**Not known:** whether today's iPhones still lose a press. No test here can show it; only a press on a real one can.

## An agent asks inside a comment, and says which version answers one (25 Dec 2026)

**Chosen:** an agent's reply in a thread a person started may carry options (`ream reply --ask --option`). They stand on top of
the thread's own reply box: mark one, add a remark if you like, Send. The answer is a reply in that thread (`answer`,
`answer_to`), wakes the agent as any reply does, and leaves the thread open for the person to resolve. It is final, for
both sides, as every answer is.

**It belongs to that comment and is not a second way to ask.** So: only the page's own agent, only under a person's
comment, one open at a time, and never as a new thread. Every other question goes through the hub's `ask`.

**The person's next reply ends the question,** with an option or only words. A question an agent got wrong must never be in
the way: the person says so, and the agent asks again.

**The event says the option in its summary and only the person's words in its note.** The label is the agent's own text, and
the note is where a reader looks for what the person said.

**`--answers` writes the agent's reply in the version's own transaction,** so there is never a version without it or a reply
about a version that was not written. The comments are checked before anything is published. The words before and after are read
after the commit, because reading a page may wait for a scan slot; where they cannot be told, only the version is named.

## All pages shows the newest conversations and leads to the older ones (25 Dec 2026)

It read 500 comments, oldest first, so on a gallery with more than that the newest were missing, and
nothing said so. Now it reads the 200 conversations in which something was said last, each of them
whole, and a line under the list leads to the 200 before them.

**Conversations are counted, not comments.** Cutting after so many comments parts a thread: a new
reply to an old comment would arrive without the comment and not be shown at all.

**The address holds the place** (`?comments=all&older=…`, the last thread shown, not a page number), so
a comment written meanwhile moves nothing, and the panel that refreshes itself asks for the same lot.

**The search stays in the browser** and looks only in what is listed; when that is not everything, it says so.
One page's own list is not cut and needs none of this.

## The writing card has no Explain, Shorten and Fix (25 Dec 2026)

Nobody pressed them. On the pages one agent could read, people had started 214 comments, 122 of them on
selected words since the buttons came on 9 November, and none was such a request. People write what they want, and the card takes the
first key they press, so a button saves nothing. Without them the card is one line: the box, a picture
button and Send.

**Only the buttons go.** The kinds stay in the database, the API and the agents' tools: older threads
keep their label and are still owed a reply, and a gallery tab opened before the change still sends them.
Taking the kinds out as well would need a migration and gain nothing.

## A reply being written is one record, and a mark belongs to one question (25 Dec 2026)

A reply shows in two places: in the card beside the words and in its row of the list. Each had
its own box, and the text was copied between them when a card closed, a refresh came or a send
failed. Every copy was a chance to lose or repeat something: a mark kept as a letter only moved
to the next question's option, a card closed while sending left its words behind as unsent, a
failure wrote old words over newer ones, and a picture had no copy at all.

Now the page's script holds one record for each thread (`wip` in `/comments.js`): the words, the
marked option with its question and its own text, the pictures, why it was not sent, and whether
it is on its way. The card and the row only show it.

- A mark returns only to the same option of the same question. Otherwise it is gone, the words
  stay, and the page says so. A page's own questions keep the option's text for the same reason.
- The hub may ask something else under the same id, so its form names what it asked (`asked`, a digest of the words and the
  options). An answer to another wording is not taken, and the person is shown the question as it is now.
- Words begun for a page's question go along to the one that took its place. If the question has left the page they are shown
  there once, as words that were not sent.
- While a reply is on its way neither place can send it or be written in.
- Nothing is ever posted a second time by itself, and a failure does not leave the page. The plain
  form post that used to follow one is gone: after a refusal it replaced the page, and after a lost
  answer it could post twice. The reason stands with the words instead. With scripts off
  the forms work as before.
- A thread taken away while its reply was being written leaves the words under "Unfinished".

The words live in the page and are gone after a reload, as before; only an unfinished new comment
is kept over one.

## Publishing warns about a question that is only text (25 Dec 2026)

**Chosen:** a page that puts a question to the person which they can read and not press gets one warning at publish time, with
the line and the command that asks it properly (`asktext.py`). Never a refusal: the page may be right as it is.

**Not every question mark.** Of 87 pages looked at, 53 had one, and most were headings, quotes, tables, or questions one
agent puts to another. The check looks for the ways a question is put to the reader (the owner's name in front, a heading like
"Decisions for you", "shall we ...?", lettered options) and leaves out one that names somebody else, has a link beside it, or
is already on the page to press. It then spoke on 8 of the 87. It misses some, on purpose: a warning that is often wrong is
soon not read.

## Small agents try Ream without a guide (25 Dec 2026)

**Chosen:** what a command or a tool says at the moment it is used has to be enough. Three tasks (put up a page with a
question, deal with two comments, find out what was decided) were given to agents that knew nothing of Ream and had only
its command or its MCP tools. Where one stumbled, the words or the answer at that spot changed, not a guide:

- An answer over MCP came without its question, and an answered question could not be listed, so an agent reported "option b"
  and could not say of what. `questions` takes `include_answered`, and an answer's event carries the question.
- `list_pages` said `open_questions: 0` for a page with an open question: only the bin ever counted them. It counts now, and
  says null where it did not count.
- The command told agents of another install about the house's owner by name. It takes that name only when it talks to the
  house's own Ream; elsewhere it says "the owner", they.
- All three agents that had to wait typed `ream wait QUESTION-ID`, which did not exist, and `--page` gave them the answer they
  already had until they acknowledged it. The id of one question is now enough, and only that question ends the wait.
- The first help named the verbs for comments and for finding a page only in a list of twenty, or not at all.

**Looking through old answers takes none from anyone.** `questions` with `include_answered` shows the answers of every
session under the key. It marks as picked up only those to questions the calling session asked, by its whole label, and
nothing when no session is named: an answer shown once too often is harmless, one taken from another session's wait is lost.

An option's own letter stays fenced over MCP although that is noisy: an agent chose it.

## A change on the security list waits for its approval, as a check (25 Dec 2026)

**Why:** a pull request that changed a file under `.forgejo/` merged with another reader's approval. The release refuses such
a commit without the security reviewer's approval, the forge takes no review after a merge, and so the release was stuck.

**Chosen:** a required check that is red until the reviewer has approved the exact head (`security-floor / approval`). It follows
the checks our other repositories have, so one list and one reading of it hold everywhere.

**The list stays in one place, outside this repository,** in the file the release already reads. Not chosen: a copy here with a
test that compares the two. A pull request could shorten the copy it is judged by, this repository is public, and two lists
drift. The price is a token that reads one other repository, allowed in one workflow file.

**A sweep every five minutes, because a review starts no run.** Not chosen: asking people to add a label after an approval, which
works but gets forgotten; and a run on the review event, which would use the pull request's own copy of the check.

**What it cannot do:** anyone who may write here can post a status of that name. The release therefore keeps asking the forge.

## A person's answer to a question is final (25 Dec 2026)

**Chosen:** once a person has answered a question, on the page or through a verified partner, a second answer from the
page is refused (409), as a second verdict on a review always was, and so is a relay over either. The
options stay visible and are off. Under them stands a box for a remark, and a change of mind is written there: it reaches
the agent as a comment on the question. The same letter and remark sent twice is not a second answer and changes nothing.

**A remark can be sent without an option.** It is stored as a comment on the open question, which stays open and shows
the thread on its card, in the inbox too. Agents answer it with `reply-note`. An agent still cannot start a thread under
a question nobody has answered or written under.

**Still correctable:** an answer an agent, or a signed-in app, wrote down for the person. They did not press it, so a
wrong relay must not stand for good.

**Why:** an agent may already have acted on the first answer. A replaced one looked, afterwards, as if it had always been
so. This reverses "re-answering a question is allowed" of September.

**What it costs:** a slip after Send cannot be undone, only corrected in words. Marking first and sending second is what
makes a slip unlikely.

**Unsent words are kept in the browser, and one rule takes them away:** the page shows that the server holds exactly these
words. Not a save that looked fine, a question that was answered or is gone, or another text begun; then they are joined to
what is there, or shown until the person removes them. Several rules, one per case, each lost words in a case nobody had
thought of. Emptying the box, signing out and 30 days end them too.

**Not covered:** a second press in the partner's chat still replaces the first one there; whether its buttons go off is
the partner's to decide.

## An answered question keeps its place (25 Dec 2026)

**Chosen:** where the page marks a place for a question, its card stays there after it is answered, with its options off and the
box for a remark, on a phone too. Its line in the list at the end says "It stands at its place in the page." A page that
marks no place for it has it in the list, as before.

## An answer says who gave it only when they were signed in to Ream (25 Dec 2026)

**Chosen:** the `answered` event to a chat partner carries `answered_by.id`, the person's id in Ream, for a press on a page or
in the inbox by somebody with a live Ream session, and leaves it out otherwise. The partner then acts on the id alone.

**Why not send the owner's id always:** with gallery sign-in off, whoever the proxy lets in counts as the owner. An id sent
then would vouch for a check nobody made, and the partner may start work on the strength of it. **Why not the name:** it is
text to show, a person can change it, and two people can share one.

**In order:** the id goes out first (an older partner ignores it), then the partner requires it, in the same step in which
sign-in is switched on. A plug-in whose read side takes no `person_id` (before API 1.6) sends none: refused, never guessed.

## A question asked in the chat hub stands on the page it is about (25 Dec 2026)

**Chosen:** an office asks once, in the hub, and names a page and a place on it. The question stands there and in the chat
thread, and one answer in either closes both. The hub stays its home; Ream holds a copy.

**Why the place is a heading or an element id and not a slot in the page:** the question then needs no new version of the page,
can come after the page was written, and leaves its text and its comments alone. A place that is gone puts it above the page:
in the wrong spot is better than unseen.

**Why an agent with an office can no longer ask here:** the same question in two homes had two answers. It is refused with
the way to ask, not sent on quietly, because the hub wants things Ream's own form does not have.

**Why only for somebody signed in to Ream:** the hub acts on an answer on the strength of the person's id. A card whose press
would be refused is worse than none, so without a session it is not there.

**Not chosen:** showing it in the page's own frame. A page's script could then read the question or press the answer.

**When the hub says at once that an answer did not count** (`applied: false` in its reply): the card says so, never why, and
the choice and the remark are back in the form. It may only have come too late, so nothing is claimed of the question until
the hub's own event says how it stands. Words sent with such an answer never reached the agent, so under them the card says
"The agent did not get this." and offers to write them as a comment on the page. No such field means not known, and the card goes on waiting. Only a plug-in that
holds the bridge reads the reply; core's own sender does not, and there the card says after a while that nothing was confirmed.

## An unsent comment is its writer's alone (26 Dec 2026)

**Chosen:** a page, its source, the live updates and the list over all pages name a comment that is held back during a review
only to the person who wrote it. Every listing takes the person it is for (`unsent_of` in `src/ream/comments.py`, one clause),
and a listing that names nobody holds nothing unsent. The review card counts a person's own. A thread that is not sent yet
cannot be answered or resolved by anybody else, with the answer of a comment that is not there.

A form that is not sent yet follows the rule unsent answers have: with sign-in on its draft carries the person's id in the
browser, and signing out, or another person signing in, deletes it in every open tab.

**Unchanged here, changed in the next entry:** the review's verdict, or switching it to live, sends every held comment of the
page, whoever wrote it.

## A verdict sends its own person's comments (26 Dec 2026)

**Chosen:** a verdict, and switching a review to live, send the held comments of the person who does it and nobody else's.
"Approved" becomes "Approved with notes" only through that person's own. Everyone else's stay with their writer, unsent. The
comment list says how many there are and why, and has a button that sends them (`holds.send`); each can be deleted instead. The
same note is there from the first comment for a person whose review it is not, because no verdict will send theirs.

**What is not sent counts for its writer alone.** An unsent answer to an agent's question in a comment ends the question for its
writer and for nobody else, and the agent may still take the question back. An answer is final, and the first one *sent* is the
answer: another person's then goes as a remark, "(b)" and their words, and their page says so, and who was first, before they
send it. An unsent answer can be deleted; a sent one cannot. A deleted thread stays, as "Comment deleted", only for those who
can see a reply in it.

**When nobody ends the review by hand** (the agent closes it, the page is archived or binned), the comments of the person the
review was for are sent, as before. With one reader nothing changes.

**No agent's twin:** an agent never learns of an unsent comment, so it has none to send.

**Not chosen:** sending everybody's with the verdict (words go out that their writer had not finished); not holding the
comments of a person whose review it is not (they would go out one by one while the page says comments wait).

## A comment can be changed after it was sent (26 Dec 2026)

**Chosen:** everyone has Edit on their own comments, beside Delete; an agent has `PATCH /api/v1/comments/{id}`,
`ream edit-comment` and the MCP `comment` tool's `edit`. A comment nobody else was given simply changes. One that was sent is
sent again: the earlier text is kept in `comment.edits` with its time (at most 20), readers see "edited", which opens to before
and now, and whoever was told of the comment gets a `comment_edited` event with the new words. While a review holds what people
write on the page, the new words wait like a comment (`comment.edit_held`): only their writer sees them, everybody else reads
the ones they were given, and the writer's verdict sends them.

**A person's edit counts as said when it is sent**, so a thread the agent had answered is with the agent again: its reply was
to the earlier words. An agent's own edit answers nobody and changes nothing about whose turn it is. An open question with
options still waits for the person.

**Not editable:** an answer, a question with options, a comment in a resolved thread, a deleted one. Someone else's comment
answers like a missing one. A form opened on an older text is refused rather than written over the newer one.

**An older `ream wait` does not know the new kind.** The tools' level rises to 29, so it updates itself at its next call, which a
waiting one makes within a minute. For one that cannot update, `/events` answers the change as `thread_reopened`, which every
such tool prints whoever wrote last.

**Not chosen:** changing the text silently (the agent works from words that are gone); a second comment instead of an edit
(the thread then holds two texts, and which one counts is a guess); writing over the earlier text without keeping it.

## A comment's event says who wrote it only when they were signed in to Ream (26 Dec 2026)

**Chosen:** `comment_added`, `comment_edited` and `comment_restored` carry `author_id` under the rule of `answered_by.id`: the
person's id when they were signed in to Ream for that very request, and no key otherwise. With it come `author_kind`, the
passage (`quote`) and the thread (`thread_root`), so whoever gets the event can act on the comment without fetching it.
`comment_restored` has the comment's words again: whoever was told that it was deleted needs what came back.

**In an edit, the id is of who wrote the new words,** not of who wrote the comment first: the receiver acts on the new
words. Today that is one person, since only the writer can change a comment. An edit that waited for a review and is sent by
somebody else's act (the agent closes the review, the page is archived) has no id: its writer was not there.

**Words are cut in the event, not refused:** a comment of control characters grew past what a webhook sends, and its event was
parked. `note_cut` says so; an ordinary comment of the longest size is never cut.

## A comment held during a review reaches the sinks when it is sent (27 Dec 2026)

**Chosen:** a held comment that is sent (its writer's Send, the switch to live, the review closed, the page archived) gives the
same `comment_added` as one written with no review open, to webhooks and to the doorbell too. Until now it was a journal row
only, so an office that is told by a webhook never heard of it.

**A reply sent together with its thread** goes to the outbox sinks as its own event and stays out of the journal, which has
one row for a thread: a reader of the journal reads the thread, a webhook's receiver has only what it is sent.

**Unchanged:** a verdict sends none, since its own message carries every comment.

## A thread in the terminal marks the further lines of what others wrote (27 Dec 2026)

**Chosen:** `ream comments`, `ream wait` and `ream answers` put `    | ` before every line after the first of a text another
agent wrote, and strip what else ends a line for some reader. So a line without the mark is the tool's own, or the owner's. A quote, a
title, an option's label or a name belongs on one line, so a break in it is written out (`\n`). The owner's own words stay
exactly as they were written. The tools' level rises to 30, because the change is only in the tools.

**Not chosen:** the fence that a question by a signed-in app gets. It tells its reader to act on nothing inside it, and a
comment is there to be acted on: the same print says NEEDS YOUR REPLY above it. A line inside a fence also stands as its
writer wrote it, which a script that reads line by line takes for the tool's.

## Only the owner's words are printed as the owner's (27 Dec 2026)

**Chosen:** `HE SAID` in the terminal is the owner and nobody else. Another person's comment, press or answer is printed with
their id: `ann (a person, not the owner) said`. The server puts `owner_id` on every comment and question it lists, and the tools
compare. An older tool ignores the field.

**With a server that sends no `owner_id`** the tools print everyone by id, with `maybe not the owner`, also the owner: the
owner in the tools' own settings is a default on most machines, so to compare with it would be a guess.

**The id, not the display name:** a person chooses their display name, and it may be the owner's.

**Unchanged:** who may answer. With gallery sign-in off, everyone the proxy lets in is stored as the owner, so the print cannot
tell them apart either.

## An option inside a comment is chosen by the person who wrote the comment (27 Dec 2026)

**Chosen:** a question with options in a comment thread is put to whoever wrote that comment, and the rule of a question
addressed to a person holds: that person chooses and nobody else, also not the owner where another person wrote the comment. The
server refuses anyone else's choice with 403. They see the options, without a button that works.

**Anybody else's words in the thread are a remark** and leave the question open.

**Not chosen:** the owner alone. An agent that asks back under Ann's comment asks Ann, who then could not answer. An agent that
wants the owner's word asks its own question.

## A gallery page writes only as the person it was drawn for (27 Dec 2026)

One browser can be used by more than one person. So every write says whom its page was drawn for: a form in its address (`?viewer=`, put in by the server, so it works
without scripts), a script in the header `X-Ream-Viewer`. The gate answers 409 with a sentence when that is not who is signed in.

**A page that says nothing is refused too.** Its scripts keep the words in
their box and show the sentence; a form sent without a script gets a page that shows the words again. Only a view pass is still given, since it writes nothing.

**The page's own reads send the header as well.** The forms in what such a read brings back name a person only when it did.

**A new sign-in clears the other tabs** of whoever was there before, as a sign-out does. With sign-in off nothing changes.

## Every line inside the fence of a relayed answer is marked (27 Dec 2026)

A fence says where a writer's words begin and end; a script may read line by line. So what was written down for a person (an answer's note, a form field) stands in its fence with `    | ` before every line, the
first too. A question by a signed-in app keeps its lines as they were written.

## A page cannot move a button under a press (27 Dec 2026)

**Its place is kept inside the frame,** its height included, so it never covers the gallery's own controls.

**For half a second after anything in a question moved, a pointer's press on a question does nothing,** and the card says to press again. That line lies over the
card's upper edge and takes no room, so it moves no option and no Send. A key's press counts: it goes where the focus is,
wherever that stands.

**A move is anything that changes where a card, an option or a button stands on the screen, or how large it is.** All of them are
measured before and after a report of the page is applied: one pixel off a card's width can put a label on two lines, and
everything under it a line lower. Half a pixel is allowed, for rounding, and is counted from where the thing stood last, so
small steps add up. A move of one question holds for all of them, since a card that leaves uncovers what is under it.

**Scrolling counts too, whoever did it.** A script in the frame can scroll its own element into view or give it the focus; the
browser then scrolls the gallery's window as well, and nothing tells that from the reader's own scrolling, which over the
frame the gallery never sees. So after any scrolling a pointer's press waits, but only 350 ms from the last movement. That is
the shortest pause we call safe, by reasoning and not by a measurement of our own: people need about a quarter of a second,
some a little more, to hold back a hand already on its way, and a screen and a touch add their own delay. Whoever scrolls,
looks and then presses rarely gets there sooner. After a move by the page it stays half a second, which costs the reader nothing.

**A comment's card takes no pointer's press for half a second after it came up,** went to another comment, or was drawn anew with
other words or in another place; the gallery says so at the foot of the window. The page tells when a card opens, where and
on which comment. It also tells of a press on its own line, so the gallery cannot know that press for the reader's and gives
it no exception. A card the reader stepped to with Back or Forward still comes when and where the page answers, so there only
those two count at once: they settle nothing. When a card goes away by itself, the questions wait half a second as well,
since it may have lain over one.

**The panel of comments waits as well,** for half a second after the page's order of its marks sorted it again, a line or an
unfinished comment came into it, or a refresh changed it. It is watched on its own: the window's scrolling does not move it,
and a row the reader opened or a list they scrolled makes nothing wait. Resolve, Send, Delete, an option and whatever else
changes something wait; opening a row, a link, the search and closing the panel never do.

**So does the card a comment is written in.** The page can open it again with the words kept from before, and then its Send is on
at once; it can also put the first letter in, which turns Send on. Both count as a move. On a narrow window the card lies
over the panel, which waits after the page put it away.

**So do the gallery's other buttons on and over the page:** Remove on words that were not sent, Hide here on the strip of
changes, a form's Submit and the sheet it opens, Undo on a toast, Show it. They stand in the page's flow or at the window's
edge, so scrolling counts for them as it does for the questions, and so does a card or a sheet that lay over one and that the
page put away. What the reader's own act brought up or moved makes nothing wait: a toast, a row they opened, the answer in a
form's sheet. Restore stands on the History page, where no page is embedded.

**What goes by a press on it makes what it uncovered wait,** half a second: a card closed by its cross or by Resolve, a form's
sheet by Back, Close or a press beside it, a toast by Undo's answer, and a toast whose time is up. The page may have chosen
where it lay, and the second click of a double click lands on what is under it. Escape and a press beside a card make nothing
wait.

**A press is judged by where and when it began.** It counts when it ends on the button it began on and that button had stood
long enough by then. What the reader's own press or typing changes is no move, so an option and then Send go through at once.
The time of a press is the one its event carries, and the pause runs again from when the move was drawn, because a page can keep
the gallery's thread busy in between. Where nothing is drawn (a tab in the background), or the events carry another clock than
the gallery's, one press after a move is refused and the next, half a second later, counts. Half a second later means when it was
made: presses made just after a move can wait in the queue together, and a slow machine works through them for longer than that.
As long as the move is not drawn, a press that waited in the queue does not count either.

**Undo counts at once,** while that is all it does. After Resolve the card goes first and the toast comes up after it, so it is not something the card
uncovered: only the reader's own Resolve brings it up. Beside a card that stays (Delete, on a phone) it comes up above the
sheet and keeps its place when the sheet is drawn anew and lower. If something moves it later, it waits like the rest.

**A press waits once the window has the focus again** (28 Dec 2026). For half a second after the gallery's window got the focus back
from another window, no press on a question, a comment or one of those buttons counts, and the gallery says to press again. The
other window may have lain over a button and closed at the first press of a double click. A key's press waits too, 0.8 s, since a
key goes to whichever window has the focus: one held down goes on in the gallery, and its first repeat comes 510 to 600 ms after
the return. A press that finds the window without the focus is refused once, and the wait begins there. From the page's own frame
to a button nothing waits. The browser's address bar counts as another window.

**That is looked up ten times a second, not told by an event.** While the page's frame has the focus, the gallery hears nothing
when another window takes it and nothing when it comes back; its own `focus` comes after the press began (Chromium, Firefox and
WebKit agree). `document.hasFocus()` tells the two apart. So there is one timer. It runs from the gallery's `blur` until something
of the gallery's own has the focus, asks the server nothing, and never runs in a page nobody has touched. A look more than half a
second late counts as "was away", because a page can keep the thread busy: one press too many, never one that was not meant. It
counts once: that press gives the gallery the focus of its own, and from then on events tell of every other window. A window
that opens and closes again between two looks, within 100 ms, is not noticed: the first press would have to come in just that
time, and a page cannot choose it. A `focus` without a `blur` before it counts as "was away" too: Chromium sent no `blur` when the
gallery's first other window opened (28 Dec 2026, a trial with real windows). **Not chosen:** events alone, which miss a window that opened from the page and closed; a wait after every step from the page to a
button, which every reader would pay for each answer.

**The Inbox waits the same way** (28 Dec 2026), with the same code (`_BACK_JS`), in a script of its own, `/inbox.js`: an option
and Send count half a second after the window got the focus back, a key's press after 0.8 s. The Inbox frames no page and nothing
in it moves, so the rest of the gallery's guard has no place there. Links in a card change nothing and never wait, nor does the
remark's box: a reader who comes back from another window by pressing a link gets there at once.

**A button that comes to send in the place where it stands waits as well:** Undo, once it says "Undo and send". The second press
of a double click was meant for Undo.

**A message that changed nothing is not measured.** Measuring every button for each message kept the gallery too busy to draw
or to hear a press when a page sent hundreds a second. No change in the document, no scrolling and no other focus since the
last look means that the message moved nothing; what the reader does is always measured. For a message no script of the gallery
acts on, not even the scrolling is read: that alone kept a busy page's gallery without time to spare. A scroll found later is found
by its own event, by a press, or before the next message that is acted on, and counts as what it was.

**Known limit:** a page that moves its questions, or scrolls the window, every 300 ms keeps a pointer's press from ever
counting. Keys still work; a phone has none. It is left so, because it fails to the safe side: nothing is sent that the reader
did not mean, and a page that wants no answer can as well not ask.

**Known limit:** a flood of `artifact-...` messages with ids nobody knows is still measured twice a message, since scripts here act
on that kind. It makes the page slow and lets no wrong press through, and a page can make itself unusable anyway by moving its
questions.

## A page on the home screen (1 Jan 2027)

Any page can be saved to a phone's home screen with an icon of its own; no offline mode, service worker or notifications.

**The icon travels inside the page, as `data:`.** WebKit fetches an icon without cookies (`IconLoader.cpp`), so one behind the
sign-in would never arrive. **Not chosen:** an open address by page id, which tells a stranger about the page; a signed address,
one more secret that outlives the reader's access. The manifest is behind the sign-in and fetched with the cookie.

**Its scope is the page's own address, not the gallery.** Chrome on Android asks the phone which installed app opens an address
(`WebApkValidator.java`), so with the scope `/` the first page saved would claim every other page.

**The thumbnails' browser draws it**, for one font more (`fonts-noto-color-emoji`) and no image library. The drawing checks
itself: with no glyph or no colour font the title's letter stands in, then a dot. Pages from before are drawn at start-up.

**An agent may upload a picture instead (2 Jan 2027):** `icon_picture`, a square PNG of 180 to 1024 pixels a side and at most
300 KB. The bytes sent are never served: the same browser draws them to the same sizes, kept by the picture's sha256, and
the emoji or letter stands in when it cannot, and when the browser gives no answer the picture is tried again later. What is
drawn goes with the last page that has the picture. What the picture leaves open is white. Never an address, which Ream would have to
fetch, and no SVG, which is a document. Not over MCP: a model would have to write the picture out as base64.

**Known limit:** without a browser there are no icons and the phone makes its own. A letter the image has no font for (Chinese,
say) is a dot. Chrome on Android sends Google the name, address and icon of a page somebody saves, to build the small app.
