# figma-snapshot: setup, layout and limits

## Token

The script needs a Figma personal access token (Figma → Help and account → Account settings → Security → Personal access tokens). Read-only scopes are enough: `file_content:read`, `file_metadata:read`, `file_versions:read`, and `file_comments:read` for `comments`. A token without that scope gets a 403 on `comments`; `pull` then keeps the last fetched comments and goes on.

Store the token in 1Password without it touching the clipboard history, shell history or `argv`:

```sh
read -rs "tok?Figma token: " && op item create --category "API Credential" --title "Figma PAT" --vault <vault> "credential=$tok" >/dev/null && unset tok && echo && echo stored
```

`$(pbpaste)` doesn't work for this: it reads the clipboard when the command runs. If the user copied the command itself, the item stores the command text. Check an item without revealing it by printing only its length and the `figd_` prefix.

## targets.json

```json
{
  "op_ref": "op://<vault>/<item>/credential",
  "targets": [
    {"name": "my-file", "file_key": "<key from the URL>", "nodes": ["12:345"]}
  ]
}
```

`nodes` takes any node id: a page, a section or a single frame. `add <url>` fills `file_key` and `nodes` from a design URL (`node-id=12-345` becomes `12:345`; a branch URL uses the branch key).

Three kinds of target, by how much of the file they follow:

| Target | Config | `check` | `pull` |
|---|---|---|---|
| Check-only | `"nodes": []`, no `watch`. `add <file-url>` with no `node-id` | Who changed the file and when. Records the version it reported, so exit 10 never fires for it | Skipped, no call |
| Watch | `"watch": {"0:1": "Page name"}` | As any target | Adds the watch ids to the same `/nodes` call and stores one hash per top-level frame (a section's frames one level down). Nothing is rendered or written except `state.json` and a `CHANGES.md` entry naming the frames added, changed or removed |
| Snapshot | `"nodes": ["12:345"]` | As any target | The full snapshot below |

A target can have both `nodes` and `watch`. The watch labels are only for people; reports use the names from Figma.

- `add <url> --watch` registers the URL's node as a watch node. No API call.

A watched node is fetched at full depth, in the same call as the snapshot nodes. Measured on a 33-page file (30 Nov 2026): the combined `/nodes` response was 485 MB and took 77 s. Three working pages were 106 to 131 MB each, while most pages were under 15 MB. So watch only the nodes you need; there is no command to watch every page.

If the owner of a file blocks exports for viewers, `/versions` returns 403 "Export forbidden". `check` still reports the file's last edit, just without the version history.

Optional `"tier1_monthly_budget": 15` (the default) caps the Tier 1 calls this snapshot dir makes per UTC month. It is our own spending limit, not Figma's (see Rate limits). Optional `"tier1_weekly_warning": 7` (the default) prints a warning on stderr, and never refuses, when that many successful Tier 1 calls were already made in the last 7 days, across month boundaries. It shows before each Tier 1 call and in each `--dry-run` that would spend one. Optional `"mcp_monthly_budget": 15` (the default) caps the Figma MCP tool calls logged in `mcp-ledger.json` over a rolling 30 days (see Rate limits).

Optional `"token_expires": "YYYY-MM-DD"`: the date the token expires, as shown when it was created. The Figma API never reports it, so without this field an expired token only shows up as an HTTP 403 mid-task. With it, `check` and `pull` warn on stderr from 14 days before.

## Drift check config

Optional `code_tokens` per target turns on `drift` (and the summary at the end of `pull`):

```json
"code_tokens": {
  "css": "../../web/src/styles.css",
  "names": ["--color-{slug}", "--{slug}"],
  "scales": {"Space/": "--spacing"},
  "aliases": {"Type/Body": "--text-base"},
  "extra_tokens": {"--spacing": "0.25rem", "--text-base": "1rem"}
}
```

- `css`: the file that declares the tokens, relative to the snapshot dir. Light theme only: the first declaration of each name, outside `@media` and dark selectors. `var()` chains are followed.
- `names`: templates tried in order to turn a Figma variable name into a CSS custom property. `{slug}` is the name lowercased with `/` and spaces as `-` (`Background/Button/Primary` → `background-button-primary`).
- `scales`: Figma name prefix → CSS property that the name's trailing number multiplies, for scales with no property per step, such as Tailwind v4 spacing (`Space/3` = 3 × `--spacing`).
- `aliases`: exact Figma name → CSS property, for names no template fits.
- `extra_tokens`: values the CSS file doesn't declare, such as framework defaults.

Colors are compared as hex plus alpha: hex, `rgb()`, `hsl()`, bare `H S% L%` triplets and `oklch()` are read. Sizes are compared as px (px or rem). A code value in any other format is listed under "Not compared".

`drift --ref <commit|branch>` reads the CSS with `git show` at that ref instead of the working tree, and writes `DRIFT-<ref>.md`. Use it to check a PR branch before merge, or to replay history: run it on the commit before a fix and on the fix to see that drift reports, then clears, the difference.

## Budget ledger

`pull` prints the Tier 1 calls it is about to make before it makes them. `pull --dry-run` prints them and stops, spending nothing (it still calls `/meta`, which is Tier 3). `pull` refuses a live call within 30 minutes of the last pull of the same target unless `--again` is passed: add every node first, then pull once.

A forced pull of an unchanged file version doesn't re-render: it only calls `/images` for PNGs that are missing, or left out of date by an earlier `--no-render` pull or a failed `/images` call (`"stale_png": true` in `state.json`). A screen Figma returned no image for, such as a hidden frame, is marked `"no_image": true` and not asked for again until its design changes or a `--render` replay asks for it, since each try costs a call. If screens hash-changed anyway, that is a hash or API problem, not a design edit: `CHANGES.md` and stdout list which JSON fields moved, compared with `nodes.prev.json` (the response before the last one).

`check` and `drift` make no Tier 1 calls. `pull --no-render` never calls `/images`, and a `pull --nodes-json` replay makes no Tier 1 call at all: it lists the PNGs it would render instead. `pull --nodes-json <dir>/<target>/nodes.json --render` renders those PNGs from the saved response, spending only `/images` calls (use it after a `pull --no-render`, or when a pull's `/nodes` call succeeded but its `/images` call failed). It needs no `--force`, and `--dry-run` prints the real number of PNGs and calls. It refuses unless that response is the file's current version. Every `--nodes-json` replay, with `--render` or not, also refuses a response without an entry for each node of the target: another target's response would read as "every screen was removed" and delete the PNGs.

`/images` goes out in batches of 50 frames, one Tier 1 call each, with a 600 s read timeout: on 21 Dec 2026 a single call for 171 provider-flow frames outran the old 300 s timeout. Each batch is downloaded before the next call, so a failed batch keeps the PNGs already rendered and the next pull renders only the missing ones. Until then `state.json` keeps the old file version, so `check` still says CHANGED. A plain `pull` retries with a new `/nodes` call; the `--render` replay above doesn't need one. Count the calls before a big render: 171 frames cost 4.

- Every successful Tier 1 call is appended to `<dir>/tier1-ledger.json`, grouped by UTC month. Before each Tier 1 call, `pull` and `export` refuse once the budget is used up, unless `--over-budget` is passed. `check` and `pull` print the count.
- The default of 15 leaves headroom under the documented 20, because the same docs also say 6.
- The ledger only sees calls this snapshot dir made. Calls made with the same token elsewhere (another project on the same plan, curl by hand) aren't counted, so log them in the ledger yourself if they matter.
- Figma's real Tier 1 window is unknown, and its 429 is the authority. Evidence, 1 Dec 2026: with 15 calls between 18 and 30 Nov, a Tier 1 call got a 429 at 14:12Z with `Retry-After=92649` (until about 2 Dec 15:56Z, limit type `low`). That fits neither a calendar month (December had just started) nor a 30-day window (the oldest call, 18 Nov, had 17 days left), so how Figma's window works is unknown. `tier1-ledger.json` keeps a calendar-month cap as our own spending limit only. A Tier 1 429 is recorded as a refused call with its `Retry-After` and limit type. It doesn't count, and `pull` and `export` refuse any Tier 1 call until that `Retry-After` has passed, `--over-budget` or not.

## Output, per target

| Path | What |
|---|---|
| `<node>/<section>/…/` | `NN-<screen>.png` (2x) and `README.md` (flow, designer notes, copy, styles, node ids) |
| `CHANGES.md` | One entry per pull that found changes, newest first, with copy diffs |
| `state.json` | Last pulled version, plus a hash per screen and per watched frame. For a check-only target, the last version `check` reported |
| `nodes.json` | Raw `/nodes` response from the last pull (styles, geometry), without the watch-only nodes |
| `nodes.prev.json` | The response before that, kept to explain a hash change with an unchanged file version |
| `_svg/` | The SVG files `export` writes, one per layer (see SVG export) |
| `comments.json` | The last `/comments` response, trimmed: id, reply parent, pin number, dates, Figma handle, markdown message, anchor node id, reaction count. No emails |
| `COMMENTS.md` | Comment index: which group READMEs have comments, plus the threads anchored nowhere in the snapshot (on the canvas, or on a page the target doesn't cover) |

Each screen's Layout section is the frame tree, one line per frame or instance, indented by depth: direction (`row` or `column`, followed by `wrap` when it wraps, with `row-gap` for the gap between wrapped lines; `grid` with its column and row count and gaps), width × height (`fill`, `hug`, or px when fixed), gap, padding, `justify`/`align` when not start, min/max width and height, `absolute`, and `clip` on auto-layout frames that hide overflow. A value bound to a Figma variable shows its name, `16(Space/4)`; a bare number was typed by hand (`raw`). Text and vector layers are left out, an instance is a leaf shown as `[Set: Prop=value, …]`, identical siblings collapse into `N × line`, and the tree stops at depth 6 and 80 lines.

The Component instances section lists each distinct component set and property combination on the screen (variants, booleans, text, swapped instances by name), with counts.

Each screen's Styles section lists every text style (family, weight, size/line height, tracking, case, underline, alignment, truncation and line clamp, `fixed-width` for text that wraps at a set width, paragraph gap, color) with the copy that uses it, plus fills, strokes, icon colors, radii, shadows and blurs (marked `style` when an effect style is applied), layer opacity and blend modes, with the layer names. Auto-layout spacing is in the Layout section only. Mixed styles inside one text layer show only the base style; look in `nodes.json` for those.

In Styles, each value is marked `token` (bound to a Figma variable) or `raw` (typed by hand); blend modes are not bindable and carry no mark; on text lines the token is the font size's. The REST API returns variable ids, not names (the variables endpoints need an Enterprise plan), so a token shows as a short id such as `token 12:345` unless `<target>/variables.json` names it:

```json
{"VariableID:<library key>/12:345": "Text/Base"}
```

Fill that map from whatever names you can prove: swatch labels on the design system's Color page (family + step), the Figma MCP `get_variable_defs` on a frame node (it returns names and values; join by value only when the value is unique), or a designer's variables export. `pull` reads it on every run and never overwrites it.

Each screen also gets Component notes: the designer's description of each component defined or used on it (variants, sizes, the code component it maps to), from the `components` and `componentSets` maps of the `/nodes` response. Up to 12 per screen.

`pull` writes a README in every folder it creates, each listing its subfolders. The target folder's own README is created once and then left to you; `pull` only prints a note when it doesn't name a subfolder.

`comments [target]` fetches `GET /v1/files/:key/comments?as_md=true` and rewrites each group README's Comments section from the saved `nodes.json` (no Tier 1 call): open threads first, in full with their replies, newest first; resolved threads after, each as a header line with the resolved date plus the message's first line. A comment is placed by its `client_meta.node_id`: the screen that contains that layer (a layer inside an instance, `I12:34;56:78`, counts as the instance `12:34`). `pull` refreshes the comments too, even when the file version is unchanged and no Tier 1 call is made (but not on a `--nodes-json` replay or a `--dry-run`). It does so after `state.json` is written, so a failed comments call never costs a repeat Tier 1 call; a 429 on it stops the run like any other. The API has no node filter and no pagination: one call returns the whole file's comments.

Regenerating the READMEs after a skill update costs no Tier 1 call: `pull --force --nodes-json <dir>/<target>/nodes.json --no-render`. Run it only when `check` says unchanged: otherwise `state.json` records the new file version against the old `nodes.json`, and the next `pull` misses the changes.

## SVG export

`export <target> <layer id>...` saves layers as SVG files, to use as app assets. It makes one `/images` call with `format=svg` per 50 ids, a Tier 1 call like those of `pull`: same budget, same 429 block, same ledger.

```sh
figma_snapshot.py export my-file 'I12:34;56:78' 'I12:34;56:90' --dry-run
```

- Quote ids that contain `;`. The ids are in `nodes.json`. The target only gives the file key, so it doesn't have to track those layers: for a new file, `add <file-url>` registers a check-only target without an API call.
- Files go to `<dir>/<target>/_svg/`, or to `--out`, named by id with `:` and `;` as `-` (`I12-34-56-78.svg`). An existing file is overwritten.
- Text comes out as outlines, so the SVG needs no font.
- A downloaded file is untrusted, so it is checked before it is written, for use as a file or inlined in HTML. It is refused when it isn't UTF-8, doesn't parse as XML or its root isn't an SVG-namespace `svg`, and when it has any of: an element outside a list of drawing elements (so no `<script>`, `<style>`, animation, `<a>`, `<title>`, `<foreignObject>` or HTML), an `on*` attribute, a DOCTYPE, comment, CDATA section or processing instruction, or a reference (`href`, `src`, `url(...)`) to anything but `#...` in the same file.
- So a bitmap embedded as a `data:` URI is refused, and so is a `foreignObject`. Layers with an image fill or a background blur probably export that way (not checked against the API): export those as PNG from the Figma app.
- A layer that is refused, or that Figma returns no image for, is reported on stderr and the others are still written. Exit 1: at least one layer is missing.

Without REST quota (a 429, or the budget is used up): in the Figma app, a View seat can select the layer and use the right panel's Export section with format SVG, 1x, "Ignore overlapping layers" on and "Include id attribute" off. That spends no REST quota. It also skips the checks above, so read the file before using it.

## Compare

`compare` reads both PNGs with a small stdlib PNG reader (8-bit gray, RGB or RGBA, not interlaced: what Figma exports and browsers screenshot). A 750×1560 screen decodes in about 0.2 s, and a full comparison takes 2 to 6 s (about 13 s for a 2880×2048 desktop screen that differs in many places), so no Pillow or Node dependency is needed. Transparency is flattened onto white.

- Pixels match when their YIQ color distance (the measure pixelmatch uses, 0 to 1) is at most `--threshold` (default 0.1).
- A differing pixel counts as anti-aliasing or a one-pixel shift, not a difference, when each image's color appears among the other image's 8 neighbours of that pixel. `--strict` turns that off.
- The compared area is the union of both images (after `--crop`, then `--offset`). Pixels that only one image covers count as different, so a size difference shows up instead of being scaled away.
- Differing pixels are grouped on a 16 px grid into regions (touching cells join), each listed with its box in image pixels and CSS pixels (÷ 2) and the share of its own cells' pixels that differ. Largest first, up to 20.
- A region wider or taller than 512 px (256 CSS px) is split, so one box never covers the screen: each cell goes to the layer painted on top there when that layer fits in 512 px, else to a 512 px tile.
- Layer names come from `nodes.json` when the design is `<target>:<node>` and its PNG is the screen at 2x. A region is named by the layer painted on top that holds it, never one behind a later sibling (a drawer over the page). Frames that clip their content cut their children's boxes. Layers as big as the screen (an overlay scrim, a background) never name a region.
- `--region` and `--node` apply after `--crop` and `--offset`: the box is cut from the design, and from the screenshot through the offset. Outputs get a `.region-X-Y-W-H` or `.node-<id>` suffix, so the full-screen files stay.
- The diff paints a differing pixel red when the design is darker there (its content is missing or moved in the screenshot) and green when the screenshot is darker (extra or moved content), like pixelmatch's `diffColorAlt`.
- Files: `<shot>.compare-side.png`, `<shot>.compare-overlay.png`, `<shot>.compare-diff.png`, `<shot>.compare.md`.
- A negative offset needs the `=` form, `--offset=-5,-3`, so argparse doesn't read it as an option. The screenshot's first 5 columns and 3 rows then fall outside the design and are not compared; the report says so.

## Rate limits

Source: [Figma REST API rate limits](https://developers.figma.com/docs/rest-api/rate-limits), read 18 Nov 2026.

- Tier 1 (`/files`, `/nodes`, `/images`): up to 20 a month for View and Collab seats. The intro of the same page says 6. Full and Dev seats get 10 to 20 a minute, by plan.
- The plan that owns the file sets the limit, not the plan of the token's owner. Personal access tokens are counted per user and per plan, so teammates don't share your quota, but everything that runs with your token (scripts, workers) does.
- Observed on a View seat (28 Dec 2026), on a file of another organization's plan: a Tier 1 `/images` call got a 429 with limit type `low` and `Retry-After=182288` (about 51 h) after 8 successful Tier 1 calls in the previous 7 days, while the calendar-month ledger showed 12 of 15. One case doesn't prove a 7-day window, so `tier1_weekly_warning` only warns, from one call earlier.
- The [MCP limits](https://developers.figma.com/docs/figma-mcp-server/rate-limits-access/) are a separate table: up to 20 tool calls a month for View and Collab seats. They apply to tools that read data, and `whoami` is exempt. Neither rate-limit page says whether the MCP and REST share a counter. The [help center](https://help.figma.com/hc/en-us/articles/34963238552855) says only that "The Figma MCP server applies separate rules" (docs read 30 Nov 2026).
- Observed on a View seat (23 Nov 2026): the MCP returned its monthly tool call limit error, and REST Tier 1 calls kept succeeding the same day and afterwards. So a used-up MCP pool does not block REST. The reverse, whether a REST 429 blocks the MCP, is untested.
- MCP ledger: Figma exposes neither quota, so `mcp-ledger.json` in the snapshot dir keeps our own count of MCP tool calls (tool, file key, node id, UTC time), grouped by month for reading. The cap counts the last 30 days, not the calendar month: on 1 Dec 2026 a REST Tier 1 call got a 429 with `Retry-After` of about 26 h while the calendar-month ledger showed 0 used, so Figma's windows are not calendar months. The MCP's real window is unknown too; 30 days is the conservative choice. Refused calls stay in the ledger with their error and `Retry-After`, and don't count. `whoami` is exempt (the MCP limits page). Whether `create_session` and other helpers count is not documented, so they are logged with `"helper": true` and counted until a primary source says otherwise. The REST `tier1-ledger.json` keeps a calendar month, because its recorded 429 is what blocks (see above); for the MCP, no 429 with a Retry-After has been seen, so the 30 days just make us more conservative.
- The MCP is a poor substitute for `/images`. One `/images` call renders up to 50 changed screens, while `get_screenshot` spends one MCP call per node. Keep the MCP for one or two screens, or for what REST can't do, such as variable names through `get_variable_defs`.
- A 429 can carry a `Retry-After` of days: one [forum report](https://forum.figma.com/report-a-problem-6/rest-api-rate-limits-pro-plan-with-full-seat-still-getting-x-figma-rate-limit-type-low-and-multi-day-retry-after-51333) describes multi-day waits. Running out means no design access until it expires.
- Why `pull` should never be scheduled: designers edit some page of the file most working days, so the file version changes almost daily. A daily `pull` would spend 1 or 2 Tier 1 calls a day, more than the monthly quota.
- `comments` uses `/comments` (Tier 2, "up to 5/min" on View and Collab seats, per the [comments endpoints](https://developers.figma.com/docs/rest-api/comments-endpoints) docs read 7 Dec 2026). It is not in the Tier 1 ledger. A short `Retry-After` is waited out like other Tier 2 calls; a longer one stops with the 429 details.
- `check` uses `/meta` (Tier 3) and, only when something changed, `/versions` (Tier 2). Neither touches the Tier 1 quota. On View and Collab seats Tier 2 allows 5 calls a minute, so a check of many targets gets 429s with a `Retry-After` of a few seconds. The script waits out a `Retry-After` of up to 60 s on Tier 2 and 3 calls, then retries. A Tier 1 429 is never retried.
- `GET /v2/folders/:folder_id/files` (Tier 2, needs the `folders:read` scope) lists a folder's files with `key`, `name` and `last_modified`. The folder id is the number in a `figma.com/files/folder/<id>` URL. The older `/v1/projects/:id/files` needs `projects:read` instead.
- `pull` spends nothing in Tier 1 when the version is unchanged (except with `--force`, or `--nodes-json ... --render` when PNGs are missing or out of date). Otherwise it makes one `/nodes` call for all of a target's nodes and watch nodes, plus one `/images` call when a screen changed.
- `version` is per file, so an edit to any page bumps it, and `check` may say CHANGED while the tracked nodes are the same.
- Avoid `GET /files/:key` for the whole file: one real file was 448 MB.

## Layout conventions (best effort)

- Screens: `FRAME`, `INSTANCE` or `COMPONENT` children of a page or section. Each child `SECTION` gets a subfolder.
- Designer note: a `TEXT` sibling left-aligned with a screen, within 120 px above it.
- Flow: a `VECTOR` or `LINE` named `arrow` links the nearest screen edges; the nearest `TEXT` named `label` describes the link.
- When a file uses none of these conventions, you still get the PNGs and copy, just no notes and no flow.

## Change detection

- A screen's hash covers its node JSON, with bounding boxes made relative to the screen, so moving a screen on the canvas is not a change.
- A watched node is hashed per top-level frame with the same function. A watch id missing from a `--nodes-json` replay counts as not fetched and keeps its old hashes; a `null` entry (what `/nodes` returns for a deleted node) is reported.
- `/files` and `/nodes` serialize `fills` and `background` differently. Never compare hashes built from different endpoints: one test produced 63 false changes that way.
