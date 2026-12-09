"""Who may read a page (agents design, slice 2, docs/agent/specs/2026-11-26-agents-and-watching-design.md).

`reads_sql` is the one predicate for "this person's signed-in app may read this page", as a WHERE
clause every store check and listing shares, so they cannot drift apart: a page
of one of the person's personal agents (an app's `mcp_agent.person`, a key's `agent_person.person`; a
personal key also reads its own page through the second, never through its name), or a page open to agents
(`artifact.agents_can_read`), never one in the trash. An agent (`agent_reads_sql`) also reads a
page that names it in `page_reader`. The owner reads every live page, as the
owner's app always has. A page closed to agents that belongs to another person, or to a shared
agent, is not readable, and the caller answers it as a page that is not there.

Step 4 (private until shared) changes only this function.
"""

from __future__ import annotations

from ream import people


def reads_sql(person: str, table: str = "artifact") -> tuple[str, tuple]:
    """The clause (no `deleted_at` test: the caller has its own) and its parameters."""
    if person == people.owner_person().id:
        return "(1 = 1)", ()
    clause = (
        f"({table}.agent in (select agent from mcp_agent where person = %s"  # noqa: S608 -- `table` is a fixed name from the caller, `person` a placeholder
        " union select agent from agent_person where person = %s)"
        f" or {table}.agents_can_read)"
    )
    return clause, (person, person)


def person_may_read(conn, person: str, artifact_id: str) -> bool:
    """Whether `person` may read the page `artifact_id`: `reads_sql` run for one page. Call
    sites outside this module ask here, so the clause is built in one place."""
    clause, params = reads_sql(person)
    return (
        conn.execute(
            f"select 1 from artifact where id = %s and {clause}",  # noqa: S608 -- `clause` is reads_sql's fixed text
            (artifact_id, *params),
        ).fetchone()
        is not None
    )


def agent_reads_sql(
    agent: str, person: str | None, table: str = "artifact"
) -> tuple[str, tuple]:
    """The one predicate for "the agent `agent` (a key, or an app agent) may read this page", as a
    WHERE clause and its parameters. Every agent-side read check and listing builds it here, so the
    sites cannot drift apart (`tests/test_read_predicate_sites.py` fails for an
    `agents_can_read` condition anywhere else).

    `person` is who `agent` reads as: None for a shared key (its own pages and pages open to agents),
    a person for a personal key or an app agent (`reads_sql`, plus its own pages). The owner's
    person reads everything. No `deleted_at` test: the caller has its own.

    A page's named readers (`page_reader`) read it as the agent they name, whoever that agent
    belongs to: the grant never widens to a personal key's person (`reads_sql` knows nothing of
    it), and only `agent` itself matches."""
    if person is None:
        base, params = f"{table}.agent = %s or {table}.agents_can_read", (agent,)
    else:
        clause, person_params = reads_sql(person, table)
        if person == people.owner_person().id:
            return clause, person_params
        base, params = f"{table}.agent = %s or {clause}", (agent, *person_params)
    named = (
        f"({base} or exists (select 1 from page_reader r"  # noqa: S608 -- `table` is a fixed name from the caller
        f" where r.artifact_id = {table}.id and r.agent = %s))"
    )
    return named, (*params, agent)
