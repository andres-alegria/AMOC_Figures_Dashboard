#!/usr/bin/env python3
"""Rebuild figures-data.js and thumbnails from the files in figures/.

Run automatically by GitHub Actions on every push that touches figures/,
or manually:  python3 scripts/update_figures.py

- Scans figures/ for files named  Ch_<chapter>_Figure_<id>_v<version>.(png|jpg|jpeg)
  (<chapter> is 1-6 or SPM; <id> is a number with optional letter, e.g. 3 or 4a,
  or a text name starting with a letter, e.g. CRD, for figures not yet numbered)
- The report cover is the one exception: AMOC_Cover_v<version>.(png|jpg|jpeg)
  becomes the single card of the dashboard's own "Cover" tab
- Merges them into figures-data.js. Titles (the "Intent" column), captions,
  notes, contacts and dates are read from Figures.xlsx, which is the master
  copy the dashboard itself loads at run time; figures-data.js only carries
  them so the cards still read correctly if the spreadsheet fails to load.
  Without openpyxl installed the existing metadata is carried forward
  instead - which goes stale the moment a figure is renumbered, so install
  it (pip install openpyxl) before renumbering anything.
- A figure whose files have all been deleted is dropped from figures-data.js
  (delete its row in Figures.xlsx too, or the dashboard will keep showing it
  as a figure with no file).
- Generates a small JPEG thumbnail in thumbs/ for any figure file that
  doesn't have one yet, and rebuilds any thumbnail that is older than its
  figure file - so replacing a figure in place without bumping the version
  still refreshes the preview (needs Pillow: pip install Pillow).
"""
import json, os, re, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIG_DIR = os.path.join(ROOT, 'figures')
THUMB_DIR = os.path.join(ROOT, 'thumbs')
DATA_JS = os.path.join(ROOT, 'figures-data.js')
PATTERN = re.compile(
    r'^Ch_(\d+|SPM)_Figure_(?:(\d+)([a-z]?)|([A-Za-z][A-Za-z0-9-]*))_v(\d+)\.(png|jpe?g)$', re.I)
# the cover does not belong to a chapter and keeps its own name
COVER = re.compile(r'^AMOC_Cover_v(\d+)\.(png|jpe?g)$', re.I)

def chapter_key(ch):
    return ch if ch == 'SPM' else int(ch)

def load_sheet():
    """Figure metadata from Figures.xlsx, keyed the same way the dashboard keys it."""
    path = os.path.join(ROOT, 'Figures.xlsx')
    if not os.path.exists(path):
        return {}
    try:
        import openpyxl
    except ImportError:
        print('note: openpyxl missing, keeping the metadata already in figures-data.js')
        return {}
    ws = openpyxl.load_workbook(path, data_only=True).active
    head = [str(c.value or '').strip().lower() for c in ws[1]]
    def col(*names):
        for n in names:
            if n in head:
                return head.index(n)
        return -1
    ix = dict(ch=col('chapter'), fig=col('figure'), title=col('intent', 'title'),
              caption=col('caption'), notes=col('notes'),
              contact=col('contact'), date=col('date'))
    if ix['ch'] == -1 or ix['fig'] == -1:
        return {}
    out = {}
    for row in ws.iter_rows(min_row=2, values_only=True):
        get = lambda k: '' if ix[k] == -1 or row[ix[k]] is None else str(row[ix[k]]).strip()
        ch, fig = get('ch'), get('fig')
        if not ch or not fig:
            continue
        fid = 'cover' if ch.lower() == 'cover' else 'ch{}-fig{}'.format(
            'SPM' if ch.upper() == 'SPM' else ch, fig.lower())
        out[fid] = {k: get(k) for k in ('title', 'caption', 'notes', 'contact', 'date')}
    return out

def load_existing():
    if not os.path.exists(DATA_JS):
        return []
    src = open(DATA_JS, encoding='utf-8').read()
    start, end = src.index('['), src.rindex(']') + 1
    return json.loads(src[start:end])

def main():
    records = {r['id']: r for r in load_existing()}
    sheet = load_sheet()
    found = {}
    for name in sorted(os.listdir(FIG_DIR)):
        cov = COVER.match(name)
        if cov:
            ch, num, var, ver, fid = 'Cover', 'Cover', '', int(cov.group(1)), 'cover'
        else:
            m = PATTERN.match(name)
            if not m:
                continue
            ch, ver = chapter_key(m.group(1)), int(m.group(5))
            if m.group(2):
                num, var = int(m.group(2)), m.group(3).lower()
            else:
                num, var = m.group(4), ''   # named figure, e.g. CRD
            fid = 'ch{}-fig{}{}'.format(ch, str(num).lower(), var)
        found.setdefault(fid, {'ch': ch, 'num': num, 'var': var, 'versions': []})
        # mtime lets the dashboard mark only the most recently updated figures as new
        mtime = int(os.path.getmtime(os.path.join(FIG_DIR, name)))
        found[fid]['versions'].append({'v': ver, 'file': 'figures/' + name, 'mtime': mtime})

    # a figure with no surviving file is gone: drop it rather than leaving a
    # dead entry that the dashboard renders as "no file uploaded yet"
    dropped = [fid for fid in records if fid not in found]
    for fid in dropped:
        print('dropped (no files left): {}  {}'.format(fid, records[fid].get('label', '')))
        del records[fid]

    for fid, info in found.items():
        versions = sorted(info['versions'], key=lambda v: v['v'])
        if fid in records:
            records[fid]['versions'] = versions
            # the spreadsheet wins: carried-forward text goes stale on a renumber
            records[fid].update(sheet.get(fid, {}))
        else:
            records[fid] = {
                'id': fid, 'chapter': info['ch'], 'figure': info['num'], 'variant': info['var'],
                'label': 'Cover' if fid == 'cover'
                         else 'Fig. {}.{}{}'.format(info['ch'], info['num'], info['var']),
                'title': '', 'caption': '', 'notes': '', 'contact': '', 'date': '',
                'versions': versions,
            }
            records[fid].update(sheet.get(fid, {}))

    # the cover first, then the chapters and the SPM; within a chapter,
    # numbered figures first, then named figures alphabetically
    def chapter_sort(ch):
        return (-1, 0) if ch == 'Cover' else (7, 0) if ch == 'SPM' else (0, ch)
    ordered = sorted(records.values(), key=lambda r: (
        chapter_sort(r['chapter']),
        (0, r['figure'], '') if isinstance(r['figure'], int) else (1, 0, str(r['figure']).lower()),
        r['variant']))
    with open(DATA_JS, 'w', encoding='utf-8') as f:
        f.write('window.AMOC_FIGURES = ' + json.dumps(ordered, indent=1, ensure_ascii=False) + ';\n')
    print('figures-data.js: {} figures'.format(len(ordered)))

    # --- thumbnails ---
    try:
        from PIL import Image
    except ImportError:
        print('Pillow not installed - skipping thumbnails (pip install Pillow)')
        return
    os.makedirs(THUMB_DIR, exist_ok=True)
    made = stale = 0
    for rec in ordered:
        for v in rec['versions']:
            src = os.path.join(ROOT, v['file'])
            base = os.path.splitext(os.path.basename(v['file']))[0]
            dst = os.path.join(THUMB_DIR, base + '.jpg')
            if not os.path.exists(src):
                continue
            if os.path.exists(dst):
                # a figure replaced in place keeps its version number, so compare
                # timestamps instead of trusting that an existing thumb is current
                if os.path.getmtime(dst) >= os.path.getmtime(src):
                    continue
                stale += 1
            else:
                made += 1
            img = Image.open(src).convert('RGB')
            # ---- adjust thumbnail size / JPEG quality here ----
            img.thumbnail((560, 560))
            img.save(dst, 'JPEG', quality=72)
    print('thumbnails: {} new, {} refreshed (figure file was newer)'.format(made, stale))

if __name__ == '__main__':
    sys.exit(main())
