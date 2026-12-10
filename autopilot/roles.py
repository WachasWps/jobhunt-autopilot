#!/usr/bin/env python3
"""Role targeting and the fresher / experienced switch (dashboard Settings -> "Apply as" and "Roles").

apply_as   'experienced' | 'fresher' | 'both'
           experienced: normal jobs, answers use experience.years_total from profile.json.
           fresher:     entry-level / fresher / new-grad / trainee jobs only. Forms get your full-time months since
                        graduating (experience.fulltime_since), cold emails lead with fresher.intro and attach
                        the fresher resume.
           both:        each job is handled by its own level (a fresher job gets the fresher treatment).
roles      which of ROLES to target. Searches use their keywords; a job title must match an enabled role.
"""
import re

ROLES = {
    'ai': dict(label='AI / GenAI / LLM engineer',
               queries=['AI engineer', 'generative AI engineer', 'LLM engineer', 'AI agent developer'],
               title=r'\bai\b|artificial intelligence|genai|gen ai|generative|\bllm|agent|nlp|prompt'),
    'ml': dict(label='ML engineer / data science',
               queries=['machine learning engineer', 'data scientist'],
               title=r'machine learning|\bml\b|data scien|computer vision|deep learning'),
    'fullstack': dict(label='Full stack',
                      queries=['full stack developer', 'full stack engineer', 'MERN stack developer'],
                      title=r'full[- ]?stack|\bmern\b'),
    'backend': dict(label='Backend / Python / Node',
                    queries=['backend developer', 'backend engineer', 'python developer', 'node.js developer', 'django developer'],
                    title=r'back[- ]?end|\bnode|python|django|fastapi|\bapi\b'),
    'frontend': dict(label='Frontend / React',
                     queries=['react developer', 'frontend developer', 'next.js developer'],
                     title=r'front[- ]?end|react(?! native)|next\.?js|\bui developer|web developer'),
    'sde': dict(label='Software engineer / SDE',
                queries=['software engineer', 'software developer', 'SDE', 'associate software engineer'],
                title=r'software (engineer|developer|development)|\bsde\b|programmer|application developer|\bswe\b|'
                      r'(software|it|ai|ml|data|web|cloud|developer|programmer)\W+(engineer(ing)?\W+)?(trainee|graduate)|trainee\W+(software|developer|programmer)|'
                      r'fresher\W+(software|developer|engineer)'),  # plain "Graduate Engineer Trainee" matched factory GET roles
    'founding': dict(label='Founding engineer', queries=['founding engineer'], title=r'founding'),
}
ROLE_OPTIONS = [(k, v['label']) for k, v in ROLES.items()]
APPLY_AS_OPTIONS = [('experienced', 'Experienced'), ('fresher', 'Fresher / new grad'), ('both', 'Both')]

# A job meant for freshers / new grads. (Internships are filtered out separately.)
FRESHER_JOB = re.compile(r'\bfreshers?\b|new grad|graduate (engineer )?trainee|\btrainee\b|entry[- ]level|\bjunior\b|\bjr\.?\b|'
                         r'campus|\b202[56] (batch|pass ?outs?|graduates?)\b|\b0\s*[-\u2013to]+\s*[12]\s*(yrs?|years)\b|\b0\+?\s*(yrs?|years)\b|'
                         r'associate software|sde[- ]?(1|i)\b|software engineer (1|i)\b|early career', re.I)
INTERNSHIP = re.compile(r'\bintern(ship)?\b', re.I)
def fulltime_months(today=None):
    import candidate
    return candidate.fulltime_months(today)


def enabled(s):
    keys = [k for k in (s.get('roles') or []) if k in ROLES]
    return keys or list(ROLES)


FRESHER_QUERIES = ['fresher software engineer', 'software engineer trainee', '2026 graduate software engineer', 'entry level software developer']


def queries(s):
    """[(keyword, searched_as)] for job searches. searched_as 'fresher' runs with LinkedIn's Entry-level filter
    (f_E=2); 'any' is unfiltered (it already contains entry-level jobs, so 'both' doesn't search twice)."""
    mode = s.get('apply_as', 'both')
    role_qs = [q for k in enabled(s) for q in ROLES[k]['queries']]
    out = [(q, 'fresher' if mode == 'fresher' else 'any') for q in role_qs]
    if mode in ('fresher', 'both'):
        out += [(q, 'fresher') for q in FRESHER_QUERIES]
    return out


def li_filter(searched_as):
    """Extra LinkedIn search params for a query."""
    return '&f_E=2' if searched_as == 'fresher' else ''


def role_of(title):
    return [k for k, v in ROLES.items() if re.search(v['title'], title or '', re.I)]


def title_ok(title, s):
    """The title names one of the enabled roles."""
    on = set(enabled(s))
    return bool(on & set(role_of(title)))


def job_level(title='', text='', li_level='', searched_as=''):
    """'fresher' if the job itself is entry-level / for freshers, else 'experienced'."""
    if searched_as == 'fresher' or re.search(r'entry level|internship', li_level or '', re.I):
        return 'fresher'
    return 'fresher' if FRESHER_JOB.search(f'{title}\n{(text or "")[:2500]}') else 'experienced'


def treat_as(level, s):
    """How to present you for a job of this level under the current setting, or '' to skip the job."""
    mode = s.get('apply_as', 'both')
    if mode == 'both':
        return level
    if mode == 'fresher':
        return 'fresher' if level == 'fresher' else ''
    return 'experienced'  # experienced mode applies to everything that passes the other filters
