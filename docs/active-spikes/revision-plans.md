---
attention: live
---
# Revision plans
General revision procedure, offline comparison utility, and CriticMarkup adapter candidates.

## Scope
Implement bounded revisions with preserved common text and recoverable before/after endpoints. Synthetic fixtures only; no live manuscript trial is part of this implementation. This work is authorized as a prototype, not evidence of human usability.

## Ownership
The portable comparison utility and revision procedure belong in General Skills. CriticMarkup consumes the same plan. Google Docs transport belongs in Agent Hands and validates the plan, live baseline, native indices, and revision before dispatch. No provider dependency belongs in the comparison engine.

## Design
Version-1 plans contain exact source/target text and hashes, Unicode-code-point edit offsets, and advisory exact paragraph move links. They are private consumer data, not repository fixtures. Paragraph alignment precedes token comparison. Small accidental shared fragments may be grouped, while substantial shared text remains unmarked. Editorial review remains required.

## Limits
No fuzzy move detection or rich-text AST. Google Docs protects paragraphs containing pending suggestions and refuses native-object crossings. Inserted text inherits host formatting. Offline verification does not certify native display or a generalized human-editing model. The separated revision and markup skills are installed.

[Work and checks](revision-plans.todo.md).

## Content and move scope, December 3
Updated revise-document to limit revision tracking to Markdown-representable content/structure and handle typography/layout separately. Move review identifies both ends with paired comments; rewritten moves use separate relocation and wording passes without auto-acceptance. Historical uncertain matches require a local comparison and explicit uncertainty. The shared comparison algorithm is unchanged.
