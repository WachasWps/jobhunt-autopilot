#!/usr/bin/env python3
"""Pull top-level comments from the current HN "Who is hiring?" thread. Plain HTTP, no login, no browser,
zero model cost. This is the only lead source that's safely automatable unattended right now: LinkedIn,
X and Reddit need a logged-in session and risk flags if scripted without a human driving them, so they
stay a browser-mcp + Claude-session task, not part of the background job.

  python3 autopilot/fetch_hn.py                  # auto-finds this month's thread
  python3 autopilot/fetch_hn.py --thread-id 123   # a specific thread
Prints JSON: a list of {author, created, text, url}. Caches the thread id in fetch_hn.cache.json
(next to this file) so repeated runs do not re-search Algolia.
"""
import html, json, os, re, sys, time, urllib.request

CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fetch_hn.cache.json')


def get(url):
    with urllib.request.urlopen(url, timeout=20) as r:
        return json.load(r)


def find_thread_id():
    cache = json.load(open(CACHE)) if os.path.exists(CACHE) else {}
    month_key = time.strftime('%Y-%m')
    if cache.get('month') == month_key:
        return cache['thread_id']
    d = get('https://hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring&query=Who%20is%20hiring&hitsPerPage=5')
    hit = next((h for h in d['hits'] if 'hiring' in h['title'].lower() and 'who' in h['title'].lower()), d['hits'][0])
    tid = hit['objectID']
    json.dump(dict(month=month_key, thread_id=tid, title=hit['title']), open(CACHE, 'w'))
    return tid


def fetch(thread_id=None):
    tid = thread_id or find_thread_id()
    d = get(f'https://hn.algolia.com/api/v1/items/{tid}')
    out = []
    for c in d.get('children', []):
        if not c or not c.get('text') or c.get('author') == 'AutoModerator':
            continue
        text = re.sub('<[^<]+?>', '\n', c['text'])
        text = html.unescape(text)
        out.append(dict(author=c['author'], created=c.get('created_at', ''), text=text.strip(),
                         url=f'https://news.ycombinator.com/item?id={c["id"]}'))
    return out


if __name__ == '__main__':
    tid = None
    if '--thread-id' in sys.argv:
        tid = sys.argv[sys.argv.index('--thread-id') + 1]
    posts = fetch(tid)
    print(json.dumps(posts, indent=1))
    print(f'{len(posts)} comments', file=sys.stderr)
