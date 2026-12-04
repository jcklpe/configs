---
name: revise-document
description: "Revise an existing document within an agreed scope, capture author annotations, establish a baseline, and present readable contextual changes. Use for addressing comments, comparing revisions, or preparing tracked suggestions across editors."
---
# Revise Document
Use the selected editor’s native review surface. Automated fidelity checks and human readability checks are separate obligations.

## Scope and ownership
Follow the author's request and the project's adopted authorship, evidence, privacy, and history rules. Never silently rewrite, rephrase, or regenerate text. Make changes within the requested scope and expose them through the agreed review method. This procedure does not authorize broader rewriting or external writes. Review-only requests produce findings or proposed wording; authorized drafting may produce new prose. Displaying the manuscript means reading the current authoritative artifact, not generating a substitute.

Use the project's existing writing-quality and discussion procedures. Do not introduce another generic writing-partner mode. Academic source development, project setup, and publishing are separate tasks. The comparison utility here is portable and offline. Editor adapters own their native operations and authentication. This revision process tracks Markdown-representable content and structure, not font, size, spacing or page-layout changes. Handle requested typography/layout work separately while preserving existing formatting during prose edits.

## Establish the revision
1. Identify the authoritative document and exact baseline, requested passages, protected wording, and desired result. Read the current artifact and relevant comments. Do not replace a live document from an older local copy.
2. Honor the selected review surface: native suggestions/comments, CriticMarkup, contextual comparison in chat, or an explicitly requested clean revision. Do not substitute a separate historical-review document for suggestions in the manuscript.
3. Capture actual author annotations before editing. Retain the selected passage, exact instruction, attributed speaker, source/location, and baseline identity. For Markdown chat captures, use the [capture syntax owned by use-critic-markup](../use-critic-markup/SKILL.md#capture-chat-annotations). Do not fabricate a user action in an editor. Opaque annotation IDs are supplementary.
4. Preserve this annotated state through the project's authorized history/checkpoint mechanism before resolving or removing comments. Keep one maintained annotation record or use the native record when it is recoverable; do not create parallel ledgers by default. Discussion alone does not authorize saving unrelated content.
5. Classify instructions as accepted changes, questions, tentative alternatives, or explicit decisions to retain text. An unanswered agent suggestion is not accepted. “Done” requires checking the actual text. Preserve rejected suggestions and reasoning in the record before clearing visible clutter.

## Preserve the review conversation
For Markdown, capture annotations in the working document and checkpoint that annotated state before edits. Append actual replies and decisions with their real speakers. Checkpoint the completed discussion before clearing visible threads, then commit the revision separately. Verify the retained revision can recover the selected words, request, replies and decision. Do not invent human approval or turn an inferred decision into a quoted reply.

For native Google Docs work, use its comments, suggestions and document history as the review record. The author may comment directly there; chat annotations are optional, not a required second channel. Do not require a Markdown mirror, Git ledger or export of every conversation. Before resolving a native thread, confirm its decision and recoverability through the available native tools. If a needed thread cannot be retrieved, leave it unresolved or establish a preservation method with the author. Do not claim access to version history merely because the UI provides it.

## Make bounded changes
Edit the smallest relevant span. Preserve unrequested wording, citations, images, and structure. Distinguish facts from editorial preferences; conceptual concerns may be tentative and should be labeled. Verify facts, quotations, or attributions affected by the edit rather than guessing. An unresolved factual issue is not permission to rewrite unrelated argument.

Offer reasons for disagreement without silently substituting the agent's argument. Apply the author's decisions within the authorized scope. If a request is ambiguous in a way that changes meaning, continue independent work and ask about that passage.

Prepare the target from the baseline by edits, not whole-document regeneration. Paragraph moves are moves; record their source and destination. Keep source wording intact when the author requests it.

For a trial presentation when the host represents a move as a deletion/insertion pair, identify both locations with brief matching comments such as “Moved unchanged to [section]” and “Moved unchanged from [section]”, using a short distinctive excerpt if necessary. Assess whether the paired comments clarify the move or add clutter; adjust the presentation from author feedback. Explain that the paired operations belong together; do not claim the host enforces linked acceptance. Keep a moved passage's wording intact for this review. If relocation and rewriting are both requested, propose the move first and wording changes at the destination after that review is settled. Do not accept suggestions on the author's behalf to stage the second pass. When comparing existing versions, use known edit history to identify rewritten moves; similarity alone is a tentative match to discuss, not proof. Provide the source/destination and a local wording comparison so the author need not reconstruct that relationship unaided.

## Comparison utility
Python 3, standard library only. Run from this skill's directory or resolve its installed path. Commands write only to stdout and never modify the manuscript:

```sh
python3 scripts/revision.py compare /explicit/baseline.txt /explicit/revised.txt > /temporary/revision-plan.json
python3 scripts/revision.py check /temporary/revision-plan.json /explicit/current.txt
python3 scripts/revision.py critic /temporary/revision-plan.json --author Reviewer > /temporary/review.md
```

The version-1 JSON plan contains exact source/target text and SHA-256 hashes, Unicode-code-point offsets, nonoverlapping edits with preimages, and advisory exact paragraph moves. It is private document content: do not commit it to a public tools repository. Keep temporary output outside the project and remove it after verified completion unless recovery or pending review still depends on it.

For native text where each newline ends a paragraph, add `--paragraph-mode native-lines` to `compare`. The default `blank-lines` mode follows Markdown paragraph separation; do not infer native paragraph boundaries from that default.

The utility aligns paragraphs, then words and punctuation within changed blocks. It groups short incidental matches into phrases while retaining substantial common spans. Exact unique paragraph moves are reported when represented as deletion/insertion; it does not recognize every move, rewritten move, list, table, or rich-text structure. It is a starting plan, not a substitute for editorial judgment.

Inspect the plan in context before applying it. Keep words whole; avoid isolated-character substitutions. Preserve meaningful matching interior phrases. Separate headings from surrounding prose. A large changed span warrants inspecting the alignment, not assuming the paragraph was rewritten. Manual regrouping may change edit boundaries but must preserve exact endpoint validation; do not group merely to reduce suggestion count. If the heuristic fragments a rewritten sentence into noise, choose coherent clause ranges and validate again.

## Apply through the selected adapter
- CriticMarkup: use `use-critic-markup` when available; the `critic` command consumes this plan without recomputing the comparison. It refuses existing or ambiguous markup rather than nesting suggestions. Preserve original Markdown/rich structure through the chosen host; the utility handles text, not a full Markdown AST.
- Google Docs: use the native `use-google-docs` revision-plan operation when available. Pass the plan as data; the transport maps offsets to native indices and checks the live source/revision. Do not import credentials or service internals into the comparison utility.
- Other hosts: require an adapter capable of preserving native structure and review decisions. Do not silently flatten a rich document into text and replace it.

A stale source, overlapping human edit, unsupported native element, or existing overlapping suggestion stops that application. Capture the new baseline and reconcile it; do not auto-rebase or overwrite the human change. Do not retry uncertain external writes without inspecting their saved state.

## Verify and finish
Check separately:
- Accepting the new suggestions yields the exact target; rejecting them yields the exact baseline.
- Shared interior text stays unmarked, changed words have readable boundaries, and headings/moves are recognizable.
- Unrelated comments, decisions, formatting, citations, and native objects survive.
- The actual review presentation is usable. Automated checks and suggestion counts cannot establish human readability.

Give the user the authoritative review surface and unresolved decisions. Show substantive changes in context; a summary table is not a replacement. On an annotation requesting a closer comparison, show that exact passage's diff. Do not imply that an agent source check was a personal check by the author.

Follow project close-out and checkpoint procedures. Keep recovery evidence while QA is pending; remove disposable outputs after verification. No new manuscript version files merely to narrate each turn.
