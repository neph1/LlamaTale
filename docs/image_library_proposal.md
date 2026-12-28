# Image library: reuse curated images instead of generating new ones

## Status

Proposal only. This document describes a follow-up design and does not change any code.

Stacked on master after PR #163 (ComfyUI hardening / A1111 removal / OpenAI-compatible
backend). It composes with, but does not depend on, the model-written image prompts
proposal (`docs/model_image_prompts_proposal.md`).

## Current state (findings)

- `LlmUtil.generate_image()` (`tale/llm/llm_utils.py`) is the single funnel for image
  creation. It is called for player characters (`generate_character()`), locations
  (`build_location()`), and NPCs (`LivingNpc.do_say()` -> `npc_agent.generate_image()`).
  There is currently no item image call site.
- Images are flat files named `<name lowercased, spaces -> underscores>.jpg` in
  `./resources`, copied into `tale/web/resources/` via `copy_single_image()` and served
  to the web frontend as `static/resources/`.
- `MudObject.__init__` (`tale/base.py`) auto-assigns `self.avatar` by checking whether
  `<normalized name>.jpg` exists in the web resources folder. This is an implicit,
  flat, name-only "library" that already exists today.
- Web consumers look images up by *name* (`create_chat_container()`, `_find_image()` in
  `tale/web/web_utils.py`) or by the `location.avatar` attribute (browser IOs). Any
  library solution must preserve this filename contract or update all consumers.
- Story config keys: `image_gen` (backend name or None, the master switch for
  generation) and `custom_resources` (copies story resources into the web folder at
  driver start). Config keys are loaded/saved in `tale/parse_utils.py`.
- Savegames copy the `resources/` folder into the save directory
  (`tale/llm/dynamic_story.py`), but the `avatar` attribute itself is not serialized
  into `world.json` (see known issues below).
- World-entity JSON (npcs, zones, items) does not load an `avatar` field; avatars are
  assigned at runtime only. Player character JSON is the exception:
  `tale/load_character.py` loads an explicit `avatar` field.

## Known issues with current avatar handling

Verified against the codebase while researching this proposal. The library design
should fix or absorb these:

- **Avatar format is inconsistent (bug).** `check_file_exists_in_resources()`
  (`tale/resources_utils.py`) returns the base name *without* extension, but the web
  frontend expects a filename *with* extension (`tale/web/sidepanel.js` builds
  `'static/resources/' + location_image`). The repo contains a workaround proving the
  mismatch: `stories/web_debug/story.py` appends `.jpg` to every location avatar,
  with the comment "The web frontend expects location.avatar to include the file
  extension." Three different formats coexist for the same attribute:
  `tale/base.py` (normalized name, no extension), `LlmUtil.generate_image()`
  (normalized name + `.jpg`), and `LivingNpc.do_say()` (raw `self.name`, unnormalized,
  no extension). The library's avatar contract uses the with-extension format, which
  is what the frontend expects.
- **Auto-discovery has no active test coverage.** The tests for it are commented out:
  `test_avatar_exists` in `tests/test_living_npc.py` and
  `test_check_file_exists_in_resources` in `tests/test_resource_utils.py`; both wrote
  into the real `tale/web/resources/` folder, which is likely why they were disabled.
- **Savegames do not serialize `avatar`.** `tale/llm/dynamic_story.py` never writes the
  attribute into `world.json`, so avatars survive a save/load only via name
  re-discovery at object creation, which is sensitive to load order (resources must be
  in place before world objects are created).
- **No explicit references.** An entity can only receive an image whose filename
  matches its normalized name; authors cannot point an NPC or location at a
  differently-named image. This is the gap the library manifest's `id`/`name` fields
  close.

## Problem

Every needed image is generated from scratch, even when a suitable image already exists
(or was generated earlier in the same or another session). Generation costs time, GPU or
hosted-API money, and produces inconsistent results for recurring entities. Authors have
no way to curate a known-good image for an NPC or location and have the game pick it up
deterministically.

## Proposed design

### Library layout: tree on disk + JSON manifest

The library lives inside the story's resources, mirroring the existing
`custom_resources` mechanism:

```
<story>/resources/library/
├── library.json                 # manifest: all metadata
├── npc/
│   ├── dwarven_blacksmith.jpg
│   └── giant_rat.jpg
├── location/
│   ├── forest_clearing.jpg
│   └── tavern_common_room.jpg
├── character/
└── item/
```

The tree gives humans a browsable structure; the manifest is the machine-readable index.
Top-level folders are categories (`npc`, `location`, `character`, `item`, ...); anything
finer-grained is expressed as tags, not deeper folders.

Manifest entry:

```json
{
  "id": "npc-dwarven-blacksmith-01",
  "name": "dwarven blacksmith",
  "category": "npc",
  "file": "npc/dwarven_blacksmith.jpg",
  "tags": ["dwarf", "blacksmith", "forge", "fantasy", "male"]
}
```

- `id`: unique, stable slug. The primary key for exact lookup and for references from
  story content, beats, and tooling.
- `name`: human-readable name. Normalized exactly like current image naming
  (lowercase, spaces to underscores) for exact name lookup.
- `category`: must match the top-level folder of `file`.
- `file`: path relative to the library root.
- `tags`: free-form strings for fuzzy matching.

Manifest validation at load, following the philosophy of beat validation in
`tale/scenario.py`: duplicate ids, missing files, unknown/empty categories, and
category/folder mismatches are load errors with clear messages. Unknown categories are
rejected so the vocabulary stays closed; adding a category means adding a folder.

### `ImageLibrary` API (`tale/image_library.py`, new)

Loads the manifest once and builds indexes: by id, by normalized name, by category, and
an inverted tag index. Stdlib only (`difflib`), no new dependencies.

- `get_by_id(id)` — O(1) exact lookup.
- `get_by_name(name)` — O(1) exact lookup after normalization.
- `search(category=None, name=None, tags=None, limit=5)` — fuzzy lookup:
  - name: `difflib.get_close_matches()` over normalized names within the category
    (cutoff ~0.8);
  - tags: each query tag scores against the image's tags — exact match 1.0, otherwise
    the `difflib.SequenceMatcher` ratio; scores are averaged over query tags. A
    minimum score threshold (e.g. 0.5) plus at least one strong tag hit cuts noise.
    Results ranked descending, ties broken by name similarity.
- `match(entity_name, category, tags=None)` — convenience resolver used by the runtime
  wiring: exact id/name first, then fuzzy, returning the best match above threshold or
  `None`.

### Runtime wiring: consult the library before generating

`LlmUtil.generate_image()` remains the single funnel. It gains an optional `category`
parameter (and optional `tags`), and consults the library *before* calling any backend:

1. If the story's library mode is off: current behavior, unchanged.
2. Exact lookup by entity name (and id, when the caller has one) in the category.
3. On miss: fuzzy tag search with caller-provided tags.
4. On miss: fall back to backend generation, if the mode allows it.

Call sites pass their category: `generate_character()` -> `"character"`,
`build_location()` -> `"location"`, `LivingNpc.do_say()` -> `"npc"`. Tags come from data
the call site already has (NPC race/keywords, zone tags); the structured-generation
proposal's `imagePrompt` can later serve as a tag source.

**Avatar contract is preserved (load-bearing decision).** When a library image is
selected, it is copied into `tale/web/resources/` under the *entity's* expected filename
(`<normalized entity name>.jpg`) using the existing `copy_single_image()` pattern, and
`target.avatar` is set exactly as the generation path does. Web consumers
(`web_utils.py`, browser IOs, chat containers) therefore need zero changes. Library hits
also return instantly, so they never enter the background-generation path.

### Story config

New key `image_library`, loaded/saved in `tale/parse_utils.py` like the other keys:

| Value | Behavior |
| --- | --- |
| `"off"` (default) | Current behavior: generate only. |
| `"first"` | Library lookup first; fall back to the configured backend on miss. |
| `"only"` | Library lookup only; never call a backend. Miss means no image. |

`"only"` works without any `image_gen` backend configured — this is the "use a curated
image instead of generating" case. `image_gen` remains the master switch for actual
generation; the library mode must never enable backend calls on its own.

### Instant find by id

Because no story JSON loads `avatar` today, id-based reference is wired through the same
funnel: callers that know the id (authored content, wizard/MCP tooling, later the
structured-generation `imageId` field) pass it to `generate_image()`, and
`ImageLibrary.get_by_id()` resolves it in O(1). A possible follow-up slice extends
`MudObject.__init__` avatar auto-discovery (`tale/base.py` +
`tale/resources_utils.py`) to also consult the library by normalized name, so authored
NPCs and locations pick up library images at creation time with no LLM round-trip.
The same slice normalizes the `avatar` format to always include the file extension
(see known issues above).

### MCP access (GM console)

The library is exposed through the existing in-process MCP StoryManager server
(`tale/mcp/server.py`, started by the driver with the `--mcp` flag), so a GM (or
an agent acting for one) can search the library and assign images to live
entities without generating anything. Tools are thin wrappers over new
`StoryManager` methods, following the existing conventions: mutations are
lock-guarded and return `{"success": bool, "error": str}`; list/search results
are returned as a single JSON array string via the server's `_json()` helper.

| Tool | Parameters | Returns |
| --- | --- | --- |
| `search_image_library` | `tags: list[str]` (required), `category: str = ""`, `name: str = ""`, `limit: int = 5` | JSON array of matches ranked by score: `[{id, name, category, file, tags, score}]`. Empty array when nothing matches. |
| `get_image_library_entry` | `id: str` | The entry dict `{id, name, category, file, tags}`, or `{}` if unknown. |
| `list_image_library` | `category: str = ""` | JSON array of all entries, optionally filtered by category. |
| `set_location_image` | `zone: str`, `name: str`, `image_id: str` | `{"success": bool, "error": str}`. |
| `set_npc_image` | `name: str`, `image_id: str` | `{"success": bool, "error": str}`. |

- `search_image_library` takes the **list of tags as its primary query** and
  uses the same fuzzy tag scoring as `ImageLibrary.search()` (exact tag = 1.0,
  otherwise a `difflib` ratio, averaged over the query tags, threshold applied).
  `category` restricts to one tree folder; `name` adds an exact/fuzzy name
  criterion. The `score` field lets the GM judge how good a fuzzy match is
  before selecting.
- The assign tools resolve `image_id` exactly (O(1)), then apply the standard
  avatar contract: copy the file into `tale/web/resources/` under the entity's
  expected filename and set `avatar` — so the selection takes effect immediately
  in the web frontend, with no backend call. Unknown image ids and unknown
  locations/NPCs are reported as errors, e.g.
  `{"success": false, "error": "image 'npc-dwarf-01' not found in library"}`.
- Typical GM flow: `search_image_library(["dwarf", "forge"])` -> pick an `id`
  from the ranked results -> `set_npc_image("Broin", "npc-dwarven-blacksmith-01")`.

**Library ownership.** The `ImageLibrary` instance is owned by the
`StoryManager` (loaded from the story's `resources/library/`), not by
`LlmUtil`: MCP tools must work even when no image backend is configured, and
the StoryManager already owns other story-level content (the catalogue).
`LlmUtil.generate_image()` resolves the same instance through the
`story_manager` module registry — the pattern `EffectRunner` already uses — so
runtime generation and GM selection share one index.

## Touch points

| Area | File | Change |
| --- | --- | --- |
| New module | `tale/image_library.py` | `LibraryImage` dataclass, manifest load/validate, indexes, exact + fuzzy search. |
| Funnel | `tale/llm/llm_utils.py` | `generate_image()` consults library first (category/tags params); library init on `set_story()`. |
| Call sites | `tale/llm/llm_utils.py`, `tale/llm/LivingNpc.py`, `tale/llm/npc_agent.py` | Pass `category` and available tags. |
| Config | `tale/story.py`, `tale/parse_utils.py` | `image_library` key, load/save. |
| Slice 3 | `tale/base.py`, `tale/resources_utils.py` | Avatar auto-discovery also checks the library by name; normalize `avatar` to always include the file extension. |
| Story content | `<story>/resources/library/` | Manifest + image tree, authored per story. |
| MCP methods | `tale/story_manager.py` | Owns the `ImageLibrary` instance; `search_image_library`, `get_image_library_entry`, `list_image_library`, `set_location_image`, `set_npc_image` (lock-guarded). |
| MCP tools | `tale/mcp/server.py` | Thin tool wrappers + updated server instructions string. |

No changes to `tale/image_gen/` backends, `tale/web/web_utils.py`, or the browser IOs
in the base design.

## Implementation slices (recommended order)

1. **`ImageLibrary` core** — manifest loading, validation, indexes, exact id/name
   lookup, fuzzy tag search. Unit-testable in isolation with `tmp_path` fixtures; no
   backend or driver needed.
2. **Funnel wiring + config** — `image_library` modes in `LlmUtil.generate_image()`,
   category/tags at the three call sites, avatar-contract copy on library hit.
3. **Id references + avatar format fix** — pass-through of library ids from callers;
   extend `MudObject.__init__` auto-discovery to the library, and normalize the
   `avatar` attribute to always include the file extension while that code is being
   touched (fixes the format inconsistency described under known issues).
4. **Library growth flywheel (optional, default off)** — after a successful backend
   generation, register the new image into the manifest (id derived from entity name,
   tags from the prompt) so repeated entities reuse the first good result.
5. **MCP access (GM console)** — the `StoryManager` methods and MCP tools from
   the MCP access section: tag-list search, entry lookup, listing, and image
   assignment to live locations/NPCs. A wizard command and MCP-based image
   registration (`add_library_image`) remain optional follow-ups.

## Relation to the model-written image prompts proposal

The two features compose cleanly: `imagePrompt` from a structured response can supply
tags for the fuzzy library search before any backend call, and a future `imageId`
response field would give the model an exact-lookup escape hatch into the library. The
library design does not require that proposal, and vice versa.

## Savegames and compatibility

- No savegame format change: avatars remain filename strings, and resolved library
  images are copied into the resources folder exactly like generated ones, so the
  existing save/load resource copying carries them.
- Stories without a library, or with `image_library: "off"`, behave byte-for-byte as
  today. Old story configs without the key default to `"off"`.
- Default is off; enabling the library is an explicit story-author decision, so no
  unexpected behavior change for existing stories.

## Verification plan

- Manifest validation: duplicate ids, missing files, category/folder mismatch, unknown
  categories all rejected with clear errors.
- Exact lookup by id and by normalized name; normalization matches current image naming.
- Fuzzy search: tag overlap ranking, threshold behavior, category filtering, name
  fuzziness via `difflib`.
- Mode matrix for `LlmUtil.generate_image()` (`off`/`first`/`only` x hit/miss) with the
  backend mocked, following the `responses`-based patterns in `tests/test_image_gen.py`.
- Avatar contract: a library hit lands in web resources under the entity's expected
  filename and sets `target.avatar`; web consumers unchanged.
- `"only"` mode with no backend configured never attempts a backend request.
- Background generation path is untouched for backend fallbacks.
- MCP tools (following `tests/test_mcp_server.py` patterns): tag-list search
  returns ranked matches with scores and an empty array on no match; category
  and name filters compose with tags; assign tools return
  `{"success": false, "error": ...}` for unknown image ids and unknown targets,
  and on success copy the file and set `avatar` per the avatar contract; the
  tools work with no image backend configured.

## Open decisions (recommendations)

1. **Library root**: story-local `<story>/resources/library/` (recommended for v1,
   matches `custom_resources`) vs. a shared global library across stories. A config
   list of roots can be added later without changing the API.
2. **Auto-register generated images** (slice 4): recommended default off; opt-in per
   story, since it writes into the story folder at runtime.
3. **Auto-discovery in `MudObject.__init__`** (slice 3): recommended defer the
   library lookup until the funnel wiring proves out; it runs for every `MudObject`
   creation and needs care around load order (library must be loaded before world
   objects are created). The avatar extension-format fix is independent of the
   library and should land with this slice regardless.
4. **Tag source at call sites**: v1 uses data already at hand (NPC keywords, zone
   info); richer tag extraction can arrive with the structured-generation proposal.

## Non-goals

- No changes to ComfyUI or OpenAI-compatible backend request formats.
- No web frontend changes in the base design.
- No image editing, captioning, or ML-based (embedding) similarity — fuzzy matching is
  stdlib `difflib` only.
- Not restoring any legacy image backend.
- Item images: the manifest supports an `item` category, but no automatic item wiring
  exists until an item image call site does (same limitation as the sibling proposal).
