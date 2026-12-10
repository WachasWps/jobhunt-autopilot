#!/usr/bin/env python3
"""LinkedIn Easy Apply in your real Chrome (browser-mcp). No AI model, no API tokens.

Finds Easy Apply jobs (last 24 h) for the dashboard locations, keeps engineering roles in your stack that
aren't senior, and fills each Easy Apply form from profile.json. Every answer comes from rules below; a
required question with no rule => the application is DISCARDED (never guessed) and the question is saved to
state/easy_apply_unknown.json so you can add a rule. Stops for the day on LinkedIn's Easy Apply limit or any
captcha/checkpoint. Logs each submission to data/applications.csv as SUBMITTED.

    .venv/bin/python3 autopilot/easy_apply.py [--max 25] [--dry-run]   # dry-run fills forms but discards at the end
"""
import csv, json, os, re, sys, time
from urllib.parse import quote

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import candidate, judge, roles
import settings as cfg
from common import APPLIED, OUT

judge.OUT = OUT
from social_sources import LI_CARD, LI_JOB_QUERIES, LI_SEARCHES, Checkpoint, _clean, _guard, _li_fetch, _li_job_detail, _li_poster

STATE = os.path.join(cfg.STATE_DIR, 'easy_apply.json')
UNKNOWN = os.path.join(cfg.STATE_DIR, 'easy_apply_unknown.json')
LIMIT_DAY = os.path.join(cfg.STATE_DIR, 'easy_apply_limit_day.txt')  # LinkedIn's own daily cap was ~35 on Nov 17
SENIOR_T = re.compile(r'\b(senior|sr\.?|lead|staff|principal|manager|head|director|architect|vp|avp|vice president|chief|cto)\b', re.I)
SENT_TEXT = re.compile(r'your application was sent|application (was )?(sent|submitted)|application sent', re.I)  # LinkedIn shows "Application submitted"
LIMIT_TEXT = re.compile(r'reached (the|your|today.s) .{0,30}(limit|maximum)|easy apply limit|limit.{0,20}applications', re.I)

# ---------------------------------------------------------------- answers (all from profile.json)
YEARS_TOTAL = int(candidate.get('experience.years_total', 0))
YEARS_SPLIT = tuple(candidate.get('experience.years_split', [YEARS_TOTAL, 0]))  # "years" + "additional months" dropdown pairs
SKILL_YEARS = [(p, int(y)) for p, y in candidate.get('experience.skills', [])]  # unknown skill => 0 (honest), never inflated
COMP = candidate.get('compensation', {}) or {}
CTC_CURRENT = str(COMP.get('current', ''))
EXPECTED_MIN, EXPECTED_MAX = int(COMP.get('expected_min', 0)), int(COMP.get('expected_max', 0))
EXPECTED_DEFAULT = int(COMP.get('expected_default', EXPECTED_MIN))


def _inr(num, unit):
    n = float(num.replace(',', ''))
    u = (unit or '').lower()
    if u.startswith('m'):
        return int(n * 1_000_000)        # "1.5M INR/yr"
    if u.startswith(('l', 'lpa', 'lac', 'lakh')):
        return int(n * 100_000)          # "12 LPA", "12L"
    if u.startswith('cr'):
        return int(n * 10_000_000)
    return int(n) if n > 10000 else int(n * 100_000)


def job_salary(text):
    """(low, high) in INR per year from a job page, e.g. "1.5M INR/yr - 3M INR/yr", "10-15 LPA", "Up to ₹25 LPA"."""
    t = (text or '').replace('\u2013', '-').replace('\u2014', '-')
    m = re.search(r'₹?\s?([\d.,]+)\s?(M)\s?INR/yr\s?-\s?₹?([\d.,]+)\s?(M)\s?INR/yr', t)
    if m:
        return _inr(m.group(1), 'M'), _inr(m.group(3), 'M')
    m = re.search(r'₹?\s?([\d.]+)\s?(?:L|LPA|lakhs?|lacs?)?\s?(?:-|to)\s?₹?\s?([\d.]+)\s?(LPA|L\b|lakhs?|lacs?)', t, re.I)
    if m:
        return _inr(m.group(1), m.group(3)), _inr(m.group(2), m.group(3))
    m = re.search(r'up to\s?₹?\s?([\d.]+)\s?(LPA|L\b|lakhs?|lacs?)', t, re.I)
    if m:
        return None, _inr(m.group(1), m.group(2))
    return None


def expected_for(job):
    """Your expected band (profile.json compensation), fitted to the job's posted range when there is one."""
    sal = job.get('salary')
    if not sal:
        return EXPECTED_DEFAULT
    lo, hi = sal
    lo = lo or 0
    if lo > EXPECTED_MAX:
        return lo                         # they pay more than your band: ask their minimum, never less than offered
    if hi < EXPECTED_MIN:
        return hi                         # the job tops out under your band
    return min(hi, EXPECTED_MAX)          # top of the overlap between their range and your band


def _band(opts, value):
    """Pick the dropdown option whose 'A - B Lakh' range contains value (INR)."""
    for o in opts:
        m = re.search(r'([\d.]+)\s*(?:-|to)\s*([\d.]+)\s*(lakh|lpa|l\b)', o, re.I)
        if m and float(m.group(1)) * 100_000 <= value <= float(m.group(2)) * 100_000:
            return o
    return None
NOTICE_DAYS = str(candidate.get('availability.notice_days', 30))
SHORT_PITCH = candidate.get('pitch.experienced', '')
FRESHER_PITCH = candidate.get('pitch.fresher', '') or SHORT_PITCH
HOME = candidate.CITY
HOME_RE = re.escape(HOME.lower()) if HOME else r'(?!x)x'
COUNTRY_RE = re.escape(candidate.COUNTRY.lower()) if candidate.COUNTRY else r'(?!x)x'


def _years_for(label):
    """A named skill -> its years (unknown skill -> 0). No skill named -> total experience."""
    low = label.lower()
    for pat, y in SKILL_YEARS:
        if re.search(pat, low):
            return y
    if re.search(r'\b(with|in|using|on)\b\s+(?!total|overall|the industry|industry|software|it\b|professional)', low) \
            and not re.search(r'total|overall', low):
        return 0
    return YEARS_TOTAL


CITY_OPT = re.compile(r'[A-Z][A-Za-z .]+?, [A-Z][A-Za-z ]+?, ' + re.escape(candidate.COUNTRY or 'India'))


def fix_options(q):
    """Many 2026 forms give radios no readable label, so options come back as 'on'. The question text then ends
    with the option words ('...location?* Yes No') or lists the cities in order. Recover them, in radio order."""
    opts = q.get('options') or []
    if q.get('kind') != 'radio' or not opts or any(o not in ('on', '') for o in opts):
        return q
    label = q.get('label') or ''
    m = re.search(r'((?:\b(?:Yes|No|Maybe|Not sure)\b[\s*]*){2,})$', label)
    if m:
        words = re.findall(r'Yes|No|Maybe|Not sure', m.group(1))
        if len(words) == len(opts):
            return dict(q, options=words, label=label[:m.start()].strip())
    cities = CITY_OPT.findall(label)
    if len(cities) == len(opts):
        return dict(q, options=cities)
    return q


def _pick(options, *wants):
    """First option whose text matches one of the wanted regexes (in order)."""
    for w in wants:
        for o in options:
            if o and re.search(w, o, re.I):
                return o
    return None


def answer(q, job):
    """-> value to fill, or None if there is no rule (caller discards the application)."""
    label, kind, opts = q.get('label') or '', q['kind'], q.get('options') or []
    low = label.lower()
    home_or_remote = bool(re.search(HOME_RE + r'|remote', job.get('where', '') + ' ' + job.get('label', ''), re.I))
    yes, no = ('Yes', 'No')

    def yn(v):
        if kind in ('radio', 'select'):
            return _pick(opts, r'^\s*' + (yes if v else no) + r'\b')
        if kind == 'checkbox':
            return v
        return yes if v else no

    # ---- contact / identity
    if re.search(r'first name', low): return candidate.FIRST
    if re.search(r'last name|surname', low): return candidate.LAST
    if re.search(r'mobile|phone', low) and 'country' not in low: return candidate.PHONE or None
    if re.search(r'country code', low): return _pick(opts, r'^' + re.escape(candidate.get('phone_country') or candidate.COUNTRY or 'India'))
    if re.search(r'e-?mail', low): return _pick(opts, re.escape(candidate.EMAIL)) if opts else candidate.EMAIL
    if re.search(r'linkedin', low): return candidate.LINKS.get('linkedin') or None
    if re.search(r'github|portfolio|website|personal (site|url)', low):
        return candidate.LINKS.get('portfolio') or candidate.LINKS.get('github') or None
    if re.search(r'(current|present).{0,15}(city|location)|where (are you|do you) (based|live|located)|location \(city\)|^city', low):
        return HOME if kind in ('text', 'textarea') else _pick(opts, HOME_RE)
    # ---- compensation / notice
    if re.search(r'notice period|\bnp\b|joining time|how soon|earliest.{0,10}(start|join)', low):
        if kind in ('text', 'number'): return NOTICE_DAYS
        nd = int(NOTICE_DAYS)
        if nd <= 0:
            return _pick(opts, r'immediate', r'^0|less than|0-30|< ?30|within 30|15 days')
        if nd <= 30:
            return _pick(opts, rf'^{nd}\b|{nd} days', r'less than 30|0-30|< ?30|within 30|1 month|30 days', r'immediate')
        return _pick(opts, rf'^{nd}\b|{nd} days', r'2 months|60 days' if nd <= 60 else r'3 months|90 days', r'more than')
    if re.search(r'immediate(ly)? join|immediate joiner|join immediately', low): return yn(int(NOTICE_DAYS) <= 0)
    if re.search(r'join within|start within|available to join', low):
        n = re.search(r'(\d+)\s*(days|weeks|month)', low)
        days = int(n.group(1)) * (7 if n and n.group(2) == 'weeks' else 30 if n and n.group(2) == 'month' else 1) if n else 30
        return yn(days >= int(NOTICE_DAYS))
    if re.search(r'(expected|desired|expectation).{0,12}(ctc|salary|compensation|package)|(ctc|salary|compensation).{0,6}expect', low):
        exp = expected_for(job)
        return str(exp) if kind in ('text', 'number') else _band(opts, exp)
    if re.search(r'(current|present|last).{0,12}(ctc|salary|compensation|package)|\bctc\b|\bsalary\b|annual compensation', low):
        if not CTC_CURRENT:
            return None
        return CTC_CURRENT if kind in ('text', 'number') else _band(opts, int(CTC_CURRENT))  # "What is your CTC?" = current
    # ---- work authorization / location
    auth = [c.lower() for c in candidate.get('work_authorization.countries', [candidate.COUNTRY]) if c]
    if re.search(r'sponsor', low): return yn(bool(candidate.get('work_authorization.needs_sponsorship')))
    if re.search(r'authori[sz]ed|legally (able|allowed|eligible)|right to work|work permit', low):
        named = re.findall(r'united states|\bus\b|\busa\b|\buk\b|united kingdom|canada|europe|germany|australia|india|singapore|uae', low)
        return yn(not named or any(n in a or a in n for n in named for a in auth))
    if re.search(r'relocat', low):
        city = re.search(r'relocat\w*\s+(?:to\s+)?(?:the\s+)?([A-Z][a-z]+)', label)
        if city and not re.match(HOME_RE + r'|job|this|our|the|office|location', city.group(1), re.I):
            return yn(False)  # "ready to relocate to Chennai?" -> no; remote or your home city only
        return yn(home_or_remote)
    if re.search(r'^country\b|country of (residence|citizenship)|which country|current country', low):
        return candidate.COUNTRY if kind in ('text', 'textarea') else _pick(opts, r'^' + COUNTRY_RE)
    if re.search(r'commut|on-?site|in-?office|\boffice\b|work(ing)? from (the )?office|\bwfo\b|hybrid|reliable transportation', low):
        return yn(home_or_remote)
    if re.search(r'remote', low): return yn(True)
    if kind in ('radio', 'select') and opts and any(re.search(HOME_RE, o, re.I) for o in opts):
        return _pick(opts, HOME_RE)  # "which location / preferred city" with a list of cities
    if re.search(r'shift|night|us hours|uk hours|rotational', low): return yn(bool(candidate.get('availability.night_shift')))
    # ---- fresher status (the dashboard "Apply as" decides how you present for this job)
    fresher = job.get('as') == 'fresher'
    if re.search(r'\bfresher\b|new grad|recent graduate', low) and not re.search(r'year', low): return yn(fresher)
    if re.search(r'202\d.{0,25}(batch|pass ?-?outs?|graduat)|(batch|pass ?-?out|graduat\w*).{0,25}202\d', low):
        return yn(str(candidate.get('education.grad_year', '')) in low)  # "Are you a 2025/2026 pass-out?"
    if re.search(r'looking for an? intern', low): return yn(False)
    if re.search(r'internships?', low) and re.search(r'have you|did you|done|completed|any', low): return yn(True)
    if re.search(r'backlog|arrear|\bkt\b', low):
        bl = int(candidate.get('education.backlogs', 0) or 0)
        if kind in ('text', 'number'):
            return str(bl)
        return yn(bl > 0) if re.search(r'do you|any|have you|active', low) else (_pick(opts, r'^0|none|no') if not bl else _pick(opts, rf'^{bl}\b'))
    if re.search(r"driv(ing|er'?s?) licen[cs]e", low): return yn(bool(candidate.get('availability.drivers_license')))
    # ---- education
    if re.search(r"bachelor|graduat|degree|b\.?e\b|b\.?tech|engineering degree", low) and not re.search(r'master|m\.?tech|phd|mba', low):
        return yn(True)
    if re.search(r'master|m\.?tech|phd|mba', low): return yn(bool(candidate.get('education.has_masters')))
    cg, gy = str(candidate.get('education.cgpa', '')), str(candidate.get('education.grad_year', ''))
    if re.search(r'cgpa|gpa|percentage', low):
        if not cg: return None
        return cg if kind in ('text', 'number') else _pick(opts, '^' + re.escape(cg.split('.')[0]))
    if re.search(r'(passing|graduation) year|year of (passing|graduation)', low):
        if not gy: return None
        return gy if kind in ('text', 'number') else _pick(opts, re.escape(gy))
    # ---- language / EEO
    if re.search(r'english', low): return _pick(opts, r'fluent|professional|native|advanced', r'^yes') if opts else 'Professional'
    if re.search(r'gender|race|ethnic|veteran|disabilit|hispanic|pronoun', low):
        return _pick(opts, r'prefer not|decline|do not wish|not to (say|disclose)|male') if opts else None
    if re.search(r'background (check|verification)|drug (test|screen)|agree|consent|acknowledge|terms|privacy', low):
        return yn(True)
    if re.search(r'previously (worked|employed)|worked (here|for us|at)|current(ly)? employ', low) and not re.search(r'year', low):
        return yn(bool(re.search(r'current', low)))
    if re.search(r'how did you hear|source', low):
        return _pick(opts, r'linkedin') if opts else 'LinkedIn'
    # ---- experience
    if re.search(r'years|experience', low):
        # total experience: experienced = experience.years_total; fresher = full-time months since graduating
        # (experience.fulltime_since), internships during the degree not counted as full-time years
        split = YEARS_SPLIT if not fresher else (0, candidate.fulltime_months())
        if re.search(r'month', low) and kind == 'select':
            return _pick(opts, rf'^{split[1]}\b')
        if kind == 'select' and re.search(r'year', low) and _pick(opts, r'^\d+\s*year'):
            return _pick(opts, rf'^{split[0]}\s*year')
        total_q = not any(re.search(p, low) for p, _ in SKILL_YEARS) and _years_for(label) == YEARS_TOTAL
        y = (0 if fresher else YEARS_TOTAL) if total_q else _years_for(label)
        if kind in ('text', 'number'):
            return str(y)
        if kind in ('radio', 'select', 'checkbox'):
            if re.search(r'do you have|have you|are you', low):
                return yn(y > 0)
            return _pick(opts, rf'^{y}\b', rf'\b{y}\b', r'^1\b|1-2|0-2|1 to 3|1-3') if y else _pick(opts, r'^0|none|no experience|less than 1')
    if re.search(r'do you have|have you (worked|used|built)|are you (familiar|proficient|comfortable)|hands-on', low):
        return yn(_years_for(label) > 0)
    if kind == 'textarea' and re.search(r'cover letter|why|about yourself|summary|additional|anything else|message', low):
        return FRESHER_PITCH if fresher else SHORT_PITCH
    if re.search(r'headline', low): return candidate.get('headline') or None
    return None


# ---------------------------------------------------------------- page scripts
SCAN_JS = r"""(() => {
  const PRIMARY = /^(Next|Review|Submit application|Continue to next step|Review your application)$/i;
  const btn = [...document.querySelectorAll('button')].find(b => b.offsetParent && PRIMARY.test((b.innerText || b.getAttribute('aria-label') || '').trim()));
  if (!btn) return {nomodal: true, text: (document.body.innerText || '').slice(0, 1500)};
  let c = btn;
  for (let i = 0; i < 15 && c.parentElement; i++) { c = c.parentElement; if (/\d+\/\d+ pages|Contact info|Review your application/.test(c.innerText || '') && (c.innerText || '').length > 150) break; }
  const lab = el => { const l = el.id && document.querySelector('label[for="' + CSS.escape(el.id) + '"]'); return l ? l.innerText : ''; };
  const near = el => { let a = el; for (let i = 0; i < 6 && a.parentElement; i++) { a = a.parentElement;
      if (a.querySelectorAll('input:not([type=hidden]), select, textarea').length > 1 && el.type !== 'radio') break;
      const t = (a.innerText || '').trim(); if (t.length > 6) return t; } return ''; };
  const qs = []; let n = 0; const groups = new Set();
  for (const el of c.querySelectorAll('input:not([type=hidden]), select, textarea')) {
    if (el.type === 'radio') {
      const g = el.closest('fieldset') || el.closest('[role=radiogroup]') || el.parentElement.parentElement.parentElement;
      if (groups.has(g)) continue; groups.add(g);
      const key = 'q' + (n++); g.setAttribute('data-ea', key);
      const radios = [...g.querySelectorAll('input[type=radio]')];
      // 2026 forms often have no <legend> and no label[for]: fall back to the group's own text / the wrapping label
      const optText = r => { let t = lab(r) || (r.closest('label') || {}).innerText || '';
        if (!t && r.nextElementSibling) t = r.nextElementSibling.innerText || '';
        if (!t && r.nextSibling) t = r.nextSibling.textContent || '';
        if (!t && r.parentElement && r.parentElement.querySelectorAll('input[type=radio]').length === 1) t = r.parentElement.innerText || '';
        return (t || r.value || '').trim().replace(/\s+/g, ' ').slice(0, 100); };
      const lbg = g.getAttribute('aria-labelledby');
      const legend = g.querySelector('legend');
      let title = (legend ? legend.innerText : '') || (lbg ? lbg.split(' ').map(i => document.getElementById(i)).filter(Boolean).map(x => x.innerText).join(' ') : '');
      if (!title) { let a = g; for (let i = 0; i < 3 && a; i++, a = a.parentElement) { const t = (a.innerText || '').trim(); if (t.length > radios.map(optText).join(' ').length + 8) { title = t; break; } } }
      qs.push({key, kind: 'radio', label: (title || '').trim().replace(/\s+/g, ' ').slice(0, 300),
               options: radios.map(optText), value: radios.findIndex(r => r.checked)});
      continue;
    }
    if (!el.offsetParent && el.type !== 'checkbox') continue;
    const key = 'q' + (n++); el.setAttribute('data-ea', key);
    let label = lab(el) || el.getAttribute('aria-label') || '';
    const lb = el.getAttribute('aria-labelledby');
    if (!label && lb) label = lb.split(' ').map(i => document.getElementById(i)).filter(Boolean).map(x => x.innerText).join(' ');
    if (!label) label = near(el);
    const kind = el.tagName === 'SELECT' ? 'select' : el.tagName === 'TEXTAREA' ? 'textarea' : el.type === 'checkbox' ? 'checkbox' : el.type === 'number' ? 'number' : 'text';
    qs.push({key, kind, label: label.trim().replace(/\s+/g, ' ').slice(0, 300), value: el.type === 'checkbox' ? el.checked : (el.value || ''),
             options: el.tagName === 'SELECT' ? [...el.options].map(o => o.text.trim()) : undefined,
             required: !!(el.required || el.getAttribute('aria-required') === 'true'),
             typeahead: el.getAttribute('role') === 'combobox' || !!el.getAttribute('aria-autocomplete')});
  }
  const txt = c.innerText || '';
  return {page: (txt.match(/\d+\/\d+ pages/) || [''])[0], button: (btn.innerText || '').trim(), qs,
          errors: (txt.match(/Invalid input|Please (enter|make|select)[^\n]{0,60}|Enter a (whole|decimal) number[^\n]{0,60}|This field is required|is required/gi) || []).slice(0, 5),
          head: txt.slice(0, 200)};
})()"""

FILL_JS = r"""(async (answers) => {
  const out = {};
  const setv = (el, v) => { const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : el.tagName === 'SELECT' ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
    Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, v); el.dispatchEvent(new Event('input', {bubbles: true})); el.dispatchEvent(new Event('change', {bubbles: true})); };
  for (const [key, val] of Object.entries(answers)) {
    const el = document.querySelector('[data-ea="' + key + '"]'); if (!el) { out[key] = 'missing'; continue; }
    if (el.tagName !== 'INPUT' && el.tagName !== 'SELECT' && el.tagName !== 'TEXTAREA') {
      const radios = [...el.querySelectorAll('input[type=radio]')]; const r = radios[val];
      if (r) { const l = r.id && document.querySelector('label[for="' + CSS.escape(r.id) + '"]'); (l || r).click(); out[key] = 'ok'; } else out[key] = 'noradio';
      continue; }
    if (el.type === 'checkbox') { if (el.checked !== val) { const l = el.id && document.querySelector('label[for="' + CSS.escape(el.id) + '"]'); (l || el).click(); } out[key] = 'ok'; continue; }
    if (el.tagName === 'SELECT') { const o = [...el.options].find(o => o.text.trim() === val); if (o) { setv(el, o.value); out[key] = 'ok'; } else out[key] = 'nooption'; continue; }
    el.focus(); setv(el, String(val));
    if (el.getAttribute('role') === 'combobox' || el.getAttribute('aria-autocomplete')) {
      await new Promise(r => setTimeout(r, 1500));
      const opt = [...document.querySelectorAll('[role=option]')].find(o => o.offsetParent); if (opt) opt.click(); }
    el.dispatchEvent(new Event('blur', {bubbles: true})); out[key] = 'ok';
  }
  return out;
})(ANSWERS)"""

CLICK_JS = r"""(() => { const P = /^(NAMES)$/i;
  // the job page's "Easy Apply" is often an <a>, not a <button>
  const b = [...document.querySelectorAll('button, a, [role=button]')].find(b => b.offsetParent && P.test((b.innerText || b.getAttribute('aria-label') || '').trim()));
  if (!b) return ''; b.click(); return (b.innerText || b.getAttribute('aria-label') || '').trim(); })()"""

DISCARD_JS = r"""(async () => { const f = re => [...document.querySelectorAll('button')].find(b => b.offsetParent && re.test((b.innerText || b.getAttribute('aria-label') || '').trim()));
  const d = f(/^Dismiss$/i); if (d) d.click(); await new Promise(r => setTimeout(r, 1200));
  const x = f(/^Discard$/i); if (x) x.click(); await new Promise(r => setTimeout(r, 800)); return !!x; })()"""


# ---------------------------------------------------------------- state
def _load(path, default):
    try:
        return json.load(open(path))
    except Exception:
        return default


def _save(path, obj):
    json.dump(obj, open(path + '.tmp', 'w'), indent=1, ensure_ascii=False)
    os.replace(path + '.tmp', path)


def applied_today(state):
    today = time.strftime('%Y-%m-%d')
    return sum(1 for v in state.values() if v.get('status') == 'applied' and v.get('at', '').startswith(today))


def queue_poster_dm(browser, job):
    """After an Easy Apply, queue the job's poster (hiring manager or in-house recruiter) for a LinkedIn note that says
    you just applied. About a third of jobs show a public poster. dm_outreach.py sends it."""
    try:
        body = _li_job_detail(browser, job['id'])
        poster = _li_poster(body) if body else None
    except Checkpoint:
        return False
    except Exception:
        return False
    if not poster:
        return False
    p = dict(poster=poster, company=job.get('company', ''), title=job.get('title', ''), url=f"https://www.linkedin.com/jobs/view/{job['id']}/",
             level=job.get('as', ''), text=_clean(body.split('<!--SPLIT-->')[-1])[:500])
    judge._save_dm_leads([judge._dm_lead(p, 'remote', 'applied via Easy Apply')])
    return True


def log_csv(job):
    row = [time.strftime('%Y-%m-%d'), job['company'], job['title'], job.get('where', ''), f"https://www.linkedin.com/jobs/view/{job['id']}/",
           'LinkedIn profile resume', 'SUBMITTED',
           f'LinkedIn Easy Apply (automatic, easy_apply.py); expected CTC {expected_for(job)}; notice {NOTICE_DAYS} days']
    with open(APPLIED, 'a', newline='', encoding='utf-8') as f:
        csv.writer(f).writerow(row)


# ---------------------------------------------------------------- flow
def collect(browser, s, pages=3):
    searches = [LI_SEARCHES[k] for k in (list(LI_SEARCHES) if s['any_location'] else s['locations']) if k in LI_SEARCHES]
    browser.navigate('https://www.linkedin.com/jobs/')
    time.sleep(3)
    _guard(browser, 'linkedin_jobs')
    jobs = {}
    for loc, wt, label in searches:
        for q, searched_as in roles.queries(s):  # dashboard "Roles" + "Apply as"
            for page in range(pages):
                url = (f'/jobs-guest/jobs/api/seeMoreJobPostings/search?keywords={quote(q)}&location={quote(loc)}'
                       f'&f_WT={wt}&f_AL=true&f_TPR=r604800{roles.li_filter(searched_as)}&start={page * 10}')
                got = LI_CARD.findall(_li_fetch(browser, url))
                for jid, title, sub, where, rest in got:
                    jobs.setdefault(jid, dict(id=jid, title=_clean(title), company=_clean(sub), where=_clean(where), label=label,
                                              searched_as=searched_as))
                time.sleep(2)
                if len(got) < 10:
                    break
    return list(jobs.values())


NOT_A_JOB = re.compile(r'apprentic|\bintern(ship)?\b|\bdiploma\b|\btest engineer|\btester\b|\bqa\b|compliance|order management|service engineer', re.I)


# A years minimum written in the title ("7+ Yrs", "3-6 Years", "4 to 8 yrs"): the first number is the minimum.
TITLE_YEARS = re.compile(r'\b(\d{1,2})\s*(?:\+|-|to)?\s*(?:\d{1,2}\s*)?\+?\s*(?:yrs?|years?)\b', re.I)


def keep(job, s):
    if SENIOR_T.search(job['title']):
        return 'senior title'
    m = TITLE_YEARS.search(job['title'])
    if m and int(m.group(1)) > YEARS_TOTAL + 1:
        return 'senior title'  # "AI/ML Engineer (7+ Yrs)" asks for far more than you have
    if NOT_A_JOB.search(job['title']):
        return 'apprenticeship / internship / non-software trainee'
    if judge.classify(job['title'], job['title']) == 'other':
        return 'not your stack'
    if not roles.title_ok(job['title'], s):
        return 'role not selected'
    if not roles.treat_as(roles.job_level(job['title'], '', '', job.get('searched_as', '')), s) and s.get('apply_as') == 'fresher' \
            and job.get('searched_as') != 'fresher':
        return 'not entry-level (Apply as: Fresher)'
    return ''


TECHNICAL = re.compile(r'^(AttributeError|PageError|RuntimeError|Empty|TimeoutError)\b')  # Chrome did not answer; not about the job


def retry(old):
    """A job that failed only because the browser hung gets up to 3 tries. apply_one() skips it if it did go through."""
    return old.get('status') == 'failed' and bool(TECHNICAL.match(old.get('reason') or '')) and old.get('tries', 1) < 3


def apply_one(browser, job, dry_run=False):
    """-> (status, reason, unknown_questions). status: applied | skipped | failed | limit"""
    browser.navigate(f"https://www.linkedin.com/jobs/view/{job['id']}/")
    time.sleep(4)
    _guard(browser, 'linkedin_jobs')
    top = browser.js("(() => (document.querySelector('main') || document.body).innerText.slice(0, 2500))()") or ''
    if re.search(r'\bApplied\b.{0,30}ago|Application (submitted|sent)|No longer accepting applications', top):
        return 'skipped', 'already applied or closed', []
    # fresher or experienced answers for THIS job (dashboard "Apply as"; 'both' = by the job's own level)
    # LinkedIn's "remote" search filter lets on-site jobs through (a solar company in another city once): read the job page itself
    wp = re.search(r'\n(On-site|Hybrid|Remote)\n', top)
    if wp and wp.group(1) != 'Remote' and not re.search(HOME_RE, f"{job.get('where', '')} {top[:300]}", re.I):
        return 'skipped', f"{wp.group(1).lower()} outside {HOME or 'your city'}", []
    job['salary'] = job_salary(top)  # expected CTC follows the job's own range (expected_for)
    job['as'] = roles.treat_as(roles.job_level(job['title'], top, top, job.get('searched_as', '')), cfg.load())
    if not job['as']:
        return 'skipped', 'not entry-level (Apply as: Fresher)', []
    if not browser.js(CLICK_JS.replace('NAMES', 'Easy Apply')):
        return 'skipped', 'no Easy Apply button', []
    time.sleep(3)
    last_page, same = '', 0
    for step in range(14):
        scan = browser.js(SCAN_JS) or {}
        if scan.get('nomodal'):
            t = scan.get('text', '')
            if LIMIT_TEXT.search(t):
                return 'limit', 'LinkedIn Easy Apply daily limit', []
            if SENT_TEXT.search(t) and step:
                return 'applied', '', []
            return 'failed', 'form did not open', []
        if LIMIT_TEXT.search(scan.get('head', '')):
            browser.js(DISCARD_JS)
            return 'limit', 'LinkedIn Easy Apply daily limit', []
        answers, unknown = {}, []
        for q in scan.get('qs', []):
            q = fix_options(q)
            has = (q['kind'] == 'radio' and q.get('value', -1) >= 0) or (q['kind'] == 'checkbox' and q.get('value')) or \
                  (q['kind'] not in ('radio', 'checkbox') and q.get('value') and not re.match(r'select an option', str(q.get('value')), re.I))
            if has:
                continue
            a = answer(q, job)
            if a is None:
                if q['kind'] == 'radio' or q.get('required'):
                    unknown.append(dict(label=q['label'], kind=q['kind'], options=(q.get('options') or [])[:8]))
                continue
            if q['kind'] == 'radio':
                a = (q.get('options') or []).index(a) if a in (q.get('options') or []) else None
                if a is None:
                    unknown.append(dict(label=q['label'], kind='radio', options=(q.get('options') or [])[:8]))
                    continue
            answers[q['key']] = a
        if unknown:
            browser.js(DISCARD_JS)
            return 'skipped', 'unanswered: ' + '; '.join(u['label'][:80] for u in unknown), unknown
        if answers:
            browser.js(FILL_JS.replace('ANSWERS', json.dumps(answers)))
            time.sleep(1)
        if scan.get('button', '').lower().startswith('submit'):
            if dry_run:
                browser.js(DISCARD_JS)
                return 'skipped', 'dry run (form complete, not submitted)', []
            browser.js("(() => { const c = [...document.querySelectorAll('input[type=checkbox]')].find(x => x.offsetParent && /follow/i.test((x.closest('label') || x.parentElement).innerText || '')); if (c && c.checked) c.click(); })()")
            browser.js(CLICK_JS.replace('NAMES', 'Submit application'))
            time.sleep(4)
            after = browser.js("(() => (document.body.innerText || '').slice(0, 4000))()") or ''
            browser.js(CLICK_JS.replace('NAMES', 'Done|Dismiss|Not now'))
            if SENT_TEXT.search(after):
                return 'applied', '', []
            return 'failed', 'submit clicked, no confirmation seen', []
        clicked = browser.js(CLICK_JS.replace('NAMES', 'Next|Review|Continue to next step|Review your application'))
        time.sleep(2)
        page = scan.get('page', '')
        same = same + 1 if page == last_page else 0
        last_page = page
        if not clicked or same >= 2:
            again = browser.js(SCAN_JS) or {}
            browser.js(DISCARD_JS)
            return 'skipped', 'stuck on a step: ' + '; '.join(again.get('errors') or [])[:150], []
    browser.js(DISCARD_JS)
    return 'skipped', 'too many steps', []


def main(max_apply=25, dry_run=False):
    from mcp_browser import Browser
    s = cfg.load()
    if not dry_run:
        candidate.require_real()
    # LinkedIn's limit is a rolling ~24 h window, not the calendar day (a 00:35 run still hit the previous day's
    # limit). After it shows "You reached today's Easy Apply limit", wait 6 h before trying again.
    try:
        hit_at = float(open(LIMIT_DAY).read().strip())
    except Exception:
        hit_at = 0
    if not dry_run and time.time() - hit_at < 6 * 3600:
        return 0
    if not s.get('easy_apply') and not dry_run:
        judge.record_run('easy_apply', {}, 0, status='disabled')
        return
    state_path = STATE + '.dryrun.json' if dry_run else STATE  # a dry run must not mark real jobs as done
    state, unknown_all = _load(state_path, {}), _load(UNKNOWN, {})
    cap = s.get('easy_apply_daily_cap', 50)
    t0, counts, applied = time.time(), dict(posts=0, seen_before=0, senior=0, location=0, candidates=0), 0
    status, err = 'ok', ''
    try:
        with Browser() as b:
            jobs = collect(b, s)
            counts['posts'] = len(jobs)
            todo = []
            for j in jobs:
                if j['id'] in state and not retry(state[j['id']]):
                    counts['seen_before'] += 1
                    continue
                why = keep(j, s)
                if why:
                    state[j['id']] = dict(status='filtered', reason=why, at=time.strftime('%Y-%m-%d %H:%M'), title=j['title'], company=j['company'])
                    counts['senior' if why == 'senior title' else 'location'] += 1
                    continue
                todo.append(j)
            counts['candidates'] = len(todo)
            if dry_run:
                todo = todo[:max_apply]  # a dry run never "applies", so cap the attempts instead
            for j in todo:
                if applied >= max_apply or applied_today(state) >= cap:
                    break
                try:
                    st, why, unk = apply_one(b, j, dry_run)
                except Checkpoint:
                    raise
                except Exception as e:
                    st, why, unk = 'failed', f'{type(e).__name__}: {e}'[:150], []
                if st == 'limit':
                    status, err = 'ok', "LinkedIn's Easy Apply limit reached; retrying in 6 hours"
                    open(LIMIT_DAY, 'w').write(str(time.time()))
                    break
                tries = state.get(j['id'], {}).get('tries', 1) + 1 if j['id'] in state else 1
                state[j['id']] = dict(status=st, reason=why, at=time.strftime('%Y-%m-%d %H:%M'), title=j['title'], company=j['company'],
                                      where=j.get('where', ''), tries=tries)
                for u in unk:
                    k = u['label'][:120]
                    unknown_all.setdefault(k, dict(u, count=0, example_job=j['id']))['count'] += 1
                if st == 'applied':
                    applied += 1
                    log_csv(j)
                    if queue_poster_dm(b, j):
                        counts['dm_queued'] = counts.get('dm_queued', 0) + 1
                _save(state_path, state)
                _save(UNKNOWN, unknown_all)
                time.sleep(6)
    except Checkpoint as e:
        status, err = 'checkpoint', str(e)
    except Exception as e:
        status, err = 'error', f'{type(e).__name__}: {e}'
    finally:
        _save(state_path, state)
        _save(UNKNOWN, unknown_all)
    judge.record_run('easy_apply', counts, applied, status=status, error=err, auto_sent=applied, seconds=time.time() - t0)
    return applied


if __name__ == '__main__':
    from mcp_browser import run_and_exit
    mx = int(sys.argv[sys.argv.index('--max') + 1]) if '--max' in sys.argv else 25
    run_and_exit(lambda: print('applied', main(mx, dry_run='--dry-run' in sys.argv)))
