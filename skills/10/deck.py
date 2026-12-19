"""Offline PowerPoint primitives. Plans are authored after reading the actual case."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

import pptx
from lxml import etree as ET
from PIL import Image
from pptx import Presentation
from pptx.enum.shapes import PP_PLACEHOLDER as PH, MSO_SHAPE_TYPE as ST
from pptx.enum.text import MSO_AUTO_SIZE
from pptx.oxml.ns import qn
from pptx.util import Pt


def require(ok, message):
    if not ok:
        raise ValueError(message)


def load(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def write(path, data):
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')


def sha(blob):
    return hashlib.sha256(blob).hexdigest()


def stamp(path):
    return {'path': str(path), 'sha256': sha(Path(path).read_bytes())}


def rect(s):
    return [round(x / 12700, 2) if x is not None else None
            for x in (s.left, s.top, s.width, s.height)]


def read_notes(slide):
    if slide.has_notes_slide:
        tf = slide.notes_slide.notes_text_frame
        if tf is not None:
            return tf.text
    return ''


def describe(s):
    d = {'id': s.shape_id, 'name': s.name, 'type': str(s.shape_type), 'pt': rect(s)}
    if s.is_placeholder:
        ph = s.placeholder_format
        d.update(idx=ph.idx, kind=str(ph.type), local_geometry=bool(s._element.xpath('./p:spPr/a:xfrm')))
    if s.has_text_frame:
        d['text'] = s.text
        d['levels'] = [p.level for p in s.text_frame.paragraphs]
        d['runs'] = [[r.text for r in p.runs] for p in s.text_frame.paragraphs]
    if s.has_table:
        d['table'] = [[c.text for c in r.cells] for r in s.table.rows]
    if s.has_chart:
        d['chart'] = str(s.chart.chart_type)
    if s.shape_type == ST.PICTURE:
        d['image_sha256'] = sha(s.image.blob)
        d['crop'] = [s.crop_left, s.crop_top, s.crop_right, s.crop_bottom]
    if s.shape_type == ST.GROUP:
        d['children'] = [describe(c) for c in s.shapes]
    return d


def package(path):
    with zipfile.ZipFile(path) as z:
        require(len(z.namelist()) == len(set(z.namelist())), 'duplicate package part')
        require(not z.testzip(), 'invalid ZIP CRC')
        return {n: sha(z.read(n)) for n in z.namelist()}


def protected(parts):
    return {k: v for k, v in parts.items()
            if k.startswith(('ppt/slideLayouts/', 'ppt/slideMasters/', 'ppt/theme/'))}


def scan(path):
    prs = Presentation(str(path))
    masters = []
    for mi, m in enumerate(prs.slide_masters):
        layouts = [{'layout': li, 'name': l.name, 'part': str(l.part.partname),
                    'shapes': [describe(s) for s in l.shapes]}
                   for li, l in enumerate(m.slide_layouts)]
        masters.append({'master': mi, 'part': str(m.part.partname),
                        'shapes': [describe(s) for s in m.shapes], 'layouts': layouts})
    pages = []
    for n, slide in enumerate(prs.slides, 1):
        layout = slide.slide_layout
        pages.append({'page': n, 'part': str(slide.part.partname), 'slide_id': slide.slide_id,
                      'title_id': slide.shapes.title.shape_id if slide.shapes.title is not None else None,
                      'layout': str(layout.part.partname), 'master': str(layout.slide_master.part.partname),
                      'notes': read_notes(slide), 'shapes': [describe(s) for s in slide.shapes]})
    with zipfile.ZipFile(path) as z:
        themes = {}
        for name in z.namelist():
            if re.fullmatch(r'ppt/theme/theme\d+\.xml', name):
                root = ET.fromstring(z.read(name), ET.XMLParser(resolve_entities=False, no_network=True))
                themes[name] = {'fonts': sorted(set(x for x in root.xpath('//@typeface') if x)),
                                'colors': root.xpath('//*[local-name()="clrScheme"]/*/*/@val')}
    return {'source': stamp(path), 'size_pt': [prs.slide_width/12700, prs.slide_height/12700],
            'masters': masters, 'themes': themes, 'slides': pages}


def timing(plan):
    pages = plan['pages']
    count = len(pages)
    require(plan['case_id'] is not None and plan['audience'].strip(), 'missing case or audience')
    require(count > 0 and count == plan.get('count', count) and count <= plan.get('max_pages', count),
            'slide count violates plan')
    total = 0
    for n, p in enumerate(pages, 1):
        require(p['role'].strip() and p['claim'].strip(), f'page {n}: missing role or claim')
        require(p['refs'] and isinstance(p['refs'], list) and all(isinstance(k, str) and k.strip() for k in p['refs']),
                f'page {n}: missing locator')
        require(type(p['sec']) is int and p['sec'] > 0, f'page {n}: invalid seconds')
        total += p['sec']
    require(total + plan.get('reserve', 0) <= plan['seconds'] and plan.get('reserve', 0) >= 0,
            'talk + reserve exceeds time')
    return {'audience': plan['audience'], 'seconds_planned': total, 'budget': plan['seconds'],
            'reserve': plan.get('reserve', 0), 'slides': count, 'measured': False}


def slots(slide):
    return {s.placeholder_format.idx: s for s in slide.placeholders}


def populate(target, lines, size=None):
    require(target.has_text_frame and isinstance(lines, list) and lines
            and all(isinstance(s, str) and s.strip() for s in lines), 'nonempty text list needed')
    tf = target.text_frame
    tf.clear()
    tf.auto_size = MSO_AUTO_SIZE.NONE
    tf.word_wrap = True
    for i, line in enumerate(lines):
        p = tf.add_paragraph() if i else tf.paragraphs[0]
        p.text = line
        if size:
            p.font.size = Pt(size)


def media(slide, box, data, limits):
    x, y, w, h = (box.left, box.top, box.width, box.height)
    require(all(t is not None for t in (x, y, w, h)) and min(w, h) > 0, 'unresolved media slot')
    require(not box.text.strip() and set(data).intersection({'image', 'table'}) in ({'image'}, {'table'}),
            'need one media object per unused slot')
    # Replace only an empty placeholder. Keep its idx and geometry via p:ph in the native object.
    from copy import deepcopy
    ph = deepcopy(box._element.xpath('.//p:ph')[0])
    cap = data.get('caption', '')
    cap_size = limits.get('caption_pt', 15)
    if cap:
        cap_h = Pt(cap_size * data.get('caption_lines', 1) * 1.55)
        h -= cap_h
        require(h > 0, 'caption exceeds media slot')
        label = slide.shapes.add_textbox(x, y+h, w, cap_h)
        label.name = 'Caption ' + str(box.placeholder_format.idx)
        populate(label, [cap], cap_size)
        label.text_frame.margin_top = label.text_frame.margin_bottom = Pt(0)
    if 'image' in data:
        b = Path(data['image']).read_bytes()
        with Image.open(io.BytesIO(b)) as im:
            iw, ih = im.size
            require(im.format in ('PNG', 'JPEG'), 'use PNG/JPEG')
            im.verify()
        scale = min(w/iw, h/ih)
        dw, dh = round(scale*iw), round(scale*ih)
        shape = slide.shapes.add_picture(io.BytesIO(b), x+(w-dw)//2, y+(h-dh)//2, dw, dh)
        shape._element.xpath('.//p:cNvPr')[0].set('descr', data.get('alt', cap))
        record = {'asset': stamp(data['image']), 'pixel': [iw, ih], 'fit': 'contain'}
    else:
        rows = data['table']
        require(rows and rows[0] and all(len(r) == len(rows[0]) for r in rows), 'ragged table')
        shape = slide.shapes.add_table(len(rows), len(rows[0]), x, y, w, h)
        tbl = shape.table
        for i, row in enumerate(rows):
            for j, text in enumerate(row):
                require(isinstance(text, str), 'table cells must be strings to keep precision')
                cell = tbl.cell(i, j)
                cell.text = text
                for p in cell.text_frame.paragraphs:
                    p.font.size = Pt(limits.get('table_pt', 18))
        record = {'table': rows}
    shape._element.xpath('.//p:nvPr')[0].append(ph)
    box._element.getparent().remove(box._element)
    return dict(record, id=shape.shape_id, pt=rect(shape), caption=cap, idx=data['idx'])


def build(plan, out):
    clock = timing(plan)
    template = plan['template']
    prs = Presentation(template)
    if len(prs.slides):
        require(plan.get('replace_samples') is True, 'template has slides; confirm samples only before replacing')
        require(not prs._element.xpath('.//p:custShowLst') and not prs._element.xpath('.//*[local-name()="sectionLst"]'),
                'template has section/custom show references; clean separately')
        for sid in list(prs.slides._sldIdLst):
            prs.part.drop_rel(sid.rId)
            prs.slides._sldIdLst.remove(sid)
    pages = []
    for n, p in enumerate(plan['pages'], 1):
        mi, li = p.get('master', 0), p['layout']
        require(mi >= 0 and li >= 0, 'negative layout index')
        layout = prs.slide_masters[mi].slide_layouts[li]
        slide = prs.slides.add_slide(layout)
        # python-pptx omits latent fields. Restore them only when required by the case.
        for ph in layout.placeholders:
            if ph.placeholder_format.idx in plan.get('fields', []) and ph.placeholder_format.idx not in slots(slide):
                from copy import deepcopy
                require(ph.placeholder_format.type in (PH.DATE, PH.FOOTER, PH.SLIDE_NUMBER), 'not a footer field')
                copy = deepcopy(ph._element)
                require(not copy.xpath('.//@r:id | .//@r:embed | .//@r:link'), 'linked field needs manual handling')
                copy.xpath('.//p:cNvPr')[0].set('id', str(slide.shapes._next_shape_id))
                for text in copy.xpath('.//a:fld[@type="slidenum"]/a:t'):
                    text.text = str(n)
                slide.shapes._spTree.insert_element_before(copy, 'p:extLst')
        by_idx = slots(slide)
        title = by_idx[p['title_idx']] if 'title_idx' in p else slide.shapes.title
        require(title is not None, f'page {n}: missing title slot')
        populate(title, [p['claim']], plan.get('title_pt'))
        used = {title.placeholder_format.idx}
        for idx, lines in p.get('slots', {}).items():
            idx = int(idx)
            require(idx not in used and idx in by_idx, f'page {n}: reused or absent slot {idx}')
            used.add(idx)
            populate(by_idx[idx], lines, plan.get('body_pt'))
            levels=p.get('outline_levels',{}).get(str(idx))
            if levels is not None:
                para=by_idx[idx].text_frame.paragraphs
                require(len(para)==len(levels),'body levels disagree with paragraph count')
                for row,level in zip(para,levels):
                    require(type(level) is int and 0<=level<=8,'unsupported outline level')
                    row.level=level
        assets = []
        for item in p.get('media', []):
            idx = item['idx']
            require(idx not in used and idx in by_idx, f'page {n}: reused or absent slot {idx}')
            used.add(idx)
            assets.append(media(slide, by_idx[idx], item, plan))
        inherited = '_original_notes_text' in p
        if inherited:
            require(p['notes'] == p['_original_notes_text'], f'page {n}: source notes changed during mapping')
        else:
            require(p['notes'].strip() and p['notes'].strip() != p['claim'].strip(), f'page {n}: add speaker guidance')
        tf = slide.notes_slide.notes_text_frame
        require(tf is not None, 'notes master lacks body placeholder')
        tf.text = p['notes'] if inherited else p['notes'] + '\n' + ' · '.join(p['refs']) + f"\n{p['sec']} s"
        public_page = {k: v for k, v in p.items() if k != '_original_notes_text'}
        pages.append(dict(public_page, page=n, assets=assets, used=sorted(used),
                          notes_mode='preserve' if inherited else 'compose',
                          expected_layout=str(layout.part.partname), expected_master=str(layout.slide_master.part.partname)))
    require(not Path(out).exists(), 'use a fresh PPTX path per revision')
    prs.save(str(out))
    actual = scan(out)
    require(len(actual['slides']) == len(pages), 'roundtrip slide count mismatch')
    for expected, s in zip(pages, actual['slides']):
        require(s['layout'] == expected['expected_layout'] and s['master'] == expected['expected_master'],
                'layout/master changed on save')
        require(set(expected['used']) <= {b.get('idx') for b in s['shapes']}, 'lost placeholder')
        require(expected['notes'] in s['notes'] and any(b.get('text') == expected['claim'] for b in s['shapes']),
                'title/notes lost on save')
        for idx,levels in expected.get('outline_levels',{}).items():
            matches=[b for b in s['shapes'] if b.get('idx')==int(idx)]
            require(len(matches)==1 and matches[0].get('levels')==levels,'outline lost during serialization')
        if expected['notes_mode'] == 'preserve':
            require(expected['notes'] == s['notes'], f"page {expected['page']}: source notes did not round-trip exactly")
    before = protected(package(template))
    after = protected(package(out))
    changed = sorted(n for n, digest in before.items() if digest != after.get(n))
    return dict(case_id=plan['case_id'], pptx_version=pptx.__version__, template=stamp(template),
                output=stamp(out), timing=clock, pages=pages, inherited_parts_byte_diffs=changed,
                status='review_required', check='Inspect any XML differences, facts, footer and full render.')


def lint(path):
    d = scan(path)
    w, h = d['size_pt']
    flags = []
    for p in d['slides']:
        seen = []
        for b in p['shapes']:
            if not (b.get('text', '').strip() or 'table' in b or 'image_sha256' in b or 'chart' in b):
                continue
            key = [p['page'], b['id']]
            x, y, bw, bh = b['pt']
            if None in b['pt']:
                flags.append([*key, 'unresolved geometry'])
                continue
            if min(x, y, w-x-bw, h-y-bh) < -0.5:
                flags.append([*key, 'outside canvas'])
            for q, u, v, a, c in seen:
                if min(x+bw, u+a)-max(x, u) > 1 and min(y+bh, v+c)-max(y, v) > 1:
                    flags.append([*key, 'box intersection', q])
            seen.append((b['id'], x, y, bw, bh))
    return {'pptx': stamp(path), 'flags_page_shape': flags, 'pages': d['slides'],
            'limits': 'Top-level axis-aligned content boxes only; not a visual pass.'}


def render(deck, folder):
    exe = shutil.which('soffice') or shutil.which('libreoffice')
    require(exe, 'no LibreOffice; use a real Office export tool or report partial')
    dest = Path(folder).resolve()
    dest.mkdir(parents=True, exist_ok=True)
    require(not any(dest.iterdir()), 'use empty render directory to avoid stale previews')
    with tempfile.TemporaryDirectory(dir=dest) as profile:
        cmd = [exe, '-env:UserInstallation='+Path(profile).as_uri(), '--headless', '--convert-to',
               'pdf:impress_pdf_Export', '--outdir', str(dest), str(Path(deck).resolve())]
        subprocess.run(cmd, check=True, timeout=100)
    pdf = dest/(Path(deck).stem+'.pdf')
    require(pdf.is_file() and pdf.read_bytes().startswith(b'%PDF-'), 'PDF export missing or invalid')
    raster = shutil.which('pdftoppm')
    if raster:
        subprocess.run([raster, '-png', '-r', '110', str(pdf), str(dest/'p')], check=True, timeout=90)
    record = verify_pdf(deck, pdf)
    record.update(renderer=exe, raster=raster, png_count=len(list(dest.glob('p-*.png'))))
    write(dest/'render.json', record)


def verify_pdf(deck, pdf):
    from pypdf import PdfReader
    reader = PdfReader(str(pdf))
    slides = scan(deck)['slides']
    issues = []
    details = []
    if len(slides) != len(reader.pages):
        issues.append('PDF page count mismatch')
    for s, pg in zip(slides, reader.pages):
        text = ''.join((pg.extract_text() or '').split())
        fragments = []
        for b in s['shapes']:
            fragments.extend(b.get('text', '').splitlines())
            fragments.extend(t for row in b.get('table', []) for t in row)
        missing = [t for t in fragments if t.strip() and ''.join(t.split()) not in text]
        res = pg.get('/Resources', {})
        res = res.get_object() if res else {}
        fonts = res.get('/Font')
        names = sorted({str(f.get_object().get('/BaseFont')) for f in fonts.get_object().values()}) if fonts else []
        if missing or not text:
            issues.append(f"p{s['page']} text mismatch or no extractable text")
        details.append({'page': s['page'], 'fonts_in_pdf': names, 'missing_text_candidates': missing})
    return dict(deck=stamp(deck), pdf=stamp(pdf), pages=len(reader.pages), issues=issues, checks=details,
                status='visual_review_required', limits='Text layer may differ; verify images, clipping and glyphs visually.')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest='action', required=True)
    for cmd, names in {'scan': 'pptx report', 'lint': 'pptx report', 'build': 'plan pptx report',
                       'render': 'pptx folder', 'pdf': 'pptx pdf report'}.items():
        c = sub.add_parser(cmd)
        for name in names.split():
            c.add_argument(name)
    a = cli.parse_args()
    if a.action == 'render':
        render(a.pptx, a.folder)
        return
    require(not Path(a.report).exists(), 'report path exists')
    if a.action == 'build':
        require(Path(a.pptx).resolve() != Path(a.report).resolve(), 'report must be a separate file')
        record = build(load(a.plan), a.pptx)
    elif a.action == 'pdf':
        record = verify_pdf(a.pptx, a.pdf)
    else:
        record = (scan if a.action == 'scan' else lint)(a.pptx)
    write(a.report, record)
    print(a.report)


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        sys.exit(f'{type(exc).__name__}: {exc}')
