# Model-written image prompts for structured generation

## Status

Proposal only. This PR documents a follow-up design and does not change schemas, generation calls, or runtime behavior.

## Stack

This proposal is stacked on PR #163 at commit `90c80a1` (`vibe/strip-a1111-comfyui-robustness-1b961c`). The implementation PR should target that branch until the parent PR merges, rather than targeting `master` directly.

## Problem

Image generation currently reuses narrative descriptions as image prompts. Prose written for a player is not necessarily effective input for an image model: it may contain story context, inventory lists, or other details that do not describe the desired visual composition.

Structured generation already sends a JSON Schema through `response_format`. The text model can therefore return an explicit image decision and a dedicated visual prompt alongside the normal narrative fields.

## Proposed request contract

Add these optional fields to the relevant structured generation responses:

```json
{
  "generateImage": true,
  "imagePrompt": "A weathered dwarven blacksmith in a smoky medieval forge, holding a glowing sword, dramatic warm lighting, detailed fantasy concept art"
}
```

- `generateImage` indicates whether an image should be generated for the entity.
- `imagePrompt` is the visual prompt sent to the configured image backend.
- The story-level `image_gen` setting remains the master switch. A model response must never enable image generation for a story without a configured backend.
- An explicit `generateImage: false` skips generation.
- An explicit `generateImage: true` uses a nonempty `imagePrompt` instead of the narrative description.
- For backward compatibility, distinguish an absent field from an explicit false value. Recommended behavior for older responses is to retain the current description-based behavior; a true flag with an empty prompt should use a documented fallback rather than sending an empty prompt.

The implementation should test the absent-field behavior explicitly, using an optional value or field-presence tracking rather than accidentally treating old responses as an opt-out.

## Schema and propagation touch points

| Entity | Structured model | Required propagation and call-site work |
| --- | --- | --- |
| Location | `LocationSchema` | Retain the fields through `LocationResponse` and use them in `LlmUtil.build_location()`. |
| NPC | `NpcSchema` | Preserve the fields through NPC parsing and use them in the existing `LivingNpc.do_say()` / `npc_agent.generate_image()` path. |
| Character | `CharacterSchema` | Preserve the fields through `CharacterV2.from_json()` and character-card/domain construction before `LlmUtil.generate_character()` requests an avatar. |
| Item | `ItemSchema` | Cover location items, `WorldItemSchema`, and spawn responses, then wire the item creation/image call site. |

Two codebase details matter for the implementation:

- `WorldItemsResponse` is a plain container, not the Pydantic model passed to `structured_request`. The structured item model is `ItemSchema`, wrapped by `WorldItemSchema`.
- `CharacterCard` is a dictionary, not the structured schema. The schema change belongs in `CharacterSchema`, followed by explicit propagation into the character/domain representation.

The current tree has character and location image calls, but no general item image-generation call comparable to those paths. Item support therefore requires an explicit call-site decision and implementation; adding schema fields alone would not generate item images.

## Implementation slices

1. **Schemas and templates**
   - Add the optional camelCase fields to `LocationSchema`, `NpcSchema`, `ItemSchema`, and `CharacterSchema`.
   - Update the corresponding prompt templates to explain when an image is useful and how to write a concise visual prompt.
   - Instruct the model to leave `imagePrompt` empty when `generateImage` is false.

2. **Propagation**
   - Carry the values through location responses, NPC parsing, character loading, and item loading without changing player-facing narrative descriptions.
   - Keep the values as generation metadata rather than adding backend-specific fields to domain objects.

3. **Prompt selection**
   - Extend `LlmUtil.generate_image()` with an optional image-prompt argument while preserving existing callers.
   - Resolve the final prompt before entering either the synchronous or background path.
   - Keep avatar assignment, completion callbacks, and copy behavior unchanged.

4. **Item activation**
   - Add or identify the item image call site and define when item avatars are generated.
   - If item activation is deferred, state that limitation explicitly rather than implying that schema support alone enables item images.

## Provider and compatibility scope

- The parent PR's backend removals remain unchanged. This proposal supports the existing ComfyUI and OpenAI-compatible backends and does not restore any legacy backend.
- No image-backend request-format changes are required. Each backend continues to receive one final prompt string.
- Existing saved worlds and structured responses without the new fields must continue loading.
- Story-level configuration and explicit model opt-out must prevent unexpected hosted-API requests and costs.
- Background generation must use the same selected prompt as synchronous generation.

## Verification plan

- Assert that generated JSON Schemas contain the optional camelCase fields.
- Verify that older responses without the fields still validate and follow the documented compatibility behavior.
- Test explicit true, false, empty-prompt, and absent-field cases.
- Verify character, NPC, location, and item propagation.
- Assert that the backend receives `imagePrompt`, not the narrative description, when it is provided.
- Cover synchronous and background generation with ComfyUI and OpenAI-compatible mocks.
- Confirm that either the model opt-out or the story-level setting prevents a backend request.
- Add item-generation coverage when the item call site is implemented.

## Non-goals

- Restoring or adding any legacy image backend.
- Changing ComfyUI or OpenAI-compatible request formats.
- Making image generation mandatory for every generated entity.
- Replacing player-facing narrative descriptions with image prompts.
- Implementing the proposal in this documentation-only PR.
