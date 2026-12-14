# Personal machines (agents design, slice 4)

A key's agent is shared by default. The owner can mark it as one person's machine: it then reads
what that person reads (for the owner, every live page, pages closed to agents included, never the
trash) and still changes only its own pages. Nothing changes until a machine is marked.

Mark: the Machines page (`/machines`, the owner only): "Belongs to", then Save. Or on the pod:
`artifacts-admin set-agent-person <agent> <person-id>`. Undo: choose "Shared" on the page, or
`artifacts-admin clear-agent-person <agent>`. Both take effect on the key's next request; the key
need not be rotated. The agent must hold a LIVE key (a revoked-only agent is refused; the Machines page answers a revoked key id with the same 404 as an unknown one) and the person must exist (`person` table); an app
agent (connected through `/mcp` sign-in) already belongs to its person and is refused.
A person who cannot sign in yet (anyone but the owner while `people.OPEN_SIGN_IN` is False;
`people.can_sign_in`) is listed as "(cannot sign in yet)", and saving a machine for them says so:
the mark is allowed, but its questions wait for an answer until they can sign in.

What follows: the agent's questions go to its person; `GET /api/v1/me` and MCP `whoami` add
`belongs_to` and `shown_as`; a rename will not merge it with an agent of another person
(`refused: ... different people`); `change-owner` moves the owner's marked machines to the new id.

Comments: a personal key may post plain comments on every page it can read, as a shared key does on
pages open to agents. Its reads widen, and with them where it may comment; it changes only its own pages.

Retiring a machine: revoking the agent's last live key deletes its personal mark in the same
transaction (revoking one of several live keys, a rotation or a move keeps it). A machine connected
afterwards under the same name starts as a shared key. The trade-off: `person_of` and `key_reach` do
not look at whether a key is live (the mark is the whole test), so the row must go with the last key.
Once the row goes, the retired machine's pages count as shared: its open questions go back to the owner
and another person loses read of its closed pages. Mark the new machine again to restore that.

Expiry is not retirement: a rotating key that lapses (not replaced within two weeks) sets no
`revoked_at`, so it clears nothing and the mark stays, on purpose. Only a revocation of the agent's
last live key deletes the mark. A weekly rotation, and a machine connected again after a lapse
under the same name ("same agent, new machine" on the approve page), therefore keep it: the new
key reads as the person does. Because the owner would otherwise hand a person's read reach to a
new machine unknowingly, the approve page names it when the existing agent is marked: "<agent>
belongs to <person>: this machine will read what <person> reads." To start the new machine
shared instead, approve it as a new agent (another name), or clear the mark afterwards.
(`tests/test_personal_key.py`: rotation, expiry, approve page.)

Rollback: an older image ignores `agent_person`, so a personal key narrows back to a key's reach.
