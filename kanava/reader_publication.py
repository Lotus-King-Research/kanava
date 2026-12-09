"""Publish a frozen Tibetan-English edition through Reader's GitHub review workflow."""

from __future__ import annotations

import base64
import json
import re
from urllib.parse import urlencode

import httpx

from .errors import fail
from .integrity import digest, json_bytes
from .publication_content import note_label, note_numbers, note_text, notes_by_segment
from .publication_render import markdown_text, marked_html
from .source_content import image_media

REPOSITORY = 'Lotus-King-Research/Reader'
CATALOG = 'public/reader-config.json'
INDEX = 'public/index.html'
SITEMAP = 'public/sitemap.xml'
ORIGIN = 'https://reader.padma.io'
TEXT_LIMIT = 4 * 1024 * 1024


def files(document, publication_id, assets, restricted):
    work_id = 'kanava-' + digest(document.translation_edition_id)[:20]
    directory = f'publications/{work_id}/paired'
    raw = f'https://raw.githubusercontent.com/{REPOSITORY}/main'
    source_path, target_path = f'{directory}/source.md', f'{directory}/translation.md'
    entry = {
        'id': work_id,
        'repository': REPOSITORY,
        'title': document.title,
        'englishUrl': f'{raw}/{target_path}',
        'sourceUrl': f'{raw}/{source_path}',
        'sourceLanguage': 'bo',
        'restricted': restricted,
    }
    common = f'---\nschema: paired-text/2\ntext-id: {work_id}\n'
    source = [common + f'language: bo\nedition: {document.text_version_id}\n---']
    target = [
        common + f'language: en\nsource-edition: {document.text_version_id}\n'
        f'translation-edition: {publication_id}\n---'
    ]
    output = {}
    numbers = note_numbers(document)
    if len(numbers) > 1500:
        fail('READER_TEXT_TOO_LARGE', 'Padma Reader supports at most 1,500 notes in a text.', 409)
    notes = notes_by_segment(document, numbers)

    def image(ref, alt):
        data = assets.get(ref)
        if not data:
            fail('READER_ASSET_MISSING', 'A retained publication image is unavailable for Padma Reader.', 409)
        extension = {'image/jpeg': 'jpg', 'image/png': 'png', 'image/webp': 'webp', 'image/gif': 'gif'}[
            image_media(data)
        ]
        path = f'{directory}/images/{ref}.{extension}'
        output[path] = data
        return f'![{markdown_text(" ".join(alt.split()))}]({raw}/{path})'

    for unit in document.units:
        source_object = unit.source_content
        if source_object and source_object.heading:
            heading = '## ' + markdown_text(' '.join(source_object.heading.split()))
            source.append(heading)
            target.append(heading)
        pair_id = f'{work_id.upper()}-{unit.segment_id:06d}'
        format_ = (
            unit.formatting
            if unit.formatting in {'h1', 'h2', 'h3'}
            else ('h3' if unit.formatting in {'h4', 'h5'} else unit.type)
        )
        tibetan = [markdown_text(unit.source_text)]
        if source_object:
            tibetan.extend(image(asset.sha256, asset.alt) for asset in source_object.assets)
        english = marked_html(unit.target_text or '', unit.target_marks, escape=markdown_text)
        calls = ''.join(f'[^{number}]' for number, _ in notes.get(unit.segment_id, []))
        source.append(
            f'<!-- pair: {pair_id} | format: {format_} -->\n\n' + '\n\n'.join(tibetan) + '\n\n<!-- /pair -->'
        )
        target.append(f'<!-- pair: {pair_id} -->\n\n{english}{calls}\n\n<!-- /pair -->')

    for annotation in document.annotations:
        number = numbers[annotation.annotation_id]
        paragraphs = [markdown_text(note_label(annotation, numbers) + '\n' + note_text(annotation))]
        paragraphs.extend(
            image(asset['bytes_ref'], asset['path']) for asset in annotation.data.get('assets', [])
        )
        content = '\n\n'.join(paragraphs).replace('\n', '\n    ')
        target.append(f'[^{number}]: {content}')

    output.update(
        {
            path: ('\n\n'.join(parts) + '\n').encode('utf-8')
            for path, parts in [(source_path, source), (target_path, target)]
        }
    )
    if any(len(output[path]) > TEXT_LIMIT for path in (source_path, target_path)):
        fail('READER_TEXT_TOO_LARGE', 'Padma Reader supports Markdown files up to 4 MiB each.', 409)
    return entry, target_path, output


def catalogue_files(config, index_html, entry):
    try:
        value = json.loads(config)
    except ValueError:
        fail('READER_CATALOGUE_INVALID', 'The Reader catalogue is unavailable or invalid.', 502)
    if not isinstance(value, dict) or not isinstance(value.get('works'), list):
        fail('READER_CATALOGUE_INVALID', 'The Reader catalogue is unavailable or invalid.', 502)
    for index, work in enumerate(value['works']):
        if isinstance(work, dict) and work.get('id') == entry['id']:
            if any(work.get(key) != entry[key] for key in ('repository', 'englishUrl', 'sourceUrl')):
                fail('READER_CATALOGUE_CONFLICT', 'Another Reader work uses this publication’s ID.', 409)
            value['works'][index] = {**work, **entry}
            break
    else:
        value['works'].append(entry)
    config = json.dumps(value, ensure_ascii=False, indent=2)
    # Match Reader's build for a catalogue-only change. The embedded engines and font are already built.
    serialized = config.replace('<', r'\u003c').replace('\u2028', r'\u2028').replace('\u2029', r'\u2029')
    slot = r'(<script id="reader-config" type="application/json">)[\s\S]*?(</script>)'
    index_html, replacements = re.subn(
        slot, lambda match: f'{match[1]}\n{serialized}\n{match[2]}', index_html
    )
    if replacements != 1:
        fail('READER_CATALOGUE_INVALID', 'The standalone Reader page is missing its catalogue slot.', 502)
    urls = [ORIGIN + '/']
    for work in value['works']:
        if not isinstance(work, dict) or work.get('restricted') is True:
            continue
        work_id = work.get('id')
        if isinstance(work_id, str) and re.fullmatch(r'[A-Za-z0-9._-]+', work_id):
            urls.append(f'{ORIGIN}/?work={work_id}')
    sitemap = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
        *(f'  <url><loc>{url}</loc></url>' for url in urls),
        '</urlset>',
    ]
    return {CATALOG: config + '\n', INDEX: index_html, SITEMAP: '\n'.join(sitemap) + '\n'}


def github_request(client, method, path, *, accept=(), raw=False, **options):
    try:
        if raw:
            options['headers'] = {'Accept': 'application/vnd.github.raw+json'}
        response = client.request(method, f'/repos/{REPOSITORY}{path}', **options)
        if response.status_code in accept:
            return None
        if not response.is_success:
            if response.status_code in {401, 403, 404}:
                fail(
                    'READER_GITHUB_ACCESS',
                    'Use a GitHub credential with Contents and Pull requests write access to Reader.',
                    403,
                )
            fail(
                'READER_GITHUB_FAILED',
                f'GitHub declined the Reader operation (HTTP {response.status_code}).',
                502,
            )
        return response.content.decode('utf-8') if raw else response.json()
    except (httpx.RequestError, ValueError):
        fail(
            'READER_GITHUB_FAILED',
            'GitHub could not complete the Reader operation. Retry this saved publication.',
            502,
        )


def publish(document, publication_id, assets, restricted, token):
    if not re.fullmatch(r'[\x21-\x7e]{1,512}', token):
        fail('READER_GITHUB_ACCESS', 'Supply a GitHub credential for the Reader repository.', 403)
    entry, target_path, output = files(document, publication_id, assets, restricted)
    branch = f'kanava/publish-{publication_id}'
    title = 'docs: publish ' + ' '.join(document.title.split())[:180]
    binding = digest(
        json_bytes({'entry': entry, 'files': {path: digest(data) for path, data in output.items()}})
    )
    message = f'{title}\n\nKanava publication: {publication_id}\nReader bundle: {binding}'
    headers = {
        'Authorization': f'Bearer {token}',
        'Accept': 'application/vnd.github+json',
        'X-GitHub-Api-Version': '2026-03-10',
    }
    with httpx.Client(
        base_url='https://api.github.com',
        headers=headers,
        timeout=10,
        follow_redirects=False,
        trust_env=False,
    ) as client:

        def find_request():
            return github_request(
                client,
                'GET',
                '/pulls',
                params={'head': 'Lotus-King-Research:' + branch, 'base': 'main', 'state': 'all'},
            )

        def find_branch():
            return github_request(client, 'GET', f'/git/ref/heads/{branch}', accept=(404,))

        def check_branch(ref):
            if ref is None:
                fail('READER_GITHUB_FAILED', 'GitHub could not create the Reader publication branch.', 502)
            commit = github_request(client, 'GET', f'/git/commits/{ref["object"]["sha"]}')
            if commit['message'] != message:
                fail(
                    'READER_BRANCH_CONFLICT',
                    'The Reader branch already contains different publication content.',
                    409,
                )

        pulls = find_request()
        if not pulls:
            ref = find_branch()
            if ref:
                check_branch(ref)
            else:
                parent = github_request(client, 'GET', '/git/ref/heads/main')['object']['sha']
                tree_base = github_request(client, 'GET', f'/git/commits/{parent}')['tree']['sha']
                config = github_request(
                    client, 'GET', f'/contents/{CATALOG}', params={'ref': parent}, raw=True
                )
                index = github_request(client, 'GET', f'/contents/{INDEX}', params={'ref': parent}, raw=True)
                tree = [
                    {'path': path, 'mode': '100644', 'type': 'blob', 'content': value}
                    for path, value in catalogue_files(config, index, entry).items()
                ]
                for path, data in output.items():
                    if path.endswith('.md'):
                        blob = {'content': data.decode('utf-8')}
                    else:
                        stored = github_request(
                            client,
                            'POST',
                            '/git/blobs',
                            json={'content': base64.b64encode(data).decode('ascii'), 'encoding': 'base64'},
                        )
                        blob = {'sha': stored['sha']}
                    tree.append({'path': path, 'mode': '100644', 'type': 'blob', **blob})
                updated = github_request(
                    client, 'POST', '/git/trees', json={'tree': tree, 'base_tree': tree_base}
                )
                commit = github_request(
                    client,
                    'POST',
                    '/git/commits',
                    json={'message': message, 'tree': updated['sha'], 'parents': [parent]},
                )
                created = github_request(
                    client,
                    'POST',
                    '/git/refs',
                    accept=(409, 422),
                    json={'ref': 'refs/heads/' + branch, 'sha': commit['sha']},
                )
                if created is None:
                    check_branch(find_branch())
            request = github_request(
                client,
                'POST',
                '/pulls',
                accept=(422,),
                json={
                    'base': 'main',
                    'head': branch,
                    'title': title,
                    'body': (
                        'Publishes the paired Tibetan and English from final Kanava '
                        f'publication {publication_id}.'
                    ),
                    'draft': False,
                },
            )
            pulls = [request] if request else find_request()
        if not pulls:
            fail(
                'READER_GITHUB_FAILED',
                'GitHub did not create a Reader pull request. Retry this saved publication.',
                502,
            )
        pull = pulls[0]
    return {
        'pull_request_url': f'https://github.com/{REPOSITORY}/pull/{pull["number"]}',
        'reader_url': ORIGIN + '/?' + urlencode({'work': entry['id'], 'file': target_path}),
    }
