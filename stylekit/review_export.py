"""Render a self-contained copy of the review UI without workspace metadata."""
import base64
import json
import mimetypes
from pathlib import Path


WEB = Path(__file__).parent / 'web'


def portable_review(review):
    result = {key: review[key] for key in ('review_id', 'title', 'draft')}
    result['items'] = [{key: item[key] for key in ('number', 'label', 'role') if key in item}
                       for item in review['items']]
    submitted = review['submitted']
    result['submitted'] = None if submitted is None else {
        **{key: submitted[key] for key in ('submitted_at', 'overall_note')},
        'items': [{key: item[key] for key in ('number', 'verdict', 'note') if key in item}
                  for item in submitted['items']],
    }
    return result


def review_html(reviews, review_id):
    review = reviews.get(review_id)
    images = {}
    for item in review['items']:
        number = item['number']
        path = reviews._resolve_item_image(item)
        mime = mimetypes.guess_type(path.name)[0]
        images[number] = f'data:{mime};base64,' + base64.b64encode(path.read_bytes()).decode('ascii')

    # Escape tag openers in user-controlled JSON before embedding it in a script element.
    data = json.dumps({'review': portable_review(review), 'images': images}, ensure_ascii=False).replace('<', '\\u003c')
    html = (WEB / 'index.html').read_text(encoding='utf-8')
    csp = "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:"
    html = html.replace('<meta charset="utf-8">', f'<meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="{csp}">')
    for name in ('style.css', 'review.css'):
        css = (WEB / name).read_text(encoding='utf-8')
        html = html.replace(f'<link rel="stylesheet" href="/{name}">', f'<style>{css}</style>')
    app = (WEB / 'app.js').read_text(encoding='utf-8')
    return (html.replace('<script defer src="/app.js"></script>', '')
            .replace('</body>', f'<script id="offline-data" type="application/json">{data}</script>\n<script>{app}</script>\n</body>')
            .encode('utf-8'))
