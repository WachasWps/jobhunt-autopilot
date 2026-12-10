import re

import candidate
import judge
import settings as cfg

S = dict(cfg.DEFAULTS, locations=['remote'], any_location=False, apply_as='both', roles=list(cfg.DEFAULTS['roles']))


def test_judge_selftest_passes():
    assert judge.selftest()


def test_location_remote_and_home_city():
    assert judge.location_match('We are hiring a backend engineer, fully remote, India.', S) == 'remote'
    assert judge.location_match('On-site in Pune, Maharashtra.', dict(S, locations=['remote', 'pune'])) == 'pune'
    assert judge.location_match('On-site in Pune, Maharashtra.', S) == ''
    assert judge.location_match('Remote (US only), EST hours', S) == ''


def test_classify_uses_profile_domains():
    assert judge.classify('GenAI Engineer', '') == 'ai'
    assert judge.classify('Backend Engineer', '') == 'web'
    assert judge.classify('Senior Java Developer', '') == 'other'      # not_my_stack
    assert judge.classify('Lending Manager', 'we need engineers') == 'other'


def _post(text, title='Backend Engineer', company='Acme'):
    return dict(text=text, title=title, company=company, email='jobs@acme.dev', match='remote', url='https://acme.dev/jobs/1')


def test_template_email_uses_only_profile_facts():
    d, why = judge.draft_template(_post('We are hiring a backend engineer, remote. 1-3 years. Node and Postgres.'), 'hn', S)
    assert d, why
    body = d['body']
    assert candidate.domain('web')['facts'] in body
    assert candidate.get('messages.cta') in body
    assert body.rstrip().endswith(candidate.signature().split('\n')[-1])
    assert d['subject'] == d['subject'].lower()
    assert not re.search('[\u2014\u2013\u00b7]', body)


def test_fresher_email_uses_fresher_intro():
    d, _ = judge.draft_template(_post('Hiring a junior backend engineer, freshers welcome, remote India.', title='Junior Backend Engineer'), 'hn', S)
    assert candidate.get('fresher.intro') in d['body']
    assert candidate.get('current_job.line') not in d['body']
    assert d['attach'] == candidate.resume('fresher')


def test_not_my_stack_gets_no_draft():
    d, why = judge.draft_template(_post('We need a Java developer, remote.', title='Java Developer'), 'hn', S)
    assert d is None and why['domain'] == 'other'


def test_senior_and_unpaid_are_rejected():
    assert judge._rule_verdict(dict(text='Senior engineer, 7+ years, remote India'), S) == 'senior'
    assert judge._rule_verdict(dict(text='Founding engineer, remote India, equity-only until we raise'), S) == 'unpaid'
