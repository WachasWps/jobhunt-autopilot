import os, re, subprocess

import pytest

import candidate

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_example_profile_cannot_send():
    assert candidate.P['_is_example']
    with pytest.raises(candidate.ExampleProfile):
        candidate.require_real()


def test_example_profile_is_valid():
    assert candidate.check() == []


def test_safe_defaults():
    import settings as cfg
    d = cfg.DEFAULTS
    assert d['auto_send'] is False and d['easy_apply'] is False and d['dm_enabled'] is False and d['dm_x_enabled'] is False


def tracked_files():
    try:
        out = subprocess.run(['git', 'ls-files'], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    except Exception:
        out = []
    return [f for f in out if os.path.isfile(os.path.join(ROOT, f))]


@pytest.mark.skipif(not tracked_files(), reason='not a git checkout')
def test_no_em_dashes_in_tracked_text():
    bad = []
    for f in tracked_files():
        if f.endswith(('.png', '.jpg', '.gif', '.pdf', '.ico')):
            continue
        text = open(os.path.join(ROOT, f), encoding='utf-8', errors='ignore').read()
        if re.search('[\u2014\u2013]', text):
            bad.append(f)
    assert not bad, f'em/en dashes in {bad}'


@pytest.mark.skipif(not tracked_files(), reason='not a git checkout')
def test_personal_files_are_not_tracked():
    files = tracked_files()
    assert 'profile.json' not in files
    assert not [f for f in files if f.startswith(('data/', 'autopilot/state/'))]
    assert not [f for f in files if f.startswith('resumes/') and f != 'resumes/README.md']
