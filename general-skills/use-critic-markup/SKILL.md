---
name: use-critic-markup
description: "Read and write attributed CriticMarkup using the Obsidian Track Changes dialect, including anchors, threads, suggestions, and human-authored marks. Use after selecting Markdown as the review surface."
---
# Use CriticMarkup
Follow project-local syntax guidance when present. The revision procedure owns scope, baseline capture, decision handling, and review-surface selection; this adapter owns markup mechanics. Retain existing syntax rather than migrating human documents.

## How To Insert Annotations
Use the review surface and scope selected by the revision procedure. This adapter describes the Obsidian Track Changes dialect; metadata prefixes and the sixth mark are extensions whose support in other hosts must be checked.

Five forms. Attribute authored comments and edits; a highlight used only as a comment anchor needs no duplicate attribution:

- `{author="Codex">>text<<}` — comment
- `{author="Codex"++text++}` — propose adding
- `{author="Codex"--text--}` — propose deleting
- `{author="Codex"~~old~>new~~}` — propose replacing
- `{author="Codex"==text==}` — highlight: draw attention, no proposal

Guidance:

- Place the annotation immediately after the passage it refers to, in the same paragraph if it fits, otherwise on the next line.
- Do not insert a blank line between the passage and annotation, or threading breaks.
- Don't modify the surrounding text. Insert markup only.
- Use comments for findings and questions, and suggestions for proposed wording when that is the agreed review method. Keep coherent edit ranges supplied by the revision procedure; attach a rationale when useful without replacing the suggestion with an unexplained highlight.
- Use `==` sparingly, only when you can't form a useful comment. A bare suggestion or highlight without rationale is noise.
- To point a comment at an exact span, put an anchor highlight **directly** before it: `{==the span==}{author="Codex">>why<<}`, with nothing between them but spaces. The panel folds the pair into a single card that quotes the span, so the anchoring costs the user no extra review entry. Any gap, such as prose or a newline, splits them back into two cards.
- To give a suggestion its rationale, put the comment **directly** after it: `{author="Codex"~~old~>new~~}{author="Codex">>why<<}`. The panel shows the comment inside the suggestion's card, and accepting or rejecting the suggestion **deletes the comment with it**. So don't put anything the user must keep there; anything meant to outlive the decision goes in a separate comment after some prose or on its own line.

### AI-Added Text (`{=+ ... +=}`) Is Not A Review Mark
A sixth mark, `{author="Codex"=+inserted text+=}`, flags prose **you inserted** into the document. It renders as a subtle rainbow highlight, has no review card, and is never accepted or rejected; the user edits it in or strips it at publish.

It exists for explicitly authorized co-writing or drafting. Do not use it as a replacement for a reviewable suggestion. Never silently rewrite, rephrase, or regenerate text. Make changes within the requested scope and expose them through the agreed review method. The `author=` and `date=` prefix works on it exactly like the other marks.

## Attribution Prefix
Put a consistent reviewer name on agent-authored comments and edit suggestions. Captured human annotations carry the human’s name. An anchor-only highlight may omit author and date; the adjacent comment owns them.

The prefix is one or more `key="value"` pairs placed **between the outer `{` and the sigil** (`++`, `--`, `~~`, `>>`, `==`, `=+`):

- values are **double-quoted**
- pairs are **space-separated**
- keys are **lowercase**
- there is **no leading whitespace** after the `{`
- the closing quote of the last pair **abuts the sigil**
- a value **may not contain `"`, `{`, `}`, or a newline**; everything else, such as spaces, `;`, `=`, `:`, `-`, `.`, `,`, and `'`, is fine
- an unclosed quote, such as `{author="Codex++x++}`, doesn't parse and is left as literal text
- the prefix works **uniformly on all six marks**

```md
{author="Codex" date="2026-06-14"++added text++}
{author="Codex"~~old~>new~~}
{author="Codex">>a comment<<}
```

Recognized keys:

- **`author`** — the actual speaker or proposer. Do not attribute captured human words to the agent.
- **`date`** — `YYYY-MM-DD` or `YYYY-MM-DDThh:mm:ssZ`. Optional and display-only. Use a known source date. If only the capture date is known, explain that distinction in the document rather than presenting it as the source timestamp. If you do emit a time, prefer `Z` over a numeric offset such as `+02:00`.

The prefix sits **outside** the payload delimiters, so accept, reject, and finalize strip it automatically and it never leaks into published output. Never put attribution inside the payload: not `{++Codex: text++}`, not `{>>Codex: text<<}`. It belongs in the prefix.

## Capture chat annotations
This section owns the capture syntax; revision procedures reference it rather than maintaining another grammar.

```md
{==Selected passage.==}{author="Writer" date="2026-12-03" source="chat annotation">>Exact words of the annotation.<<}
```

Use the actual human’s name and known date. The selection is an unprefixed highlight; author/date/source belong only to the comment. `source="chat annotation"` distinguishes a captured chat annotation from a comment entered directly in the document. The source application need not be recorded. Preserve the speaker’s words exactly; agent replies use the agent’s own author attribute. Keep replies adjacent on the same source line so they form one thread.

The installed dialect can parse extra metadata attributes, but its review panel displays author/date rather than arbitrary metadata. The source attribute remains in Markdown for historical interpretation; do not promise a visible badge. Capture date and original annotation date must not be confused. Omit an unknown original date or explain capture dating plainly when used.

Capture in the same document, at the selected passage. Do not add a second ledger or HTML provenance envelope by default. The revision checkpoint normally identifies the baseline. If the quote differs from current text, locate the actual source and resolve the anchor instead of attaching it to similar wording. Preserve exact payloads containing delimiter-like text through an explicitly supported representation; do not silently escape or truncate the author’s words to make markup parse.

## Replies And Threads
Effective author resolves: `author="..."` -> host's configured local-author name -> `You`.

Adjacent `{>>...<<}` blocks separated only by spaces or tabs form one thread. Even a single newline starts a separate thread; keep replies on the same source line as the last comment. The prefix lives outside the `>>` and `<<` delimiters, so it doesn't affect threading. A `{==...==}` highlight or a `++`, `--`, or `~~` suggestion directly before the root is the thread's **anchor**, not a thread member; replies still attach after the last comment.

**The user's replies are written by the plugin**, which stamps the date and, if the user configured a name, their `author="..."`. Treat any reply with **no `author=`**, or one carrying the user's configured name, as the **user's**, not yours. Do not invent human authorship or dates. When explicitly mirroring a real human chat annotation, preserve its exact words and configured author name, and identify the capture as copied from chat in the annotation record. Do not claim the user entered it in the plugin.

The revision procedure owns which replies require action and when a thread is resolved. Before removing a thread, preserve its selected passage, instruction, attribution, and decision in the agreed recoverable record. This adapter only supplies the mechanics: remove all adjacent comment blocks to remove a thread; withdraw a substitution by restoring `old`, withdraw a deletion by restoring its text, and withdraw an insertion by removing its payload. Never withdraw a human proposal as though it were your own. Do not resolve unanswered proposals automatically.

## Human-Authored Marks
The host plugin lets the user create any of the five reviewable marks themselves, straight from the editor, in the same `{author="..." date="...">>...<<}` shapes you produce. **Don't assume every non-comment mark is yours.** Check `author=` before treating a mark as your own proposal to revisit; a mark with no `author=`, or with the user's configured name, is the user's, exactly like a reply with no author.

## Applying a revision plan
When `revise-document` is available, its offline `revision.py critic PLAN --author NAME` command renders the same version-1 plan used by other adapters. It refuses existing or ambiguous review markup. Inspect the rendered result in the actual host before calling its display verified. Do not independently recompute a paragraph-wide diff here.

## Source and maintenance
Adapted from the MIT-licensed [Obsidian Track Changes skill](https://github.com/philphilphil/obsidian-track-changes/blob/main/docs/SKILL.md). Preserve [LICENSE.upstream](LICENSE.upstream) and [upstream.toml](upstream.toml). Parser claims reflect the recorded upstream verification, not a new live compatibility check. Reconcile future upstream updates against this adapter's narrower scope; do not reintroduce the extracted revision procedure.
