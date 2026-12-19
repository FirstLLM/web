# /// script
# requires-python = ">=3.12"
# dependencies = ["Jinja2==3.1.6", "markdown-it-py==4.4.0", "resvg-py==0.5.0"]
# ///
"""Render the magazine in memory before touching the published tree."""
import argparse
from datetime import date
from pathlib import Path
import re
import tomllib
from xml.etree import ElementTree as ET

from jinja2 import Environment, FileSystemLoader, StrictUndefined
from markdown_it import MarkdownIt
import resvg_py

SOURCE = Path(__file__).resolve().parent
ROOT = SOURCE.parent
HOST = 'https://llm.degismez.com'
AUTHOR = 'Hasan Degismez'
CHAPTERS = ('05', '07', '08', '09', '10', '11', '12', '13', '14', '15')
EDITIONS = dict(en='', tr='-Turkish', de='-German', ru='-Russian', el='-Greek',
                es='-Spanish', fr='-French')
EDITIONS['pt-br'] = '-Brazilian-Portuguese'
PREVIEWS = {'es', 'fr', 'pt-br'}
COLAB = 'https://colab.research.google.com/github/FirstLLM/code/blob/main/notebooks/'
UI = 'name book blog book_nav languages skip headline promise pitch buy cover articles featured chapter previous next feed license editions colab setup adapted date_format'.split()
TEMPLATES = Environment(loader=FileSystemLoader(SOURCE / 'templates'),
                        undefined=StrictUndefined, autoescape=True, keep_trailing_newline=True)
MD = MarkdownIt('commonmark', {'html': False})


def require(data, fields, path):
    for key in fields:
        if not isinstance(data.get(key), str) or not data[key].strip():
            raise ValueError(f'{path}: missing or blank {key}')


def lesson(path, ui):
    text = path.read_text(encoding='utf-8')
    try:
        _, header, body = re.split(r'^\+\+\+$', text, maxsplit=2, flags=re.M)
        post = tomllib.loads(header)
    except ValueError as exc:
        raise ValueError(f'{path}: invalid header: {exc}') from exc
    require(post, ('title', 'summary', 'slug'), path)
    if not re.fullmatch('[a-z0-9]+(?:-[a-z0-9]+)*', post['slug']):
        raise ValueError(f'{path}: unsafe slug {post["slug"]!r}')
    day = post.get('published')
    if type(day) is not date:
        raise ValueError(f'{path}: expected published = YYYY-MM-DD')
    post['display'] = ui['date_format'].format(day=day.day, month=ui['months'][day.month-1], year=day.year)
    tokens = MD.parse(body)
    fences = [(i, t) for i, t in enumerate(tokens) if t.type == 'fence']
    if ([t.info.strip() for _, t in fences] != ['python', 'text'] or
            any(not t.content.strip() for _, t in fences)):
        raise ValueError(f'{path}: expected one Python cell followed by one text result')
    cut = fences[-1][0] + 1
    if cut == len(tokens) or not any(t.type == 'paragraph_open' for t in tokens[:fences[0][0]]):
        raise ValueError(f'{path}: missing explanation or exercise')
    for key, part in [('example', tokens[:cut]), ('discussion', tokens[cut:])]:
        post[key] = MD.renderer.render(part, MD.options, {}).replace('<pre>', '<pre tabindex="0">')
    return post


def edition(key):
    folder = SOURCE / key
    path = folder / 'site.toml'
    try:
        ui = tomllib.loads(path.read_text(encoding='utf-8'))
    except ValueError as exc:
        raise ValueError(f'{path}: {exc}') from exc
    require(ui, UI, path)
    require(ui.get('alt', {}), ['ch' + n for n in CHAPTERS], path)
    if len(ui.get('months', [])) != 12 or not all(isinstance(m, str) and m.strip() for m in ui['months']):
        raise ValueError(f'{path}: expected twelve months')
    if key in PREVIEWS:
        require(ui, ['preview', 'record'], path)
        ui['release'] = f'https://github.com/FirstLLM/code/tree/main/releases/{key}/colab-2026-12-18/'
    if key == 'en':
        require(ui, ['paperback'], path)
    cover = f'/assets/covers/{key}-cover.jpg'
    if not (ROOT / cover[1:]).is_file():
        raise ValueError(f'{key}: missing {cover}')
    ui.update(key=key, lang='pt-BR' if key == 'pt-br' else key, home=f'/{key}/', cover_url=cover,
              store='https://leanpub.com/FirstLLM' + EDITIONS[key])
    expected = [folder / f'ch{n}.md' for n in CHAPTERS]
    mismatch = set(expected) ^ set(folder.glob('*.md'))
    if mismatch:
        raise ValueError(f'{key}: missing or unexpected chapters: {sorted(map(str, mismatch))}')
    posts, slugs = {}, {}
    for n, file in zip(CHAPTERS, expected):
        p = lesson(file, ui)
        slug = p['slug']
        if slug in slugs:
            raise ValueError(f'{file}: duplicate slug {slug} in {slugs[slug]}')
        slugs[slug] = file
        p.update(number=n, url=f'/{key}/{slug}/', image=f'/assets/blog/ch{n}.png',
                 alt=ui['alt']['ch'+n], colab=COLAB + ('' if key == 'en' else key+'/') + f'ch{n}.ipynb')
        posts[n] = p
    return ui, posts


def xml(root):
    ET.indent(root)
    return ET.tostring(root, encoding='utf-8', xml_declaration=True) + b'\n'


def feed(ui, stories):
    root = ET.Element('feed', xmlns='http://www.w3.org/2005/Atom')
    root.set('{http://www.w3.org/XML/1998/namespace}lang', ui['lang'])
    home = HOST + ui['home']
    ET.SubElement(root, 'title').text = ui['headline']
    ET.SubElement(root, 'id').text = home
    ET.SubElement(root, 'link', href=home)
    ET.SubElement(root, 'link', rel='self', href=home+'feed.xml')
    ET.SubElement(ET.SubElement(root, 'author'), 'name').text = AUTHOR
    ET.SubElement(root, 'updated').text = f"{stories[0]['published']}T00:00:00Z"
    for post in stories:
        entry = ET.SubElement(root, 'entry')
        url = HOST + post['url']
        ET.SubElement(entry, 'id').text = url
        ET.SubElement(entry, 'link', href=url)
        for field in ('title', 'summary'):
            ET.SubElement(entry, field).text = post[field]
        for field in ('published', 'updated'):
            ET.SubElement(entry, field).text = f"{post['published']}T00:00:00Z"
    return xml(root)


def render():
    editions = {k: edition(k) for k in EDITIONS}
    files = {}
    for n in CHAPTERS:
        art = SOURCE / 'art' / f'ch{n}.svg'
        files[f'assets/blog/ch{n}.png'] = resvg_py.svg_to_bytes(svg_string=art.read_text(encoding='utf-8'))
    sitemap = ET.Element('urlset', xmlns='http://www.sitemaps.org/schemas/sitemap/0.9')
    ET.SubElement(ET.SubElement(sitemap, 'url'), 'loc').text = HOST + '/'
    for key, (ui, posts) in editions.items():
        series = list(posts.values())
        stories = sorted(series, key=lambda p: p['published'], reverse=True)
        files[f'{key}/feed.xml'] = feed(ui, stories)
        for i, post in enumerate([*series, None]):
            links = {k: (u, ps[post['number']]['url'] if post else u['home'])
                     for k, (u, ps) in editions.items()}
            route = links[key][1]
            url = HOST + route
            ET.SubElement(ET.SubElement(sitemap, 'url'), 'loc').text = url
            title = post['title'] if post else ui['headline']
            desc = post['summary'] if post else ui['promise']
            image = HOST + (post or posts['08'])['image']
            data = {'@context': 'https://schema.org', '@type': 'BlogPosting' if post else 'Blog',
                    'name': title, 'description': desc, 'url': url, 'image': image,
                    'inLanguage': ui['lang'], 'author': {'@type': 'Person', 'name': AUTHOR}}
            if post:
                data.update(headline=title, datePublished=str(post['published']))
            template = TEMPLATES.get_template('post.html' if post else 'home.html')
            page = template.render(ui=ui, post=post, feature=posts['08'], stories=stories,
                                   previous=series[i-1] if i else None,
                                   following=series[i+1] if i+1 < len(series) else None,
                                   links=links, host=HOST, author=AUTHOR, meta=data)
            files[route[1:]+'index.html'] = page.encode('utf-8')
    files['sitemap.xml'] = xml(sitemap)
    return files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    check = parser.parse_args().check
    try:
        files = render()
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    problems = []
    for key in EDITIONS:
        for path in (ROOT / key).rglob('index.html'):
            if str(path.relative_to(ROOT)) not in files:
                problems.append(f'unexpected page: {path}')
    changes = []
    for name, content in files.items():
        path = ROOT / name
        if path.exists():
            old = path.read_bytes()
            if old == content:
                continue
            if name.endswith('.html') and b'<!-- FirstLLM magazine -->' not in old:
                problems.append(f'conflicting page: {path}')
        if check:
            problems.append(f'{"stale" if path.exists() else "missing"}: {name}')
        else:
            changes.append((path, content))
    if problems:
        raise SystemExit('\n'.join(problems))
    for path, content in changes:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    print(f'{len(files)} outputs; {len(changes)} written')


if __name__ == '__main__':
    main()
