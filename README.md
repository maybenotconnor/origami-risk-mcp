# origami-risk-mcp

A read-only MCP server for Origami Risk. It lets people use Claude, or any MCP client, to find and read
data in their company's Origami tenant. Each company hosts its own copy, and people sign in with company SSO.

Unofficial; not affiliated with Origami Risk. **Not yet tested against a real tenant.** See
[Assumptions](#assumptions).

| Tool | What it does |
|---|---|
| `list_domains` | Lists the record types that can be read |
| `describe_domain` | Lists a record type's fields, or one field's valid codes |
| `query_records` | Filters, sorts, and pages through records |
| `get_record` | Gets one record by ID |
| `list_related` | Lists the notes, emails, or files on a record |
| `read_file` | Reads the text of a PDF, Word, Excel, or plain text file, in chunks |

## Who can see what

One deployment uses one Origami API user. **Everyone who can sign in sees everything that API user can see.**

- Your identity provider decides who can sign in. Assign the app only to the people who should have it.
- The API user's Origami role decides what they can read. Give it a read-only role.
- For two access levels, run two copies with two API users.

## Try it with sample data

You need [uv](https://docs.astral.sh/uv/). Start the fake Origami API and leave it running:

```bash
uv run python tests/fake_origami.py
```

In another terminal, add the server to Claude Code from this folder:

```bash
claude mcp add --env ORIGAMI_BASE_URL=http://127.0.0.1:9000/OrigamiApi --env ORIGAMI_ACCOUNT=demo --env ORIGAMI_USER=api@example.com --env ORIGAMI_PASSWORD=demo-password --env ORIGAMI_CLIENT_NAME=Demo --transport stdio origami-demo -- uv run --directory "$PWD" origami-risk-mcp
```

Then ask: *Which submitted proposals take effect in the next 30 days, and what do their attached reports say?*

This mode (stdio) has no sign-in. Use it only on your own computer.

## Deploy

### 1. Create the Origami API user

Ask your Origami administrator for an API user with a read-only role. You need the environment name, account,
user, password, and client name.

### 2. Register the app with your SSO provider

Any OpenID Connect provider should work. Create a confidential web application with:

- Redirect URL: `https://YOUR-HOST/auth/callback`
- Scopes: `openid profile email`
- Access limited to the people who should see this data

The provider must sign ID tokens with RS256, which is the usual default.

### 3. Set the environment variables

Copy `.env.example` to `.env` and fill it in.

| Variable | Value |
|---|---|
| `ORIGAMI_BASE_URL` | `https://{environment}.origamirisk.com/OrigamiApi` |
| `ORIGAMI_ACCOUNT`, `ORIGAMI_USER`, `ORIGAMI_PASSWORD`, `ORIGAMI_CLIENT_NAME` | The API user's sign-in details |
| `OIDC_CONFIG_URL` | Your provider's `/.well-known/openid-configuration` URL |
| `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET` | From step 2 |
| `PUBLIC_URL` | The HTTPS address people will use, without `/mcp` |
| `JWT_SIGNING_KEY` | A long random value: `openssl rand -base64 32` |
| `OIDC_SCOPES` | Optional. Some providers need `openid profile email offline_access` to keep people signed in |
| `PORT` | Optional. Default `8000` |

### 4. Run it

```bash
docker build -t origami-risk-mcp .
```

```bash
docker run -d --name origami-risk-mcp --env-file .env -p 127.0.0.1:8000:8000 -v origami-risk-mcp:/data origami-risk-mcp
```

Put a reverse proxy with HTTPS in front of port 8000. Run one container per deployment.

The volume holds FastMCP's sign-in records, encrypted. Without it, people must sign in again whenever the
container is replaced. No Origami data is stored. The Origami token is kept only in memory.

### 5. Connect Claude

- **Claude:** in the connector settings, add a custom connector with the URL `https://YOUR-HOST/mcp`. On a
  Team or Enterprise plan, an owner adds it first. Claude must be able to reach the URL from the internet.
- **Claude Code:** run the command below, then use `/mcp` to sign in.

```bash
claude mcp add --transport http origami https://YOUR-HOST/mcp
```

## Logs

Each tool call writes one JSON line to stderr: person, tool, domain, filter or record ID, and result. Record
contents are never logged, but **filter values are**, so a search for a claimant's name puts that name in the log.

```
2026-12-28 09:14:02,118 {"person": "ada@example.com", "tool": "query_records", "domain": "Claim", "filters": [{"field": "Status", "operator": "eq", "value": "O"}], "result": "ok", "matched": 642, "returned": 100}
```

## Limits

- Filters are combined with AND. For OR on one field, give `eq` a list of values.
- Filter values cannot contain a backslash, because Origami does not document how to escape one.
- `query_records` makes a second request, for the data dictionary, to find the ID field that keeps paging stable.
- `read_file` downloads the file again for each chunk, because nothing is cached.
- No OCR. A scanned PDF is reported as having no readable text.

## Assumptions

The Origami docs do not settle these. Check each one against a real tenant.

**Errors and limits**

1. Errors look like `{"status": "fail", "exception": "..."}`. The docs show this for two endpoints. Other
   shapes are passed on as plain text.
2. A rejected token returns HTTP 401. The server then signs in again and retries once.
3. Rate limits are not documented. The server does not slow down or retry when it hits one.

**Filters**

4. Values with anything except letters, digits, spaces, and `_ . + -` are put in double quotes, and Origami
   reads quoted text literally.
5. Coded fields such as `Status` are filtered by code (`U`). The docs also show filtering by description
   (`Open`), so Claude is told to try that second. Which one works for longer code lists is not documented.
6. Relative dates such as `+30` work with every date operator. The docs show only `gt` and `lt`.

**Responses**

7. `/api/Domains` returns `Name`, as in the API reference. The getting-started guide shows `DomainName`.
8. The data dictionary marks each domain's ID field with `IsPrimaryKey`. If it does not, paging depends on
   the sort Claude chooses.
9. Notes, emails, and files have no documented total. `matched` is null until the last page is reached.
10. Notes return only `NoteID` and `Body`, the two documented columns. If the API user can read the `Note`
    domain, `get_record` can show the rest.
11. The total for a long code list is in a top-level `TotalCount`.
12. A file with empty `Contents` is stored outside Origami.
13. A linked record's name is requested by dropping `ID`: `Location` for `LocationID`. The docs show only this
    example.
14. The login token in a file's `DownloadURL` is always in a `_logintoken` parameter. The server removes it.

Also not yet known: whether `query_records` and `get_record` can reach a proposal's coverages and schedules.

## Development

```bash
uv run pytest
```

The tests use the fake Origami API and a stand-in SSO provider, so they need no accounts.

The final name is not decided yet.

## License

[MIT](LICENSE)
