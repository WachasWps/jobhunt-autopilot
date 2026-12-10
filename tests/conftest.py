import os, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Tests always run on the fictional example profile and a throwaway data folder, never on your real files.
os.environ['AUTOPILOT_PROFILE'] = os.path.join(ROOT, 'profile.example.json')
os.environ['AUTOPILOT_DATA'] = tempfile.mkdtemp(prefix='autopilot-test-')
sys.path.insert(0, os.path.join(ROOT, 'autopilot'))
