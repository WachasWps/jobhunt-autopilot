import candidate
import easy_apply as ea

JOB = dict(where='India', label='Remote (India)', as_='experienced', salary=None)


def ask(label, kind='text', options=None, **job):
    return ea.answer(dict(label=label, kind=kind, options=options or []), dict(JOB, **job))


def test_identity_comes_from_profile():
    assert ask('First name') == candidate.FIRST
    assert ask('Last name') == candidate.LAST
    assert ask('Email address') == candidate.EMAIL
    assert ask('Mobile phone number') == candidate.PHONE
    assert ask('LinkedIn Profile') == candidate.LINKS['linkedin']
    assert ask('Current city') == candidate.CITY


def test_notice_and_salary():
    assert ask('Notice period (in days)') == str(candidate.get('availability.notice_days'))
    assert ask('Expected CTC (annual, INR)') == str(candidate.get('compensation.expected_default'))
    assert ea.expected_for(dict(salary=(2_000_000, 3_000_000))) == 2_000_000   # never ask below what they pay
    assert ea.expected_for(dict(salary=(600_000, 1_300_000))) == 1_300_000


def test_salary_band_dropdown():
    opts = ['5-8 Lakh', '8-12 Lakh', '12-15 Lakh']
    assert ask('Expected CTC', kind='select', options=opts) in ('8-12 Lakh', '12-15 Lakh')


def test_unknown_skill_is_zero_years_never_inflated():
    assert ask('How many years of experience do you have with Kubernetes?', kind='number') == '0'
    assert ask('How many years of experience do you have with Python?', kind='number') == '2'


def test_relocation_and_sponsorship():
    assert ask('Are you willing to relocate to Chennai?', kind='radio', options=['Yes', 'No']) == 'No'
    assert ask('Will you now or in the future require sponsorship?', kind='radio', options=['Yes', 'No']) == 'No'
    assert ask('Are you legally authorized to work in the United States?', kind='radio', options=['Yes', 'No']) == 'No'
    assert ask('Are you legally authorized to work in India?', kind='radio', options=['Yes', 'No']) == 'Yes'


def test_no_rule_means_no_answer():
    assert ask('What is your favourite colour?') is None


def test_title_years_filter():
    s = dict(roles=['backend', 'fullstack', 'sde', 'ai'], apply_as='both')
    assert ea.keep(dict(title='AI/ML Engineer (7+ Yrs)'), s) == 'senior title'
    assert ea.keep(dict(title='Backend Engineer'), s) == ''
