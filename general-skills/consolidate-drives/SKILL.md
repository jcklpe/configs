---
name: consolidate-drives
description: "Consolidate data from separate drives or filesystems into one canonical archive using inventory, verified copies, and retained sources. Use for comparing archive drives, copying missing files, or determining whether a source drive is ready to reuse."
---

# Consolidate drives
## Compare against the canonical destination
- Confirm the actual source and destination identities, mounted filesystems, free space, and source health. Use read-only access for inventories where possible. For a failing or unstable device, prioritize preserving readable data and use a disk recovery workflow before repeated duplicate scans.
- Inventory both trees with lossless relative paths. Record size, file identity, modification time, known creation provenance, and any meaningful metadata or links. Report exclusions, unreadable paths, and unstable files. A source stays unresolved when evidence is incomplete.
- Group regular files by size. Reuse trustworthy checksums for unchanged files, use a prefix only to reject differences, and require full SHA-256 to confirm content matches. Keep original names and locations in the inventory. Related drafts, format variants, and contents inside archives need separate evidence.
- Choose a logical destination for each item independently of which equivalent copy has the preferred metadata. Prefer the oldest trustworthy modification time when relevant. Preserve other meaningful metadata and dates as provenance, and flag conflicts the destination cannot represent. For example, if the canonical folder already has identical bytes for A and B, retain those paths. Record an older reliable date from the source if applicable and copy missing C into that folder. Keep both versions of D if their contents differ and the intended destination would collide.

## Route by folder and account for coverage
- Map each source folder to a destination subtree using the collection's existing layout or the user's placement choices. Preserve relative paths under the mapped destination when suitable. Record differently named or located byte-identical keepers explicitly. An existing keeper satisfies the content match, while its current path still needs to make sense for use and references.
- Plan source-only files alongside matches. Copy files with a clear home and keep conflicting or ambiguous paths in the review list with their source context. After the batch, show what is already represented, what was copied, and what remains unresolved or excluded. Retain the source tree as an independent copy. Use coverage in the manifest to assess reuse readiness.

## Dry run and capacity
- Default to a dry run that leaves both trees untouched. Record destination paths, source identities, hashes, required metadata, collisions, actions, and any verification gaps. Report the candidate batch size, target filesystem and mount identity, usable space, and the largest batch that fits. Keep inventories and journals outside public checkouts.
- Estimate peak additional storage before copying. Budget logical file sizes unless the copy method has demonstrated sparse or shared extent preservation on the destination. Include temporary files, concurrent staging, filesystem overhead, and a free-space reserve. Count retained copies and backups that need extra space. Check user-available blocks, applicable quotas, and available inodes or file-count limits where the filesystem exposes them. Avoid counting space that might be reclaimed later. If the batch does not fit, show the deficit and plan a smaller batch or a larger destination.

## Copy, verify, and retain
- For an authorized batch, recheck the expected mounted destination and capacity before starting and as files are queued. Stop new writes if the destination changes, the free-space budget fails, or a copy reports a space, quota, or I/O error. Retain verified files and leave incomplete data in an identified temporary state. Report the remaining work without counting partial files as transferred.
- Record each operation before copying. Write a temporary file on the destination filesystem, check that the source stayed stable, verify the destination bytes with full SHA-256, and check required metadata. Flush the staged file and use a same-filesystem publish operation that refuses replacement. Where supported, sync the destination directory entry before recording durable completion. Keep the source. On retry, reconcile the journal, partial files, and final paths before resuming. An existing occupant requires verification or a collision decision.
- Mark a source ready to reuse only when every in-scope item has a verified destination match or an explicit approved disposition. A status entry does not authorize erasure. When reuse is authorized, confirm the required independent copies will survive it. Count physical devices because two paths on one device share a hardware failure domain.
- A mirror can provide redundancy against a drive failure. Where recovery from an accidental deletion or bad update matters, maintain a separate versioned backup.

## Tools and performance
Reuse existing inventories and keep one sequential reader for a seek-bound source drive as a default. Use native traversal or Python and SQLite for a new scanner. Benchmark the actual storage and compare cold-data and warm-data runs before enabling concurrency. On fast storage, bounded overlap of reads and hashing can help large files, and two file workers can help a mixed tree. Start with the measured setting for that device. Hash full content only when necessary and report whether the scan used cached digests.

Keep read-and-hash concurrency bounded. Give each worker an independent reader and hash state for separate files, or use a single ordered hash consumer with exclusive ownership of each buffer until hashing completes. Keep copy publication separate from scan concurrency. Before using an apply tool on an archive, exercise a write-free dry run, insufficient space, space loss during a copy, a changed source, an occupied destination, and interruption followed by retry using throwaway fixtures. Verify that each failure preserves the source and leaves only verified data at final paths.

## Verified copy executor
Use [verified_copy.py](scripts/verified_copy.py) on Linux to apply a reviewed batch of regular files on a destination with hard-link and directory-sync support. Provide a JSON array of explicit relative routes, for example `[{"source":"intake/a.bin","destination":"projects/a.bin"}]`. Include one route per destination. Track additional duplicate paths and unmapped items in the broader inventory. This executor checks the specified destination paths, including keepers you map explicitly, and leaves placement decisions to the plan.

```sh
python3 scripts/verified_copy.py /source-root /archive-root routes.json
python3 scripts/verified_copy.py /source-root /archive-root routes.json --apply --expect REVIEWED_FINGERPRINT --journal /private/run.jsonl
```

Run from the skill directory or use an absolute script path. Use the dry run's fingerprint after reviewing its routes and capacity. Keep the journal outside both data roots. `--workers 2` allows two independent hash readers during preflight. Copy and publication are serial. Set `--reserve-bytes` based on the volume and batch. A dry run opens files with access-time updates disabled and reports when it lacks the necessary access. The executor verifies content, modification time, and ordinary permission bits for new files. Handle directory metadata, ACLs, extended attributes, resource forks, hard-link groups, and preserved sparseness separately when they matter.

After an interrupted run, account for journaled partials, run a fresh dry run, and use a new journal for the remaining work. Previously completed paths are verified again and appear as already present. Inspect the journal before removing any orphaned temporary files.
