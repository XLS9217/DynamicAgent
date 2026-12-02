---
name: maintain-project-wiki
description: Update, query, or audit the DynamicAgent repository wiki in documentation/project_wiki when asked to reconcile project changes, trace documented behavior, or check wiki drift.
---

# Maintain the DynamicAgent project wiki

Start at [the index](../../../documentation/project_wiki/index.md). It routes questions to topic pages. The [log](../../../documentation/project_wiki/log.md) records what previous passes reviewed. Use repository-relative evidence so the wiki travels with the checkout.

## Ingest a change

1. Establish scope from the user's paths, question, or revision range. For a refresh since the last full review, take its source revision from the log. Inspect `git diff --name-status <revision> HEAD` and `git status --short` separately. Review relevant staged, unstaged, and new sources when the request includes the working tree. Label worktree-only behavior. If the revision is unavailable, trace the affected paths directly.
2. Follow changed behavior across its boundaries. A new response field, for example, can touch the provider reader, runner, shared chunk, SDK event, and log. Find both the writer and reader plus a test that exercises their connection. For session changes, check chat and task independently. Consult tracked source, migrations and tests. Keep local configuration values, transcripts and runtime artifacts out of the wiki.
3. Revise the page that owns the explanation. Link callers to that page. Add a page and index entry when a new question deserves its own route. Cite precise symbols in prose and use relative Markdown links to their current files. When a design note or example disagrees with the code, identify the specific discrepancy and the evidence. Leave an open question if the evidence is inconclusive.
4. After a material wiki change, append a dated log entry with the operation, scope, source revision or working-tree qualification, pages changed, and outstanding questions. Call a review repository-wide only when that scope was actually covered. Repeating an ingest with the same evidence should produce no duplicate pages or entries.

## Answer a wiki question

Read the matching index entry, follow its sources, and answer with the relevant page and implementation links. A read-only question can finish there. During a requested update, fold reusable findings into the owning page and record the change.

## Check for drift

Follow every local link on changed pages from the file containing it. For a full lint, check every page, index reachability, moved symbols, and contradictory claims. Inspect high-change boundaries such as SDK factories versus examples, router models versus endpoint notes, and migrations versus fresh-install DDL. Link existence alone cannot confirm behavior. Correct confirmed drift within the requested scope and report anything that needs runtime evidence. Wiki upkeep normally needs only file reads and documentation edits.
