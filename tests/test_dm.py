import candidate
import dm_outreach as dm
import settings as cfg

S = dict(cfg.DEFAULTS, apply_as='both')


def lead(**kw):
    base = dict(source='linkedin_hiring_team', author='Priya Sharma', url='https://www.linkedin.com/in/x/', company='Acme',
                title='Backend Engineer', level='', text='Node, Postgres, APIs', why='no email found')
    return dict(base, **kw)


def test_poster_note_fits_linkedin_limit_and_uses_profile():
    note = dm.message(lead(), 'linkedin', S)
    assert len(note) <= 300
    assert note.startswith('Hi Priya, saw your Backend Engineer opening at Acme.')
    assert candidate.domain('web')['short_fact'] in note


def test_applied_note_and_its_followup():
    note = dm.message(lead(why='applied via Easy Apply'), 'linkedin', S)
    assert 'I just applied to your Backend Engineer opening at Acme.' in note
    fu = dm.followup_text(dict(message=note, author='Priya Sharma'))
    assert fu.startswith('Thanks for connecting, Priya!') and 'Backend Engineer role at Acme' in fu


def test_never_dms_own_employer():
    post = dict(source='linkedin', url='https://www.linkedin.com/in/y/', author='Sam', headline='Founder',
                text="We're hiring a Backend Engineer at Northwind. DM me.")
    assert dm.target(post, S) == (None, 'your own employer')
