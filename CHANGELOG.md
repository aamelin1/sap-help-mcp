# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.3.1] — 2026-12-15

### Fixed

- With product and version selected, SAP Help search checks technical identifiers
  such as `FAGL_FCV`, `F110` and `MIRO` against the requested edition. A code can
  appear anywhere in the topic, including after the first read part. Excerpts
  show the matching text. A similar name or a hit in another release is insufficient.
- Rank up to 20 hits per search before applying the output limit. Check at most
  five distinct candidate pages. Use guide titles, topic text and direct program
  references to distinguish similar titles and support longer English queries.
- Search and read responses include `guide` when available. A failed candidate
  request marks the search as partial.

## [1.3.0] — 2026-12-14

### Added

- Search results include machine-readable `product_id` and `version_id` alongside display names.
- When a product and version are pinned and title matches are weak, SAP Help search
  checks up to five additional topics from the same product. Only pages opened in
  the requested edition can supply a new result. Their excerpts come from that edition.
- `sap_help_status` reports the last uncached request per host. HTTP errors now
  distinguish a Cloudflare browser challenge from a missing page.

### Fixed

- Corrected the S/4HANA on-premise product filter and retained the old spelling as an alias.
- SAP Help search ranks title matches first and removes duplicate page URLs.
- SAP Help reads check the release and reject mismatched topics. The last part
  stops pagination and out-of-range requests return an explicit error.

Community search and reading still use the existing API. A browser challenge can
prevent access.

## [1.2.3] — 2026-08-03

### Fixed

- The read tools take `url`, the same name the searches return, and accept `ref` as an
  alias. Observed in a local model's trace: `sap_help_search` offered both `url` and
  `ref` with identical values, the model passed `url` into a parameter declared as
  `ref`, and three tool calls were rejected before it guessed. On the community side the
  mismatch was guaranteed — search returns only `url`, while the read tool demanded
  `ref`.
- `sap_help_search` results no longer carry a duplicate `ref` field. Two names for one
  value is what created the choice in the first place.

## [1.2.2] — 2026-08-03

### Fixed

- Blog articles really are labelled as articles now. 1.2.1 decided this from
  `message_type`, which for a blog post still comes back as a forum type, so a live
  article was read as a "Question" all the same. The URL says it plainly and is what
  search hands over: `ba-p` is an article, `qaq-p` a question, `td-p` a discussion.

## [1.2.1] — 2026-08-03

### Fixed

- A blog article is no longer presented as an unanswered question. `sap_community_search`
  returns blog posts alongside Q&A, and reading one labelled it "Question", reported
  `replies: 0` and then warned that nothing was marked as an accepted solution — advice
  that makes no sense for a published article. Threads now report `kind`, headings say
  Article and Comment where that is what they are, and the accepted-answer warning is
  limited to questions that actually have replies. Found by reading a real blog post
  rather than a fixture.

## [1.2.0] — 2026-08-03

### Added

- `sap_community_read(ref, part?)` — a whole forum thread: the question and every reply
  in order, each with its author, date and kudos, and the accepted answer marked. Until
  now the forum could only be searched, and search returns `search_snippet`, which the
  forum truncates after a line or two of the opening post. On a forum that is rarely
  where the answer is; the fix tends to be several replies down, sometimes contradicting
  the question's own assumptions. Half of what the server exists for was stopping at a
  snippet.

  The response also reports whether an accepted answer exists at all, because an
  unsolved thread is a set of suggestions rather than an answer, and says so.

  Threads are paginated like documentation pages, and a link pointing at a reply rather
  than at the thread is resolved to its root.

### Fixed

- SAP identifiers keep their underscores. markdownify escapes them by default, so
  `FAGL_BSBW_HISTRY` reached the model as `FAGL\_BSBW\_HISTRY` — which it could then
  quote back or feed into the next search. Affected `sap_help_read` too, wherever an
  identifier appeared outside a code span.

## [1.1.0] — 2026-07-27

### Changed — breaking

- Every tool is renamed to carry a `sap_` prefix. An MCP server has no idea what else
  is connected in the user's client, and generic names collide: a sibling SAP Notes
  server exposing plain `search` and `fetch` was found shadowing a web-search server's
  tools of the same name, with the model routing to whichever it happened to see.

  | Before | After |
  |---|---|
  | `help_search` | `sap_help_search` |
  | `help_read` | `sap_help_read` |
  | `community_search` | `sap_community_search` |
  | `web_status` | `sap_help_status` |

  Nothing else about the tools changed — same arguments, same responses. Update any
  prompt, skill or instruction that names a tool explicitly; clients discover the new
  names on their own. No aliases are kept: the user base is small enough that a clean
  break now is cheaper than two names forever.

- `sap_help_status` renames two response fields to stop mirroring tool names, so a
  future rename does not ripple into the output: `help_search_endpoint` →
  `search_endpoint`, `help_read_endpoints` → `read_endpoints`.

- The bundle's display name is shortened from "SAP Help & Community Search" to "SAP
  Help". Claude Desktop derives the tool namespace from it, so the old one produced
  `mcp__SAP_Help___Community_Search__sap_help_search` — twice the length, with three
  underscores where the ampersand was. The companion SAP Notes bundle already reads
  `mcp__SAP_Notes__…`; the two now match.

## [1.0.3] — 2026-07-27

### Fixed

- Second attempt at the Windows install failure below. The interpreter is now requested
  through `.python-version` and `tool.uv.python-preference`, files uv reads whenever it
  operates on the bundle directory — which is what the install step does. The 1.0.2
  attempt put the flags in the manifest's `mcp_config`, which only governs launching an
  already-installed server, so the install still ran against the system's 32-bit
  CPython 3.11.

  Confirmed on the reporting host: uv now resolves a 64-bit interpreter and no longer
  attempts to compile `cryptography`. On a 64-bit machine the only visible change is
  that the bundle downloads a managed CPython 3.13 on first use instead of borrowing a
  system one.

### Documented

- Troubleshooting for `Missing expected target directory for Python minor version link`,
  a uv bug on Windows ([astral-sh/uv#19622](https://github.com/astral-sh/uv/issues/19622))
  that surfaces once uv starts managing its own interpreter: a dangling junction in its
  Python store which uv cannot repair, and the two commands that clear it.

## [1.0.2] — 2026-07-27

### Fixed

- Attempted to fix an extension install failure on Windows machines that have a 32-bit
  Python: `cryptography` — a transitive dependency of every MCP server SDK, unused by
  this server — publishes no 32-bit Windows wheel, so uv compiled its Rust extension
  and failed for want of an MSVC linker. **This attempt did not work**: the flags were
  added to the manifest's `mcp_config`, which the install step does not consult. Use
  option B on affected machines. Only the bundle is affected; `uvx` was always fine.

### Changed

- `uvx sap-help-mcp@latest` is now the documented command. Plain `uvx sap-help-mcp`
  resolves a version once and then reuses its cached environment, so it never picks up
  a new release; `@latest` refreshes the cache on each start.
- Documented the Claude Desktop config path for Microsoft Store installs, which
  differs from the installer's, and how to open the file in use from the app itself.
- Added a quick start above the rationale, and an option for running from a downloaded
  bundle on machines that cannot reach PyPI.
- Dropped the HTTP self-hosting section from the README. The mode is still in the code
  and described in `docs/ARCHITECTURE.md`.

## [1.0.1] — 2026-07-26

### Fixed

- `help_read` no longer leaks the portal's DITA toolchain into the page text. Pages
  carry XML processing instructions such as `<?sap-ot … text="…" xtrf="file:/home/…">`,
  which the HTML parser surfaces as text, so their attributes — including build paths
  from SAP's build machine — ended up in the markdown. They are now collapsed to the
  label in their `text=` attribute, which is where the visible link text actually
  lives: dropping them instead would delete the subject of the sentence.
- Customizing paths are readable again. They are rendered as a chain of labels
  separated by `navstep.gif` images, which previously appeared as image markup
  between every step; the navigation gifs are now replaced with `→`.

## [1.0.0] — 2026-07-26

First public release.

### Added

- `help_search` — live search over help.sap.com, including the Support Content
  (Expert Content wiki) space, with optional product and version filters.
- `help_read` — full page text as markdown, paginated for long pages via the
  three-step `deliverableMetadata` → `pagecontent` chain.
- `community_search` — SAP Community search with client-side relevance ranking,
  working around the Khoros LiQL `MATCHES` OR-semantics and unranked results.
- `web_status` — version, source endpoints and cache state.
- HTTP transport with bearer-token authentication and an open `/health` endpoint,
  for self-hosted deployments.
- Distribution as a PyPI package (`uvx sap-help-mcp`) and as an MCPB bundle
  (`.mcpb`, server type `uv`) for one-click installation in Claude Desktop.
- Offline test suite and `python -m sap_help_mcp.probe` for live source checks.

[1.3.1]: https://github.com/aamelin1/sap-help-mcp/releases/tag/v1.3.1
[1.3.0]: https://github.com/aamelin1/sap-help-mcp/releases/tag/v1.3.0
[1.2.3]: https://github.com/aamelin1/sap-help-mcp/releases/tag/v1.2.3
[1.2.2]: https://github.com/aamelin1/sap-help-mcp/releases/tag/v1.2.2
[1.2.1]: https://github.com/aamelin1/sap-help-mcp/releases/tag/v1.2.1
[1.2.0]: https://github.com/aamelin1/sap-help-mcp/releases/tag/v1.2.0
[1.1.0]: https://github.com/aamelin1/sap-help-mcp/releases/tag/v1.1.0
[1.0.3]: https://github.com/aamelin1/sap-help-mcp/releases/tag/v1.0.3
[1.0.2]: https://github.com/aamelin1/sap-help-mcp/releases/tag/v1.0.2
[1.0.1]: https://github.com/aamelin1/sap-help-mcp/releases/tag/v1.0.1
[1.0.0]: https://github.com/aamelin1/sap-help-mcp/releases/tag/v1.0.0
