# Using Tracjo from AI applications (MCP)

Tracjo is a server of the [Model Context Protocol](https://modelcontextprotocol.io/)
(MCP): AI applications such as Claude Code, Claude Desktop or an IDE can
search, read and change the tickets, the wiki, the roadmap and the rest of
the site on behalf of a user, with the permissions of that user.

Trac has nothing like it. The code is in `tracjo/mcp`.

## Giving access

An application acts for a user who has the `MCP_ACCESS` permission. Nobody
has it in a new environment but the administrators (`TRAC_ADMIN`):

```sh
tracjo-admin permission add authenticated MCP_ACCESS   # all the users
tracjo-admin permission add joe MCP_ACCESS             # one of them
```

Granting it to `anonymous` lets applications in without any authentication,
to do what anonymous visitors can.

After upgrading from a version without MCP, run `tracjo-admin upgrade`, which
creates its tables.

## Connecting an application

**Over HTTP.** The address to give to the application is the URL of the site
followed by `/mcp`. The application opens a page of the site where the user
logs in, chooses what it may do, and is sent back:

```sh
claude mcp add --transport http tracjo https://trac.example.org/mcp
```

**With a token.** For scripts and for the applications that cannot open a
page, users create a token under *Preferences*, *AI Applications*. An
administrator can do it for them with `tracjo-admin mcp add_token joe "Nightly
report" --scope read`. It goes in a header:

```sh
claude mcp add --transport http tracjo https://trac.example.org/mcp \
    --header "Authorization: Bearer tracjo_..."
```

**On the machine of the site.** The application runs the server itself and
talks to it through the standard streams. Whoever can run the command has
access to the environment already: it asks for no token, and `--user` says
whom it acts for (an anonymous visitor by default).

```json
{
  "mcpServers": {
    "tracjo": {
      "command": "/srv/tracjo/src/.venv/bin/tracjo-admin",
      "args": ["mcp", "serve", "--user", "joe"],
      "env": {"TRACJO_ENV_DIR": "/srv/tracjo/env"}
    }
  }
}
```

### Scopes

A token allows one of these, within the permissions of the user:

| Scope | Allows |
|---|---|
| `read` | to read |
| `write` | also to create and change things: the history keeps what they were |
| `admin` | also to delete things permanently |

Applications ask for `write` to begin with, and come back to the user when
they need `admin`. The applications that support it also have the user confirm
each deletion.

### Ending access

Users revoke applications and tokens under *Preferences*, *AI Applications*,
administrators with `tracjo-admin mcp list` and `tracjo-admin mcp revoke
<id>`. Deactivating the account or removing `MCP_ACCESS` ends everything at
once; changing the password does not.

## What applications can do

| About | Tools |
|---|---|
| the site | `get_project_info`, `search`, `get_timeline` |
| tickets | `query_tickets`, `get_ticket`, `create_ticket`, `update_ticket`, `batch_update_tickets`, `edit_ticket_comment`, `delete_ticket`, `delete_ticket_comment` |
| wiki | `list_wiki_pages`, `get_wiki_page`, `get_wiki_page_history`, `diff_wiki_page`, `write_wiki_page`, `edit_wiki_page`, `rename_wiki_page`, `delete_wiki_page` |
| roadmap | `list_milestones`, `get_milestone`, `create_milestone`, `update_milestone`, `delete_milestone` |
| reports | `list_reports`, `run_report` |
| attachments | `get_attachment`, `add_attachment`, `delete_attachment` |
| source code | `list_source_directory`, `read_source_file`, `get_source_log`, `get_changeset`, `diff_source` |

Users are only offered the tools they have the permissions for, of the modules
that are enabled; deleting tickets needs the optional
`tracjo.contrib.ticket.deleter` component, as on the pages. The
administration of the site is not accessible, and reports can be run but not
written, since they contain SQL.

Tools submit the forms of the web pages: the workflow, the fine-grained
permissions, the checks of plugins, the detection of conflicting changes and
the notifications all apply. E-mail addresses are hidden from those who do not
have `EMAIL_VIEW`.

Wiki pages, tickets, milestones, reports, changesets, files and attachments
are also *resources*, named `trac://wiki/WikiStart`, `trac://ticket/42`,
`trac://source/trunk/README?rev=12`... (see `tracjo/mcp/resources.py`), and
there are *prompts* to triage a ticket, to report on a milestone, to write
release notes and to review a changeset.

Anybody who can write on the site can write instructions meant for the models
that read it. Tell users to review what their application does, above all with
a `write` or `admin` scope on a site open to the public.

## Configuration

| Option | Meaning |
|---|---|
| `[mcp] instructions` | What applications should know of the project, such as its conventions |
| `[mcp] rate_limit` | Requests per minute for each user (default 300, 0 for no limit) |
| `[mcp] dynamic_registration` | Whether applications can register by themselves (default yes). Registering gives no access |
| `[mcp] client_metadata_documents` | Whether applications can be identified by the URL of a document, which the site retrieves (default yes) |

To turn MCP off, disable `tracjo.mcp.*` in the `[components]` section;
disabling only `tracjo.mcp.oauth.*` leaves personal tokens.

## Deployment

- Use HTTPS, and have Django know it behind a proxy
  (`SECURE_PROXY_SSL_HEADER`, see [DEPLOYMENT.md](DEPLOYMENT.md)): the
  addresses given to applications come from the request.
- The web server must leave `/mcp` and `/.well-known/oauth-*` to Tracjo,
  without asking for a password there, and pass on the `Authorization`
  header. Apache with `mod_wsgi` needs `WSGIPassAuthorization On`.
- Any server will do, but only an ASGI server (uvicorn) notifies the
  applications of changes: the connections that this keeps open would each
  hold a thread of a WSGI server.
- The requests are counted for the rate limit in Django's cache, which is
  separate in each process by default.
- If the site is below a path (`https://example.org/trac`), some applications
  look for `https://example.org/.well-known/oauth-authorization-server/trac`
  first. Those that stop there need the web server to pass it on as
  `/trac/.well-known/oauth-authorization-server`.

## Adding tools

Plugins add tools, resources and prompts with the interfaces of
`tracjo/mcp/api.py`:

```python
from typing import Annotated

from tracjo.core.components import Component
from tracjo.mcp.api import IMcpToolProvider, mcp_tool


class VoteTools(Component, IMcpToolProvider):
    @mcp_tool("Vote for a ticket", scope="write", requires="TICKET_APPEND")
    def vote(self, ctx, ticket: Annotated[int, "Number of the ticket."]):
        """Vote for a ticket on behalf of the user."""
        ctx.perm("ticket", ticket).require("TICKET_APPEND")
        ...
        return {"ticket": ticket, "votes": 12}
```

`requires` only decides who is offered the tool: it has to check the
permissions on what it accesses. `ctx.submit` gives a form to a module, with
its rules; `ctx.confirm` asks the user before something that cannot be undone;
a `TracError` tells the model what to correct.

## The protocol

Tracjo speaks version 2026-07-28 of the protocol, which is stateless, and the
versions with an `initialize` request, from 2024-11-05 to 2025-11-25, without
sessions. It implements tools, resources, prompts, completion, elicitation and
subscriptions, and the authorization specification: OAuth 2.1 with PKCE for
public clients, protected resource and server metadata, client ID metadata
documents and dynamic registration. Not implemented, as they are optional:
progress notifications, and logging, sampling and roots, which the protocol
deprecates. Versions before 2026-07-28 get no notification of changes, and no
confirmation by the site.

`tracjo/mcp` has no dependency. Its tests run the client of the official SDK
against it (`tests/test_sdk.py`), which the development dependencies include.
