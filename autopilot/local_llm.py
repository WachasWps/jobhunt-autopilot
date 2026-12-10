#!/usr/bin/env python3
"""Thin client for the local model (llama-server, OpenAI-compatible), fully offline, zero Bedrock cost.

  python3 autopilot/local_llm.py start          # starts llama-server in the background if not running
  python3 autopilot/local_llm.py stop            # stops it (frees RAM/battery)
  python3 autopilot/local_llm.py status          # running? model loaded?
  python3 autopilot/local_llm.py chat "prompt"    # one-off chat, rules system prompt applied

Optional. Only used when the dashboard "writer" setting is "local_model"; the default template writer needs no model.
Model: any GGUF served by llama.cpp's llama-server. Set AUTOPILOT_MODEL to the .gguf path (default below).
Tested with Qwen3.5-9B Q4_K_M (~5.7 GB): kept the no-dash / casual-voice / credit-split rules and refused a
fabrication trap. Treat its output as a first draft that needs a review pass, not a final send.
"""
import json, os, re, subprocess, sys, time, urllib.error, urllib.request

MODEL_PATH = os.path.expanduser(os.environ.get('AUTOPILOT_MODEL', '~/models/qwen3.5-9b/Qwen3.5-9B-Q4_K_M.gguf'))
PID_FILE = os.path.join(os.path.dirname(MODEL_PATH), 'server.pid')
LOG_FILE = os.path.join(os.path.dirname(MODEL_PATH), 'server.log')
PORT = int(os.environ.get('AUTOPILOT_LLM_PORT', 18080))  # not 8080: Docker Desktop often takes it and the model silently fails to bind
BASE = f'http://127.0.0.1:{PORT}/v1'

def _system_prompt():
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import candidate
    extra = candidate.get('llm_rules', '')
    return f"""You write short, honest, casual text for {candidate.FULL or 'the candidate'}'s job hunt. Hard rules:
- Never use em-dashes, en-dashes or middle dots. Use commas, periods, hyphens, or "|".
- Never invent a claim, metric or company name. Only use facts given to you in the prompt.
- Credit split: say exactly which part the candidate built, never "built X end to end" unless the facts say so.
- For anything written as the candidate (emails, form answers): short, plain, a little imperfect. No bullet
  lists, no "two reasons:" framing, no neat aphorisms. It should read like a person typed it fast.
- If you are not given a fact, say you don't know rather than guessing a number or name.
{extra}"""


RULES_SYSTEM_PROMPT = None  # built lazily from profile.json


def _running():
    try:
        with urllib.request.urlopen(f'{BASE}/models', timeout=2) as r:
            return json.load(r)
    except Exception:
        return None


MIN_FREE_PCT = 30  # don't load ~6 GB of model into a Mac that is already swapping


def free_memory_pct():
    try:
        out = subprocess.run(['memory_pressure', '-Q'], capture_output=True, text=True, timeout=10).stdout
        return int(re.search(r'free percentage:\s*(\d+)', out).group(1))
    except Exception:
        return 100


def start():
    if _running():
        return
    if not os.path.exists(MODEL_PATH):
        raise RuntimeError(f'model not found at {MODEL_PATH}')
    free = free_memory_pct()
    if free < MIN_FREE_PCT:
        raise RuntimeError(f'skipped: only {free}% memory free (needs {MIN_FREE_PCT}%), the Mac is busy; will retry next run')
    log = open(LOG_FILE, 'w')  # fresh each start so it can't grow forever
    # Memory (Nov 12: the Mac was swapping 14 GB and crashing): our prompts are ~1.5k tokens, so a 6k context,
    # one slot and no RAM prompt cache. The old flags (-c 32768, auto = 4 slots, default 8 GB --cache-ram)
    # let llama-server grow far past the ~5.5 GB of weights.
    p = subprocess.Popen(['llama-server', '-m', MODEL_PATH, '--jinja', '-c', '6144', '-np', '1', '--cache-ram', '0',
                          '-ngl', '99', '--port', str(PORT), '--host', '127.0.0.1'],
                          stdout=log, stderr=log, start_new_session=True)
    open(PID_FILE, 'w').write(str(p.pid))
    for _ in range(90):
        if p.poll() is not None:
            raise RuntimeError(f'local model server exited at start (code {p.returncode}); last log: ' + open(LOG_FILE).read()[-300:].replace(chr(10), ' '))
        if _running():
            return
        time.sleep(2)
    raise RuntimeError(f'local model did not start in 180s (port {PORT} busy or out of memory), see {LOG_FILE}')


def stop():
    if os.path.exists(PID_FILE):
        pid = int(open(PID_FILE).read().strip())
        try:
            os.kill(pid, 15)
        except ProcessLookupError:
            pass
        os.remove(PID_FILE)
    # no pid file: we didn't start it, so leave any llama-server you run yourself alone


def status():
    m = _running()
    print('running, model: ' + (m['data'][0]['id'] if m and m.get('data') else '?') if m else 'not running')


def chat(prompt, system=None, max_tokens=700, temperature=0.7, json_schema=None):
    system = system or _system_prompt()
    """One call, thinking disabled for speed. Returns the text (or parsed JSON if json_schema given)."""
    if not _running():
        raise RuntimeError('local model server is not running')
    body = dict(model='local', messages=[dict(role='system', content=system), dict(role='user', content=prompt)],
                max_tokens=max_tokens, temperature=temperature,
                chat_template_kwargs=dict(enable_thinking=False))
    if json_schema:
        body['response_format'] = dict(type='json_schema', json_schema=dict(name='out', schema=json_schema, strict=True))
    req = urllib.request.Request(f'{BASE}/chat/completions', data=json.dumps(body).encode(),
                                  headers={'Content-Type': 'application/json'}, method='POST')
    with urllib.request.urlopen(req, timeout=180) as r:
        data = json.load(r)
    text = data['choices'][0]['message']['content']
    return json.loads(text) if json_schema else text


if __name__ == '__main__':
    a = sys.argv[1:]
    if not a:
        sys.exit(__doc__)
    if a[0] == 'start':
        start()
    elif a[0] == 'stop':
        stop()
    elif a[0] == 'status':
        status()
    elif a[0] == 'chat':
        print(chat(a[1]))
    else:
        sys.exit(__doc__)
