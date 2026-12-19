"""Read-only acceptance crawl: python _blog/verify.py BASE_URL (requires lxml)."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import struct
import sys
import tomllib
from urllib.parse import urljoin, urlsplit
from urllib.request import urlopen
from xml.etree import ElementTree as ET

from lxml import html

ROOT = Path(__file__).resolve().parent
HOST = 'https://llm.degismez.com'
CHAPTERS = '05 07 08 09 10 11 12 13 14 15'.split()
STORES = {'en': '', 'de': '-German', 'tr': '-Turkish', 'el': '-Greek', 'es': '-Spanish',
          'fr': '-French', 'ru': '-Russian', 'pt-br': '-Brazilian-Portuguese'}
AMAZON = ['https://www.amazon.de/dp/B0HW825SGR', 'https://www.amazon.de/dp/B0HW7W59NT']
RELEASES = {k: f'https://github.com/FirstLLM/code/tree/main/releases/{k}/' for k in ('es', 'fr', 'pt-br')}
AUTHOR = 'Hasan Degismez'


def require(condition, *details):
    if not condition:
        raise SystemExit(' '.join(map(str, details)))


def read_page(route):
    try:
        with urlopen(BASE + route, timeout=15) as response:
            require(response.status == 200 and response.url == BASE + route, route, 'redirect:', response.url)
            data = response.read(8_000_001)
    except OSError as exc:
        raise SystemExit(f'{route}: {exc}') from exc
    require(0 < len(data) <= 8_000_000, route, 'invalid size')
    return data


def local_file(route):
    return ROOT.parent / route.lstrip('/') / 'index.html' if route.endswith('/') else ROOT.parent / route[1:]


def sources(key):
    folder = ROOT / key
    ui = tomllib.loads((folder / 'site.toml').read_text(encoding='utf-8'))
    posts = {}
    for number in CHAPTERS:
        header = (folder / f'ch{number}.md').read_text(encoding='utf-8').split('+++', 2)[1]
        post = tomllib.loads(header)
        post['route'] = f'/{key}/{post["slug"]}/'
        posts[number] = post
    return ui, posts


def text(node):
    return node.text_content().strip()


def tag(key):
    return 'pt-BR' if key == 'pt-br' else key


def store(key):
    return 'https://leanpub.com/FirstLLM' + STORES[key]


def check_root(doc, editions):
    expected = [store(k) for k in STORES] + [store('en'), *AMAZON, *AMAZON,
                'https://github.com/FirstLLM/code', 'https://www.linkedin.com/in/hasandz/', 'https://x.com/hasandz']
    for link in RELEASES.values():
        expected.extend([link, link + 'colab-2026-12-18/'])
    actual = doc.xpath('//a[starts-with(@href,"https:")]/@href')
    require(Counter(actual) == Counter(expected), '/', 'external destinations changed', Counter(expected)-Counter(actual), Counter(actual)-Counter(expected))
    cards = doc.xpath('//*[@id="translations"]//*[contains(@class,"translation-card")]')
    require(len(cards) == 8, '/', 'edition cards')
    for key, (ui, _) in editions.items():
        matches = [c for c in cards if f'/{key}/' in c.xpath('.//a/@href')]
        require(len(matches) == 1, '/', key, 'card')
        card = matches[0]
        links = card.xpath('.//a')
        require(card.xpath('.//img/@src') == [f'assets/covers/{key}-cover.jpg'] and
                text(card.find('.//h3')) == ui['book'] and store(key) in card.xpath('.//a/@href') and
                links[-1].get('lang') == links[-1].get('hreflang') == tag(key) and
                links[-1].get('href') == f'/{key}/', '/', key, 'incorrect edition pairing')


def check_meta(doc, route, title, summary, key, number, editions):
    url = HOST + route
    image = HOST + f'/assets/blog/ch{number or "08"}.png'
    require(doc.get('lang') == tag(key) and doc.xpath('//h1/text()') == [title] and
            doc.xpath('//title/text()') == [title + ' · FirstLLM'] and
            doc.xpath('//link[@rel="canonical"]/@href') == [url] and
            doc.xpath('//link[@type="application/atom+xml"]/@href') == [HOST + f'/{key}/feed.xml'], route, 'head or H1')
    metadata = {m.get('property') or m.get('name'): m.get('content') for m in doc.xpath('//meta')}
    expected = {'description': summary, 'og:type': 'article' if number else 'website', 'og:url': url,
                'twitter:card': 'summary_large_image'}
    for prefix in ('og:', 'twitter:'):
        expected.update({prefix+'title': title, prefix+'description': summary, prefix+'image': image})
    for name, value in expected.items():
        require(metadata.get(name) == value, route, name, value)
    data = json.loads(doc.xpath('string(//script[@type="application/ld+json"])'))
    require(data['@type'] == ('BlogPosting' if number else 'Blog') and data['name'] == title and
            data['inLanguage'] == tag(key) and data['url'] == url and data['description'] == summary and
            data['image'] == image and data['author']['name'] == AUTHOR, route, 'JSON-LD')
    if number:
        require(data['datePublished'] == str(editions[key][1][number]['published']) and data['headline'] == title,
                route, 'posting details')
    switches = {tag(k): posts[number]['route'] if number else f'/{k}/' for k, (_, posts) in editions.items()}
    choices = doc.xpath('//details//a')
    require(len(choices) == 8 and doc.xpath('//details//a[@aria-current="page"]/@href') == [route], route, 'chooser')
    for choice in choices:
        lang = choice.get('lang')
        require(lang in switches and choice.get('hreflang') == lang and choice.get('href') == switches[lang] and
                text(choice) == editions[lang.lower()][0]['name'], route, 'switch', lang)
    require({c.get('lang') for c in choices} == switches.keys(), route, 'missing language')
    switches['x-default'] = switches['en']
    require(Counter((a.get('hreflang'), a.get('href')) for a in doc.xpath('//link[@hreflang]')) ==
            Counter((k, HOST + v) for k, v in switches.items()), route, 'alternates')
    retailers = doc.xpath('//a[starts-with(@href,"https://www.amazon.")]/@href')
    require(retailers == (AMAZON if key == 'en' and not number else []) and
            doc.xpath('//*[@id="book"]//a[1]/@href')[0] == store(key) and
            doc.xpath('//*[@id="book"]//img/@src') == [f'/assets/covers/{key}-cover.jpg'] and
            doc.xpath('//*[@id="book"]//h2/text()') == [editions[key][0]['book']], route, 'edition panel')


def check_feed(route, data, ordered):
    feed = ET.fromstring(data)
    atom = '{http://www.w3.org/2005/Atom}'
    require(feed.tag == atom+'feed' and feed.findtext(atom+'author/'+atom+'name') == AUTHOR and
            feed.find(atom+'link[@rel="self"]').get('href') == HOST + route and
            feed.findtext(atom+'id') == HOST + route.removesuffix('feed.xml'), route, 'Atom head')
    entries = feed.findall(atom+'entry')
    require(len(entries) == 10, route, 'entry count')
    for entry, p in zip(entries, ordered):
        require(entry.findtext(atom+'id') == entry.find(atom+'link').get('href') == HOST+p['route'] and
                entry.findtext(atom+'title') == p['title'] and entry.findtext(atom+'summary') == p['summary'] and
                entry.findtext(atom+'published') == entry.findtext(atom+'updated') == f"{p['published']}T00:00:00Z",
                route, p['route'], 'Atom entry')


def check_stories(key, editions, docs, files, notebooks, titles):
    ui, posts = editions[key]
    home = f'/{key}/'
    hub = docs[home]
    check_meta(hub, home, ui['headline'], ui['promise'], key, None, editions)
    ordered = sorted(posts.values(), key=lambda p: p['published'], reverse=True)
    check_feed(home+'feed.xml', files[home+'feed.xml'], ordered)
    cards = hub.xpath('//*[@id="articles"]//article')
    require(len(cards) == 10, home, 'card count')
    for card, p in zip(cards, [posts['08']] + [p for p in ordered if p != posts['08']]):
        require(card.xpath('.//a/@href') == [p['route']] and text(card.find('.//a')) == p['title'] and
                text(card.find('.//p')) == p['summary'] and card.xpath('.//time/@datetime') == [str(p['published'])],
                home, 'card', p['route'])
    routes = [p['route'] for p in posts.values()]
    for i, (n, p) in enumerate(posts.items()):
        route = p['route']
        doc = docs[route]
        check_meta(doc, route, p['title'], p['summary'], key, n, editions)
        require(p['title'] not in titles, route, 'duplicate title')
        titles.add(p['title'])
        require(doc.xpath('//article//time/@datetime') == [str(p['published'])] and
                doc.xpath('//article//strong[following-sibling::time]/text()') == [AUTHOR] and
                doc.xpath('//article//img/@src')[0] == f'/assets/blog/ch{n}.png', route, 'byline or illustration')
        require(doc.xpath('//a[@rel="prev"]/@href') == (routes[i-1:i] if i else []) and
                doc.xpath('//a[@rel="next"]/@href') == routes[i+1:i+2], route, 'series navigation')
        suffix = ('' if key == 'en' else key+'/') + f'ch{n}.ipynb'
        colab = 'https://colab.research.google.com/github/FirstLLM/code/blob/main/notebooks/' + suffix
        require(doc.xpath('//a[starts-with(@href,"https://colab.")]/@href') == [colab], route, colab)
        notebooks.add(colab)
        record = doc.xpath('//a[contains(@href,"/releases/")]/@href')
        require(record == ([RELEASES[key]+'colab-2026-12-18/'] if key in RELEASES else []) and
                (key not in RELEASES or ui['preview'] in text(doc)), route, 'preview and verification')


def main():
    editions = {key: sources(key) for key in STORES}
    pages = {'/'} | {f'/{k}/' for k in editions} | {p['route'] for _, posts in editions.values() for p in posts.values()}
    require(len(pages) == 89, 'duplicate routes')
    refs = {'/sitemap.xml': '/'}
    fragments = []
    files = {}
    with ThreadPoolExecutor(max_workers=5) as pool:
        files.update(zip(sorted(pages), pool.map(read_page, sorted(pages))))
        docs = {route: html.fromstring(data.decode('utf-8')) for route, data in files.items()}
        check_root(docs['/'], editions)
        for route, doc in docs.items():
            for link in doc.xpath('//@href | //@src'):
                url = urlsplit(urljoin(HOST + route, link))
                if url.hostname != urlsplit(HOST).hostname:
                    continue
                if url.fragment:
                    fragments.append((route, url.path, url.fragment))
                if url.path not in pages:
                    refs.setdefault(url.path, route)
        jobs = {target: pool.submit(read_page, target) for target in refs}
        for target, job in jobs.items():
            try:
                files[target] = job.result()
            except SystemExit as exc:
                raise SystemExit(f'{refs[target]} → {exc}') from exc
    for source, target, fragment in fragments:
        require(target in docs and docs[target].get_element_by_id(fragment, None) is not None, source, '→', target+'#'+fragment)
    for route, content in files.items():
        require(content == local_file(route).read_bytes(), route, 'differs from local bytes')
    sitemap = ET.fromstring(files['/sitemap.xml'])
    require(Counter(e.text for e in sitemap.findall('{*}url/{*}loc')) == Counter(HOST+p for p in pages), 'sitemap mismatch')
    pngs = {files[f'/assets/blog/ch{n}.png'] for n in CHAPTERS}
    require(len(pngs) == 10 and all(p.startswith(b'\x89PNG\r\n\x1a\n') and struct.unpack('>II', p[16:24]) == (1200, 630)
                                    for p in pngs), 'chapter images')
    for asset in ('/assets/blog/magazine.css', '/assets/blog/code-license.txt', '/favicon.svg'):
        require(asset in files, 'missing reference', asset)
    notebooks, titles = set(), set()
    for key in editions:
        check_stories(key, editions, docs, files, notebooks, titles)
    require(len(notebooks) == 80, 'duplicate notebooks')
    print(f'{BASE}: 89 pages, 8 feeds, 80 notebooks, 30 previews, 10 illustrations; {len(files)} identical resources')


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit('Usage: python _blog/verify.py BASE_URL')
    BASE = sys.argv[1].rstrip('/')
    main()
