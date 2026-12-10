#!/usr/bin/env python3
"""Check a cold-email batch JSON before sending. Prints only problems, then a one-line summary.

Usage: python3 autopilot/lint_drafts.py data/COLD-local-hn-2026-12-01-1200.json [--allow-relocate]
Checks: dashes / middle dots, overclaims and confidential names you list in profile.json ("lint"), a project
credited to the wrong company, relocation offers, word count, call to action, attachment exists, MX record for
the recipient domain, already contacted (dedupe).
"""
import json, os, re, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import candidate
from common import ROOT, contacted_index, lookup

# Phrases that overstate what you did, e.g. ["built (the|an) ai assistant end to end", "you built its tool layer"]
OVERCLAIMS = [tuple(x) for x in candidate.get('lint.overclaims', []) or []]
if candidate.get('current_job.confidential_regex'):
    OVERCLAIMS.append((candidate.get('current_job.confidential_regex'), 'confidential name (customer or partner of your employer)'))
RELOCATE = r'(happy|open|willing|ready) to (move|relocate)|relocat'
# Which company each project belongs to. A writer (template or model) can credit a project to the wrong job.
# A sentence that names a project and a company that doesn't own it is flagged.
# profile.json lint.project_owners: [{"project": "regex", "company": "Acme", "company_regex": "acme"}]
_PO = candidate.get('lint.project_owners', []) or []
OWNERS = [(o['project'], o['company'], (o.get('company_regex') or o['company']).lower().split('|')) for o in _PO]
COMPANIES = {o['company']: o.get('company_regex') or re.escape(o['company'].lower()) for o in _PO}
CTA = candidate.get('messages.cta', '') or ''


def misattributions(body):
    out = []
    for sent in re.split(r'(?<=[.!?])\s+|\n', body):
        low = sent.lower()
        named = [c for c, pat in COMPANIES.items() if re.search(pat, low)]
        if OWNERS and re.search(r'(my|the) (current|present) (job|role|company|employer|work)|where i (currently )?work now|at my day job', low):
            named.append('current job')  # "at my current job" owns none of the listed project facts unless you list it
        for pat, owner, ok in OWNERS:
            if re.search(pat, low) and named and owner not in named and not any(o in low for o in ok):
                out.append(f'"{re.search(pat, low).group(0)}" credited to {", ".join(named)} (it was {owner})')
    return out

def main():
    args = [a for i, a in enumerate(sys.argv[1:], 1) if not a.startswith('--') and sys.argv[i - 1] != '--exclude']
    if not args:
        sys.exit(__doc__)
    path = args[0]
    allow_reloc = '--allow-relocate' in sys.argv
    drafts = json.load(open(path, encoding='utf-8'))
    extra_excl = [sys.argv[sys.argv.index('--exclude') + 1]] if '--exclude' in sys.argv else []
    index = contacted_index(exclude_file=[path] + extra_excl)
    problems = 0
    mx_cache = {}
    for i, d in enumerate(drafts):
        tag = f"[{i}] {d.get('company', '?')} <{d.get('to', '')}>"
        body, subj = d.get('body', ''), d.get('subject', '')
        text = f'{subj}\n{body}'
        issues = []
        if re.search('[\u2014\u2013\u00b7]', text):
            issues.append('has em/en dash or middle dot')
        for pat, why in OVERCLAIMS:
            if re.search(pat, text, re.I):
                issues.append('overclaim: ' + why)
        for m in misattributions(body):
            issues.append('wrong company: ' + m)
        if not allow_reloc and re.search(RELOCATE, body, re.I):
            issues.append('offers to relocate (you chose remote or your own city)')
        words = len(body.split())
        if words > 125:
            issues.append(f'long body ({words} words)')
        if not re.search(r'15 min|quick (chat|call)' + (r'|' + re.escape(CTA[:25]) if CTA else ''), body, re.I):
            issues.append('no call to action')
        if subj != subj.lower():
            issues.append('subject not lowercase')
        att = d.get('attach', '')
        if att and not os.path.exists(att if att.startswith('/') else f'{ROOT}/{att}'):
            issues.append(f'attachment missing: {att}')
        to = d.get('to', '')
        if '@' not in to:
            issues.append('no recipient')
        else:
            dom = to.split('@', 1)[1].lower()
            if dom not in mx_cache:
                r = subprocess.run(['dig', '+short', 'MX', dom], capture_output=True, text=True, timeout=10)
                mx_cache[dom] = bool(r.stdout.strip())
            if not mx_cache[dom]:
                issues.append(f'no MX record for {dom}')
        hits = sorted({h for q in (to, d.get('company', '')) if q for h in lookup(q, index)})
        if hits:
            issues.append('already contacted: ' + '; '.join(f'{w}: {c}' for w, c in hits[:3]))
        if issues:
            problems += 1
            print(tag + '\n  - ' + '\n  - '.join(issues))
    print(f'{len(drafts)} drafts checked, {problems} with problems, {len(drafts) - problems} clean')


if __name__ == '__main__':
    main()
