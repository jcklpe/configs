#!/usr/bin/env python3
"""Offline revision plans. Code-point offsets; exact text; no network or in-place writes."""
import argparse
import difflib
import hashlib
import json
import re
from pathlib import Path


def digest(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def tokens(text):
    # Newlines stay separate so grouping cannot swallow structural boundaries.
    return list(re.finditer(r"\n|[^\S\n]+|\w+(?:['’]\w+)*|[^\w\s]", text))


def validate(plan, source=None):
    if plan.get('version') != 1 or plan.get('offset_unit') != 'unicode-code-point':
        raise ValueError('Unsupported revision plan')
    base, target = plan['source'], plan['target']
    if source is not None and source != base:
        raise ValueError('Source changed; capture a fresh baseline and review a new plan')
    if digest(base) != plan['source_sha256'] or digest(target) != plan['target_sha256']:
        raise ValueError('Plan text/hash mismatch')
    cursor = 0
    previous_start = -1
    result = []
    for op in plan['edits']:
        start, end = op['start'], op['end']
        if type(start) is not int or type(end) is not int or not 0 <= cursor <= start <= end <= len(base) or start == previous_start:
            raise ValueError('Overlapping, duplicate, or invalid edit range')
        if base[start:end] != op['old'] or op['old'] == op['new']:
            raise ValueError('Edit preimage mismatch or unchanged edit')
        result.extend((base[cursor:start], op['new']))
        cursor, previous_start = end, start
    result.append(base[cursor:])
    if ''.join(result) != target:
        raise ValueError('Edits do not reconstruct target')
    return plan


def phrase_edits(source, target):
    a, b = tokens(source), tokens(target)
    av, bv = [x.group() for x in a], [x.group() for x in b]
    codes = list(difflib.SequenceMatcher(None, av, bv, autojunk=False).get_opcodes())
    # Merge tiny accidental matches inside a changed phrase, but retain meaningful multiword spans and all newlines.
    groups = []
    for tag, i, j, k, l in codes:
        if tag == 'equal':
            continue
        if groups:
            pi, pj, pk, pl = groups[-1]
            shared = ''.join(av[pj:i])
            words = re.findall(r'\w+', shared)
            if '\n' not in shared and len(words) <= 1 and len(shared) <= 12:
                groups[-1] = (pi, j, pk, l)
                continue
        groups.append((i, j, k, l))
    edits = []
    for i, j, k, l in groups:
        start = a[i].start() if i < len(a) else len(source)
        end = a[j-1].end() if j > i else start
        new_start = b[k].start() if k < len(b) else len(target)
        new_end = b[l-1].end() if l > k else new_start
        edits.append(dict(start=start, end=end, old=source[start:end], new=target[new_start:new_end]))
    return edits


def compare(source, target, paragraph_mode="blank-lines"):
    if paragraph_mode not in ("blank-lines", "native-lines"):
        raise ValueError("Unknown paragraph mode")
    # Align complete paragraphs first; matching paragraphs must not be diffed against their neighbors.
    def chunks(text):
        pattern = r'[^\n]*\n|[^\n]+$' if paragraph_mode == 'native-lines' else r'.+?(?:\n\n+|\Z)'
        return list(re.finditer(pattern, text, re.S))
    a, b = chunks(source), chunks(target)
    av, bv = [m.group() for m in a], [m.group() for m in b]
    edits = []
    for tag, i, j, k, l in difflib.SequenceMatcher(None, av, bv, autojunk=False).get_opcodes():
        if tag == 'equal':
            continue
        start = a[i].start() if i < len(a) else len(source)
        end = a[j-1].end() if j > i else start
        new = ''.join(bv[k:l])
        if tag == 'replace':
            # Equal block counts do not imply corresponding paragraphs: a heading deletion or move can shift every pair.
            pairs = [(start, source[start:end], new)]
            for offset, old, replacement in pairs:
                edits.extend(dict(op, start=op['start']+offset, end=op['end']+offset) for op in phrase_edits(old,replacement))
        else:
            edits.append(dict(start=start,end=end,old=source[start:end],new=new))
    # Exact unique paragraph moves are advisory links. They do not alter the edit plan or claim fuzzy move detection.
    def blocks(text):
        return [(m.start(), m.group().rstrip('\n')) for m in chunks(text) if m.group().rstrip('\n')]
    before, after = blocks(source), blocks(target)
    moves = []
    for pos, text in before:
        if sum(t == text for _, t in before) != 1 or sum(t == text for _, t in after) != 1:
            continue
        newpos = next(p for p,t in after if t == text)
        removed = any(op['start'] <= pos and op['end'] >= pos+len(text) for op in edits)
        inserted = any(text in op['new'] for op in edits)
        if removed and inserted:
            moves.append(dict(source_start=pos, target_start=newpos, text=text))
    plan = dict(version=1, offset_unit='unicode-code-point', source=source, target=target,
                source_sha256=digest(source), target_sha256=digest(target), edits=edits, moves=moves,
                review_required=True)
    return validate(plan)


def markup(plan, author):
    validate(plan)
    if not author or any(c in author for c in '\"{}\r\n'):
        raise ValueError('Invalid author metadata')
    if any(x in plan['source']+plan['target'] for x in ('{++','{--','{~~','{>>','{==','{author=', '++}', '--}', '~~}', '<<}', '==}', '~>')):
        raise ValueError('Existing or ambiguous markup; resolve it before emitting another layer')
    result = plan['source']
    for op in reversed(plan['edits']):
        old, new = op['old'], op['new']
        payload = '~~'+old+'~>'+new+'~~' if old and new else ('--'+old+'--' if old else '++'+new+'++')
        result = result[:op['start']]+'{author="'+author+'"'+payload+'}'+result[op['end']:]
    return result


def read_exact(path):
    with open(path, encoding="utf-8", newline="") as source:
        return source.read()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest='command', required=True)
    p = subs.add_parser('compare');p.add_argument('source');p.add_argument('target');p.add_argument('--paragraph-mode', choices=['blank-lines','native-lines'], default='blank-lines')
    p = subs.add_parser('check');p.add_argument('plan');p.add_argument('source')
    p = subs.add_parser('critic');p.add_argument('plan');p.add_argument('--author', required=True)
    args = parser.parse_args()
    if args.command == 'compare':
        print(json.dumps(compare(read_exact(args.source), read_exact(args.target), args.paragraph_mode), ensure_ascii=False, indent=2))
    else:
        plan = json.loads(Path(args.plan).read_text())
        if args.command == 'check':
            validate(plan, read_exact(args.source));print('Exact source and target verified; editorial review still required.')
        else:
            print(markup(plan, args.author), end='')

if __name__ == '__main__':
    main()
