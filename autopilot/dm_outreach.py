#!/usr/bin/env python3
"""DM the people behind hiring posts: job posters LinkedIn shows on a job (including every job you Easy Applied to)
and hiring posts that had no email. Runs in your real Chrome via browser-mcp. No AI model, no API tokens.

Who: leads in state/dm_leads.json (job posters) and state/leads_no_email.json (posts that passed every rule in
     judge.triage but had no email). Kept only if the role is in your stack and the dashboard roles, and the poster
     is a person (not a job board / company page / marketplace / pay-per-task gig).
How: LinkedIn  connection request with a note (Premium allows 300 chars), from the author's profile.
     Reddit    Reddit Chat message (old.reddit "send a message" shows a reCAPTCHA, which never gets solved here).
     LinkedIn  follow-up: once the person accepts, ONE message in that chat, only if the invitation note is the only
               message there (dm_followup).
     X         a DM from the author's profile, when their DMs are open and there is no earlier chat (dm_x_enabled).
               Since Dec 3 X Chat lives in an open shadow root, so a script can read and fill it; in November it could not.
Caps: dm_daily_cap (invitations, and separately follow-ups), dm_x_daily_cap. Follow-ups and X DMs go out 9:00 to 21:00
      only. Stops on LinkedIn's invitation limit or any checkpoint.
Logs each DM to data/applications.csv as DM_SENT, and state/dm_sent.json (never DMs the same person twice).

    .venv/bin/python3 autopilot/dm_outreach.py [--dry-run] [--max 10]
"""
import csv, json, os, re, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import candidate, judge, roles
import settings as cfg
from common import APPLIED, OUT
from social_sources import Checkpoint, _guard

judge.OUT = OUT
LEADS = os.path.join(cfg.STATE_DIR, 'leads_no_email.json')
SENT = os.path.join(cfg.STATE_DIR, 'dm_sent.json')
JUNK = re.compile(r'micro1|mercor|outlier|per task|rev(enue)? share|commission only|appointment setter|unpaid|equity only|'
                  r'interview questions|questions commonly asked|follow for more|#jobs|job alert|apply here: https?://lnkd', re.I)
HIRING_POST = re.compile(r"\[hiring\]|\b(we'?re|we are|i'?m|i am|we'?ve been|currently)\s+(actively\s+)?hiring\b|\bhiring\s+(an?|for|our|\d+|multiple)\b|"
                         r"\blooking to hire\b|\bjoin (our|my) (founding )?team\b|\bopen (role|position)s?\b|\bnow hiring\b", re.I)
FOR_HIRE = re.compile(r'\[for hire\]|\bfor hire\b|hire me|looking for (work|a job|opportunit)|open to work|seeking (a )?(job|role|position)', re.I)
AGENCY = re.compile(r'our client|on behalf of|for (a|our) client|placement|consultanc|staffing|recruitment (agency|firm)|'
                    r'hiring for (multiple|various) (positions|companies|roles)|with (manufacturing|leading|reputed|top) (companies|mncs?)', re.I)
PERSON_ASK = re.compile(r"\b(i'?m|we'?re|we are|i am|my team|our team|join us|join our)\b.{0,40}\b(hiring|looking|building|growing|expanding)|"
                        r"\bdms?\b|message me|reach out|ping me|drop (me )?a (message|note|line)", re.I)
SHORT_FACT = {k: d.get('short_fact', '') for k, _, d in candidate.domains()}
EMPLOYER = candidate.employer_regex()  # never DM your own employer about jobs
NOT_A_NAME = re.compile(r'\b(official|labs?|hq|team|jobs?|hiring|careers?|tech|technologies|ai|app|inc|pay|talent|acquisition|recruit\w*|studio|digital|'
                        r'software|solutions|group|media|capital|network|protocol|finance|dev|developer|engineer|founder|news|daily|global)\b', re.I)
DM_HOURS = range(9, 21)  # a DM at 2 am reads as a bot


def in_conversation():
    """Companies that already replied or gave you a next step (the Applications tab). A cold DM there looks careless."""
    try:
        rows = json.load(open(os.path.join(cfg.STATE_DIR, 'applications.json')))
        rows = rows if isinstance(rows, list) else rows.get('apps', [])
    except Exception:
        return None
    names = {re.split(r'\s*[(|,]', r.get('company') or '')[0].strip() for r in rows if r.get('status') in ('next_step', 'replied', 'waiting')}
    names = sorted(re.escape(n) for n in names if len(n) >= 4)
    return re.compile(r'\b(' + '|'.join(names) + r')\b') if names else None


def first_name(display):
    """'Juned Khatri | Engineer Turned Recruiter' -> 'Juned'; '' when it may be a company or a handle."""
    n = re.split(r'[|(,/]| - ', display or '')[0].strip()
    return n.split()[0] if re.fullmatch(r"[A-Z][a-z]{2,}( [A-Z][a-zA-Z.']*){1,2}", n) and not NOT_A_NAME.search(n) else ''


ROLE_LOOSE = re.compile(r"\b(?:hiring|looking for|looking to hire|seeking|need)\s+(?:an?\s+|our\s+(?:first\s+)?|\d+\s+|a\s+few\s+)?"
                        r"((?:(?:founding|first|junior|ai|ml|ai/ml|gen\s?ai|llm|agentic|full[- ]?stack|back[- ]?end|front[- ]?end|software|product|voice|"
                        r"python|react|node(?:\.js)?|next\.js|typescript|web|forward deployed)\s+){1,4}(?:engineer|developer|sde)s?)\b", re.I)


def find_role(text):
    """The role a hiring post names, or ''. judge.ROLE_IN_TEXT wants 'hiring' in lower case and the role Capitalised; posts on X
    are often the other way round ("Hiring a Founding AI Engineer", "hiring an ai engineer")."""
    m = judge.ROLE_IN_TEXT.search(text[:1500]) or ROLE_LOOSE.search(text[:1500])
    if not m:
        return ''
    role = re.sub(r'(?i)(engineer|developer|sde)s$', r'\1', m.group(1).strip())
    return ' '.join(w.upper() if w.lower() in ('ai', 'ml', 'ai/ml', 'llm', 'sde') else w[:1].upper() + w[1:] for w in role.split())


def _load(path, default):
    try:
        return json.load(open(path))
    except Exception:
        return default


def _save(path, obj):
    json.dump(obj, open(path + '.tmp', 'w'), indent=1, ensure_ascii=False)
    os.replace(path + '.tmp', path)


def target(lead, s):
    """-> (platform, handle) or (None, reason)."""
    text, src = lead.get('text') or '', lead.get('source')
    if src == 'linkedin_hiring_team':  # the job's poster; the job already passed every triage rule
        if judge.classify(lead.get('title', ''), text) == 'other' or not roles.title_ok(lead.get('title', ''), s):
            return None, 'role not in your stack / dashboard roles'
        return 'linkedin', lead['url']
    # Nov 19 tests in a real Chrome: Reddit Chat never finishes loading in a background tab (typing there could land in the
    # wrong conversation) and old.reddit compose shows a reCAPTCHA. dm_reddit() is kept for a future, verified path.
    if src not in ('linkedin', 'x'):
        return None, 'DMs run on LinkedIn and X only'
    if src == 'x' and not s.get('dm_x_enabled'):
        return None, 'X DMs are off'
    if src == 'x' and (lead.get('seen_at') or '') < time.strftime('%Y-%m-%d', time.localtime(time.time() - 7 * 86400)):
        return None, 'old post'
    if EMPLOYER and EMPLOYER.search(f"{text} {lead.get('author', '')} {lead.get('headline', '')}"):
        return None, 'your own employer'
    if JUNK.search(text):
        return None, 'junk / gig / marketplace'
    # Nov 18 preview: most "leads" were job seekers, library launches and news posts. A DM needs an explicit
    # hiring post that names a role in your stack, written by the company itself (not an agency).
    if FOR_HIRE.search(text[:300]) or not HIRING_POST.search(text[:1200]):
        return None, 'not a hiring post'
    if AGENCY.search(text):
        return None, 'staffing agency / hiring for a client'
    role = find_role(text)
    if not role:
        return None, 'no specific role named'
    if judge.classify(role, text) == 'other':
        return None, 'not your stack or not engineering'
    if not roles.title_ok(role, s):
        return None, 'role not selected on the dashboard'
    if src == 'linkedin':
        url = lead.get('url') or ''
        if '/in/' not in url:
            return None, 'company page or job board, not a person'
        if not (judge.OWNER_HEADLINE.search(lead.get('headline') or '') or PERSON_ASK.search(text)):
            return None, 'not clearly the hiring person'
        return 'linkedin', url.split('?')[0].rstrip('/') + '/'
    if src == 'x':
        m = re.match(r'https://(?:x|twitter)\.com/(\w{1,15})/status/', lead.get('url') or '')
        return ('x', f'https://x.com/{m.group(1)}') if m else (None, 'no X handle')
    user = (lead.get('author') or '').strip()
    if not user or user.lower() in ('[deleted]', 'automoderator'):
        return None, 'no reddit user'
    return 'reddit', user


def _who(dom, fresher):
    key = 'messages.dm_who_fresher' if fresher else 'messages.dm_who_experienced'
    tpl = candidate.get(key) or ("I'm a recent grad and already shipped {short_fact} as an intern." if fresher else
                                 "I'm a software engineer and built {short_fact}.")
    return tpl.format(short_fact=SHORT_FACT.get(dom) or 'production software', city=candidate.CITY)


def _gh():
    gh = (candidate.LINKS.get('github') or '').replace('https://', '').replace('http://', '').rstrip('/')
    return f' {gh}' if gh else ''


def message(lead, platform, s):
    text = lead.get('text') or ''
    if lead.get('source') == 'linkedin_hiring_team':
        dom = judge.classify(lead.get('title', ''), text)
        role = judge._clean_role(lead.get('title', '')) or 'engineering'
        first = (lead.get('author') or '').split()[0] if lead.get('author') else ''
        fresher = roles.treat_as(lead.get('level') or roles.job_level(lead.get('title', ''), text), s) == 'fresher'
        who = _who(dom, fresher)
        if (lead.get('why') or '').startswith('applied'):  # you already applied; the note asks them to look at it
            note = f"Hi {first}, I just applied to your {role} opening at {lead.get('company', '')}. {who} Would really appreciate a look at my application.{_gh()}"
        else:
            note = f"Hi {first}, saw your {role} opening at {lead.get('company', '')}. {who} Would love to be considered.{_gh()}"
        if len(note) > 300:
            note = note.replace(_gh(), '') if _gh() else note
        return note[:300]
    dom = judge.classify('', text)
    role = find_role(text)
    role = judge._clean_role(role) if role else 'engineers'
    art = '' if role == 'engineers' else ('an ' if role[:1].lower() in 'aeiou' else 'a ')
    first = (lead.get('author') or '').split()[0] if platform == 'linkedin' and lead.get('author') else ''
    fresher = roles.treat_as(roles.job_level('', text), s) == 'fresher'
    who = _who(dom, fresher)
    if platform == 'linkedin':
        note = f"Hi {first}, saw your post about hiring {art}{role}. {who} Would love to be considered, happy to share my resume.{_gh()}"
        if len(note) > 300:
            note = f"Hi {first}, saw your post about hiring {art}{role}. {who} Happy to share my resume."
        return note[:300]
    first = first_name(lead.get('author')) if platform == 'x' else ''
    where = judge.location_line(lead.get('match') or 'remote')
    links = ' | '.join(x.replace('https://', '').replace('www.', '').rstrip('/') for x in (candidate.LINKS.get('github'), candidate.LINKS.get('linkedin')) if x)
    return (f"Hi{' ' + first if first else ''}, saw your post about hiring {art}{role}. {who} {where}. "
            f"Would love to be considered, happy to share my resume." + (f"\n\n{links}" if links else ''))


# ---------------------------------------------------------------- LinkedIn
# The profile owner's name. Suggested people on the same page have their own "Invite X to connect" buttons, so every
# button is matched against this name.
OWNER_JS = r"""document.title.replace(/^\(\d+\+?\)\s*/, '').replace(/\s*\|\s*LinkedIn.*$/, '').trim()"""
LI_STATE_JS = r"""(() => { const m = document.querySelector('main') || document.body;
  const vis = [...m.querySelectorAll('a, button, div[role=button]')].filter(b => b.offsetParent);
  const a = b => b.getAttribute('aria-label') || ''; const who = OWNER;
  return {connect: vis.some(b => a(b) === `Invite ${who} to connect`), pending: vis.some(b => /^Pending/i.test(a(b)) && a(b).endsWith(` ${who}`)),
          name: who, top: (m.innerText || '').slice(0, 300)}; })()""".replace('OWNER', OWNER_JS)
LI_CONNECT_JS = r"""(async () => { const m = document.querySelector('main') || document.body; const w = t => new Promise(r => setTimeout(r, t));
  const who = OWNER; if (!who) return 'no-profile-name';
  const find = () => [...document.querySelectorAll('a, button, div[role=button]')].find(b => b.offsetParent && b.getAttribute('aria-label') === `Invite ${who} to connect`);
  let c = find();
  if (!c) { const more = [...m.querySelectorAll('button')].find(b => b.offsetParent && /^More( actions)?$/i.test(b.getAttribute('aria-label') || '')); if (more) { more.click(); await w(1200); c = find(); } }
  if (!c) return 'no-connect';
  c.click(); await w(2500);
  const add = [...document.querySelectorAll('button, a, [role=button], span')].find(b => b.offsetParent && (b.innerText || '').trim() === 'Add a note');
  if (!add) return 'no-add-note';
  (add.closest('button, a, [role=button]') || add).click(); await w(1500);
  const box = [...document.querySelectorAll('[role="textbox"], textarea')].find(t => t.offsetParent);
  if (!box) return 'no-note-box';
  box.focus(); document.execCommand('insertText', false, NOTE); await w(700);
  if ((box.innerText || box.value || '').trim().length < 20) return 'note-not-typed';
  const send = [...document.querySelectorAll('button')].find(b => b.offsetParent && (b.innerText || '').trim() === 'Send');
  if (!send || send.disabled) return 'send-disabled';
  if (DRY) { const x = [...document.querySelectorAll('button')].find(b => b.offsetParent && (b.innerText || '').trim() === 'Cancel'); if (x) x.click(); return 'dry-ok'; }
  send.click(); await w(3000);
  const t = document.body.innerText || '';
  if (/weekly invitation limit|reached the (weekly )?limit|too many invitations/i.test(t)) return 'limit';
  return 'sent'; })()""".replace('OWNER', OWNER_JS)


def dm_linkedin(browser, url, note, dry):
    browser.navigate(url)
    time.sleep(4)
    _guard(browser, 'linkedin')
    st = browser.js(LI_STATE_JS) or {}
    if st.get('pending'):
        return 'skipped', 'invitation already pending'
    r = browser.js(LI_CONNECT_JS.replace('NOTE', json.dumps(note)).replace('DRY', 'true' if dry else 'false'), timeout=90)
    if r == 'sent':
        # The open page keeps its old Connect button; "Pending" shows only after a reload. Without it, 20+ invites that
        # did go out were logged as failed (checked against LinkedIn's Sent list, Dec 3).
        try:
            browser.navigate(url)
            time.sleep(4)
            after = browser.js(LI_STATE_JS) or {}
        except Exception as e:
            return 'sent', f'Send clicked, not verified ({type(e).__name__})'  # counts toward the daily cap
        return ('sent', '') if after.get('pending') or not after.get('connect') else ('failed', 'clicked Send, still not pending after reload')
    if r == 'limit':
        return 'limit', 'LinkedIn invitation limit'
    if r == 'dry-ok':
        return 'skipped', 'dry run (note typed, not sent)'
    return 'skipped', str(r)


# ---------------------------------------------------------------- LinkedIn follow-up after they accept
ME = candidate.FULL
CONNECTIONS_JS = """(() => [...new Set([...document.querySelectorAll('main a[href*="/in/"]')].map(a => a.href.split('?')[0]))])()"""
LI_COMPOSE_JS = r"""(() => { const who = OWNER; const m = document.querySelector('main') || document.body;
  const a = [...m.querySelectorAll('a[href*="/messaging/compose"]')].find(x => x.offsetParent && (x.innerText || '').trim() === 'Message' && !(x.getAttribute('aria-label') || '').trim());
  return {first: /\u00b7\s*1st\b/.test((m.innerText || '').slice(0, 400)), href: a ? a.href.replace('&interop=msgOverlay', '') : '', name: who}; })()""".replace('OWNER', OWNER_JS)
LI_THREAD_JS = r"""(() => ({names: [...new Set([...document.querySelectorAll('.msg-s-message-group__name')].map(x => x.innerText.trim()))],
  bodies: [...document.querySelectorAll('.msg-s-event-listitem__body')].map(x => x.innerText.trim()), box: document.querySelectorAll('.msg-form__contenteditable').length}))()"""
LI_REPLY_JS = r"""(async () => { const w = t => new Promise(r => setTimeout(r, t)); const box = document.querySelector('.msg-form__contenteditable');
  if (!box) return 'no-box';
  if ((box.innerText || '').trim()) return 'draft-in-box';
  box.focus(); document.execCommand('insertText', false, MSG); await w(1000);
  if ((box.innerText || '').trim() !== MSG) return 'not-typed';
  const b = document.querySelector('button.msg-form__send-button');
  if (DRY) { const ready = !!b && !b.disabled; document.execCommand('selectAll'); document.execCommand('delete'); await w(500);
    return ready && !(box.innerText || '').trim() ? 'dry-ok' : 'dry-problem'; }
  if (!b || b.disabled) return 'send-disabled';
  b.click(); await w(4000); return 'clicked'; })()"""


def _same(a, b):
    n = lambda t: re.sub(r'\W+', '', t or '').lower()
    return bool(n(b)) and n(a).startswith(n(b)[:50])


def followup_text(rec):
    """rec = one entry of dm_sent.json. Built from the invitation note, so it names the same role."""
    note, author = rec.get('message') or '', rec.get('author') or ''
    first = re.match(r'Hi ([^\W\d_]+),', note)
    first = first.group(1) if first and not NOT_A_NAME.search(author) else ''
    m = re.search(r"(?:saw|applied to) your (.+?) opening at (.+?)\. (?=[A-Z])", note)
    m2 = re.search(r"saw your post about hiring (?:an? )?(.+?)\. (?=[A-Z])", note)
    role = f'{m.group(1)} role at {m.group(2).split(" | ")[0].rstrip(". ")}' if m else f'{m2.group(1)} role' if m2 and m2.group(1) != 'engineers' else 'role you posted about'
    hi = f'Thanks for connecting, {first}!' if first else 'Thanks for connecting!'
    if 'I just applied to your' in note:
        return (f"{hi} My application for the {role} is in. If it helps, I can send my resume here or walk you through "
                f"what I've built in a quick 15 min call.")
    return (f"{hi} Is the {role} still open? I'd love to be considered. I can send my resume here, or to an email if that's easier." if len(author) % 2 else
            f"{hi} I'm still keen on the {role}. Should I send my resume here, or is there an email you'd prefer?")


def accepted(browser, state):
    """People who accepted: your newest connections that are also automatic invitations with no follow-up yet."""
    norm = lambda u: u.split('?')[0].rstrip('/').split('/in/')[-1].lower()
    open_ = {norm(h): h for h, v in state.items() if v.get('platform') == 'linkedin' and v.get('status') == 'sent' and not v.get('followup')
             and not (v.get('reason') or '').startswith('manual') and v.get('message')}
    if not open_:
        return []
    browser.navigate('https://www.linkedin.com/mynetwork/invite-connect/connections/')
    time.sleep(5)
    _guard(browser, 'linkedin')
    return [open_[norm(u)] for u in browser.js(CONNECTIONS_JS) or [] if norm(u) in open_]


def dm_followup(browser, url, rec, msg, dry):
    browser.navigate(url)
    time.sleep(4)
    _guard(browser, 'linkedin')
    st = browser.js(LI_COMPOSE_JS) or {}
    if not st.get('first') or not st.get('href'):
        return 'skipped', 'not a 1st-degree connection or no Message button'
    browser.navigate(st['href'])
    time.sleep(6)
    _guard(browser, 'linkedin')
    th = browser.js(LI_THREAD_JS) or {}
    names, bodies = th.get('names') or [], th.get('bodies') or []
    if any(n != ME for n in names):
        return 'replied', 'they already wrote back; yours to answer'
    if len(bodies) != 1 or not _same(bodies[0], rec['message']):  # also proves this is the right person's chat
        return 'skipped', f'chat is not just the invitation note ({len(bodies)} messages)'
    r = browser.js(LI_REPLY_JS.replace('MSG', json.dumps(msg)).replace('DRY', 'true' if dry else 'false'))
    if r != 'clicked':
        return 'skipped', 'dry run (message typed, not sent)' if r == 'dry-ok' else str(r)
    after = (browser.js(LI_THREAD_JS) or {}).get('bodies') or []
    return ('sent', '') if any(_same(b, msg) for b in after[1:]) else ('failed', 'clicked Send, message not seen in the chat')


# ---------------------------------------------------------------- X
X_DEEP = """const deep = (root, sel, o = []) => { root.querySelectorAll(sel).forEach(e => o.push(e)); root.querySelectorAll('*').forEach(e => { if (e.shadowRoot) deep(e.shadowRoot, sel, o); }); return o; };"""
X_PROFILE_JS = r"""(() => ({dm: !!document.querySelector('[data-testid=sendDMFromProfile]'), bio: (document.querySelector('[data-testid=UserDescription]') || {}).innerText || '',
  loaded: !!document.querySelector('[data-testid=UserName]'), name: (document.querySelector('[data-testid=UserName]') || {}).innerText || ''}))()"""
X_CHAT_JS = "(() => { " + X_DEEP + r""" const links = deep(document, '[data-testid=dm-conversation-panel] a').map(a => a.href.toLowerCase().replace(/\/$/, ''));
  return {url: location.href, box: deep(document, '[data-testid=dm-composer-textarea]').length, who: links, msgs: deep(document, '[data-testid^=message-]').filter(e => !/^message-text-/.test(e.getAttribute('data-testid'))).length,
          texts: deep(document, '[data-testid^=message-text-]').map(e => e.innerText), panel: deep(document, '[data-testid=dm-conversation-panel]').map(e => e.innerText).join(' ').slice(0, 1500)}; })()"""
# X swaps in its Send button with an animation that never runs in a background tab; Enter sends (tested in a self-chat).
X_SEND_JS = "(async () => { " + X_DEEP + r""" const w = t => new Promise(r => setTimeout(r, t)); const box = deep(document, '[data-testid=dm-composer-textarea]')[0];
  if (!box || box.disabled) return 'no-box';
  if (box.value.trim()) return 'draft-in-box';
  const setv = v => { Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set.call(box, v); box.dispatchEvent(new Event('input', {bubbles: true, composed: true})); };
  box.focus(); setv(MSG); await w(1000);
  if (box.value !== MSG) return 'not-typed';
  if (DRY) { setv(''); await w(500); return box.value ? 'dry-problem' : 'dry-ok'; }
  box.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true, composed: true, cancelable: true}));
  await w(4000); return 'pressed'; })()"""
X_LIMIT = re.compile(r'(message|dm|daily|sending) limit|too many (messages|requests)|get verified to (send|message)|subscribe to premium to (send|message)|'
                     r'account is (temporarily )?(locked|limited|suspended)', re.I)


def dm_x(browser, url, msg, dry):
    browser.navigate(url)
    time.sleep(6)
    _guard(browser, 'x')
    p = browser.js(X_PROFILE_JS) or {}
    if not p.get('loaded'):
        return 'failed', 'profile did not load'
    about = f"{p.get('name', '')} {p.get('bio', '')}"
    if EMPLOYER and EMPLOYER.search(about):
        return 'skipped', 'your own employer'
    if AGENCY.search(about) or JUNK.search(about) or judge.AGGREGATOR_AUTHOR.search(p.get('name', '').split('\n')[0]):
        return 'skipped', 'agency or job board account'
    if not p.get('dm'):
        return 'skipped', 'DMs closed'
    browser.js("(() => { document.querySelector('[data-testid=sendDMFromProfile]').click(); return 1; })()")
    time.sleep(8)
    _guard(browser, 'x')
    c = browser.js(X_CHAT_JS) or {}
    if re.search(r'has a closed inbox', c.get('panel') or ''):
        return 'skipped', 'closed inbox'
    if c.get('box') and not c.get('msgs'):
        time.sleep(4)  # an old conversation can load after the message box; look again before writing
        c = browser.js(X_CHAT_JS) or {}
    if not c.get('box'):
        return 'skipped', 'chat did not open' + (' (X message limit)' if X_LIMIT.search(c.get('panel') or '') else '')
    if url.lower() not in (c.get('who') or []):
        return 'skipped', 'chat header is not this person'
    if c.get('msgs') or c.get('texts'):
        return 'skipped', 'already have a chat with them'
    r = browser.js(X_SEND_JS.replace('MSG', json.dumps(msg)).replace('DRY', 'true' if dry else 'false'))
    if r != 'pressed':
        return 'skipped', 'dry run (message typed, not sent)' if r == 'dry-ok' else str(r)
    c = browser.js(X_CHAT_JS) or {}
    if X_LIMIT.search(c.get('panel') or ''):
        return 'limit', 'X message limit'
    return ('sent', '') if any(_same(t, msg) for t in c.get('texts') or []) else ('failed', 'pressed Enter, message not seen in the chat')


# ---------------------------------------------------------------- Reddit Chat
RD_JS = r"""(async () => { const w = t => new Promise(r => setTimeout(r, t));
  const deep = (root, sel, out = []) => { root.querySelectorAll(sel).forEach(e => out.push(e)); root.querySelectorAll('*').forEach(e => { if (e.shadowRoot) deep(e.shadowRoot, sel, out); }); return out; };
  await w(1500);
  const box = deep(document, 'textarea').find(t => t.getBoundingClientRect().width > 0 && /message/i.test(t.getAttribute('placeholder') || t.getAttribute('aria-label') || ''));
  if (!box) return 'no-box';
  const header = deep(document, 'h1, h2, header, [slot=title], a').map(e => (e.innerText || e.textContent || '')).join(' ');
  if (!header.toLowerCase().includes(USER.toLowerCase())) return 'wrong-chat';
  const setv = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set;
  box.focus(); setv.call(box, MSG); box.dispatchEvent(new Event('input', {bubbles: true, composed: true})); await w(800);
  if (DRY) { setv.call(box, ''); box.dispatchEvent(new Event('input', {bubbles: true, composed: true})); return 'dry-ok'; }
  const send = deep(document, 'button').find(b => b.getBoundingClientRect().width > 0 && /^Send message$/i.test(b.getAttribute('aria-label') || b.innerText || ''));
  if (!send) return 'no-send';
  send.click(); await w(2500);
  return (box.value || '').trim() ? 'not-sent' : 'sent'; })()"""


def dm_reddit(browser, user, msg, dry):
    browser.navigate(f'https://www.reddit.com/chat/user/{user}')
    time.sleep(5)
    _guard(browser, 'reddit')
    r = browser.js(RD_JS.replace('USER', json.dumps(user)).replace('MSG', json.dumps(msg)).replace('DRY', 'true' if dry else 'false'), timeout=60)
    if r == 'sent':
        return 'sent', ''
    if r == 'dry-ok':
        return 'skipped', 'dry run (message typed, not sent)'
    return 'skipped', str(r)


def log_csv(lead, platform, handle, msg):
    row = [time.strftime('%Y-%m-%d'), lead.get('author', '')[:60] or handle, 'hiring post (no email): DM', lead.get('match', ''),
           handle if platform in ('linkedin', 'x') else f'https://www.reddit.com/user/{handle}', '', 'DM_SENT',
           f'{platform} DM (dm_outreach.py, automatic): {msg[:120]} | post: {lead.get("url", "")}']
    with open(APPLIED, 'a', newline='', encoding='utf-8') as f:
        csv.writer(f).writerow(row)


def run_followups(b, s, state, today, dry, limit):
    """-> number sent. Writes each result to the person's own record, so nobody is followed up twice."""
    done = sum(1 for v in state.values() if (v.get('followup') or {}).get('status') == 'sent' and v['followup'].get('at', '').startswith(today))
    n = 0
    for handle in accepted(b, state):
        if n >= limit or (not dry and done + n >= s['dm_daily_cap']):
            break
        rec = state[handle]
        msg = followup_text(rec)
        try:
            st, why = dm_followup(b, handle, rec, msg, dry)
        except Checkpoint:
            raise
        except Exception as e:
            st, why = 'failed', f'{type(e).__name__}: {e}'[:150]
        print('linkedin follow-up', handle, '->', st, why, flush=True)
        if not dry:
            rec['followup'] = dict(status=st, reason=why, at=time.strftime('%Y-%m-%d %H:%M'), message=msg)
            _save(SENT, state)
        n += st == 'sent'
        time.sleep(10)
    return n


def main(max_dm=10, dry=False):
    from mcp_browser import Browser
    s = cfg.load()
    if not dry:
        candidate.require_real()
    if not s.get('dm_enabled') and not dry:
        judge.record_run('dm', {}, 0, status='disabled')
        return 0
    cap = dict(linkedin=s['dm_daily_cap'], reddit=s['dm_daily_cap'], x=s['dm_x_daily_cap'])
    daytime = dry or time.localtime().tm_hour in DM_HOURS
    sent_state = _load(SENT, {})
    today = time.strftime('%Y-%m-%d')
    done_today = {p: sum(1 for v in sent_state.values() if v.get('platform') == p and v.get('status') == 'sent' and v.get('at', '').startswith(today))
                  for p in cap}
    # job posters first (real hiring people), then hiring posts with no email
    leads = _load(judge.DM_LEADS, []) + _load(LEADS, [])
    todo, counts = [], dict(posts=len(leads), seen_before=0, location=0, candidates=0)
    talking = in_conversation()
    for lead in leads:
        platform, handle = target(lead, s)
        if not platform:
            continue
        if talking and talking.search(f"{lead.get('company', '')} {lead.get('author', '')} {lead.get('headline', '')} {(lead.get('text') or '')[:600]}"):
            counts['seen_before'] += 1
            continue
        if handle in sent_state or any(h == handle for _, h, _ in todo):
            counts['seen_before'] += 1
            continue
        if platform == 'x' and not daytime:
            continue  # stays a lead; the next daytime run sends it
        todo.append((platform, handle, lead))
    counts['candidates'] = len(todo)
    t0, n, status, err = time.time(), 0, 'ok', ''
    stopped = set()
    try:
        follow = s.get('dm_followup') and daytime
        if todo or follow:
            with Browser() as b:
                if follow:
                    try:
                        n += run_followups(b, s, sent_state, today, dry, max_dm)
                    except Checkpoint as e:
                        stopped.add('linkedin')
                        status, err = 'checkpoint', str(e)
                for platform, handle, lead in todo:
                    if n >= max_dm:
                        break
                    if platform in stopped or (not dry and done_today[platform] >= cap[platform]):
                        continue
                    msg = message(lead, platform, s)
                    if re.search('[\u2014\u2013\u00b7]', msg):
                        msg = re.sub('[\u2014\u2013\u00b7]', ',', msg)
                    try:
                        st, why = dict(linkedin=dm_linkedin, x=dm_x, reddit=dm_reddit)[platform](b, handle, msg, dry)
                    except Checkpoint as e:
                        stopped.add(platform)
                        status, err = 'checkpoint', str(e)
                        continue
                    except Exception as e:
                        st, why = 'failed', f'{type(e).__name__}: {e}'[:150]
                    if st == 'limit':
                        stopped.add(platform)
                        err = f'{platform}: {why}'
                        continue
                    if not dry or st == 'sent':
                        sent_state[handle] = dict(platform=platform, status=st, reason=why, at=time.strftime('%Y-%m-%d %H:%M'),
                                                  author=lead.get('author', ''), post=lead.get('url', ''), message=msg)
                    if st == 'sent':
                        n += 1
                        done_today[platform] += 1
                        log_csv(lead, platform, handle, msg)
                    print(platform, handle, '->', st, why)
                    _save(SENT, sent_state)
                    time.sleep(8)
    except Exception as e:
        status, err = 'error', f'{type(e).__name__}: {e}'
    finally:
        _save(SENT, sent_state)
    judge.record_run('dm', counts, n, status=status, error=err, auto_sent=n, seconds=time.time() - t0)
    return n


if __name__ == '__main__':
    from mcp_browser import run_and_exit
    mx = int(sys.argv[sys.argv.index('--max') + 1]) if '--max' in sys.argv else 10
    run_and_exit(lambda: print('sent', main(mx, dry='--dry-run' in sys.argv)))
