"""Check a host-converted PDF against a pinned DeckForge run. Never change the deck."""
import argparse
import json
import shutil
import subprocess
from pathlib import Path
from PIL import Image
from df_common import load_json, save_json, sha256_file, find_pdftoppm
from df_finalize import build_result
from df_render import compare_pptx_pdf


def attach(folder,case_file,pdf,deck_digest,renderer,dpi):
    folder=Path(folder).resolve()
    deck=folder/'deck.pptx'
    if sha256_file(deck)!=deck_digest:
        raise ValueError('deck changed since export; convert the new deck')
    if not 48<=dpi<=240 or not renderer.strip():
        raise ValueError('supply renderer and dpi between 48 and 240')
    case=load_json(case_file)
    names=['result','plan','verification','build_report','source_digest','template_profile']
    old,plan,ver,build,digest,profile=[load_json(folder/(n+'.json')) for n in names]
    if old['case_id']!=case['case_id'] or old['run']['error'] or ver['status']=='fail':
        raise ValueError('case or structural check failed')
    comparison=compare_pptx_pdf(deck,Path(pdf),profile)
    if not comparison['consistent']:
        save_json(folder/'external-mismatch.json',comparison)
        raise ValueError('PDF comparison failed; see external-mismatch.json')
    poppler=find_pdftoppm()
    if not poppler:raise RuntimeError('pdftoppm required for the PNG set')
    preview=folder/('export-'+sha256_file(Path(pdf))[:12]);preview.mkdir(exist_ok=False)
    target=preview/'deck.pdf';shutil.copyfile(pdf,target)
    subprocess.run([poppler,'-png','-r',str(dpi),str(target),str(preview/'slide')],check=True,timeout=240)
    pages=sorted(preview.glob('slide-*.png'),key=lambda p:int(p.stem.split('-')[-1]))
    if len(pages)!=comparison['slide_count']:raise ValueError('missing PNG pages')
    for n,p in enumerate(pages,1):
        with Image.open(p) as image:
            dims=comparison['pages'][n-1]['page_size_pt']
            if image.format!='PNG' or any(abs(px-pt*dpi/72)>2 for px,pt in zip(image.size,dims)):
                raise ValueError('unexpected PNG dimensions')
            image.verify()
    if sha256_file(deck)!=deck_digest:raise ValueError('source changed during checks')
    report=dict(status='rendered',renderer=renderer,mode='external',png_backend='pdftoppm',dpi=dpi,
                pdf=target.name,png=[p.name for p in pages],pptx_sha256=deck_digest,pdf_sha256=sha256_file(target),
                png_sha256=[sha256_file(p) for p in pages],comparison=comparison,warnings=[],
                limits='Correspondence checks do not certify semantics, glyphs or placement. Inspect every page.')
    artifacts=dict(old['artifacts'],pdf=target.relative_to(folder).as_posix(),preview_dir=preview.name,
                   png=[p.relative_to(folder).as_posix() for p in pages],render_report='external-render.json')
    reviewed=plan.get('draft_meta',{}).get('reviewed') and not load_json(folder/'plan_check.json')['errors']
    exact_ok=not old['run']['exact_budget'] or old['run']['budget']==len(pages)
    status='complete_with_warnings' if reviewed and exact_ok else 'partial'
    result=build_result(case,old['case_id'],plan,digest,profile,build,ver,report,artifacts,len(pages),status)
    result['run']=dict(old['run'],render_mode='external')
    result['limits'].append({'kind':'visual_review','detail':report['limits']})
    save_json(folder/'external-render.json',report)
    save_json(folder/'result-before-export.json',old)
    save_json(folder/'result.json',result)
    return {'status':result['status'],'pages':len(pages),'matching':comparison['consistent'],
            'missing_titles':comparison['titles_missing'],'missing_numbers':comparison['slides_with_missing_numbers'],
            'missing_pictures':comparison['slides_with_unmatched_pictures'],'font_review':comparison['theme_fonts_not_found_in_pdf'],
            'pdf':artifacts['pdf'],'sha256':report['pdf_sha256']}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('folder','case','pdf','deck_sha256','renderer'):parser.add_argument(name)
    parser.add_argument('--dpi',type=int,default=96)
    a=parser.parse_args()
    print(json.dumps(attach(a.folder,a.case,a.pdf,a.deck_sha256,a.renderer,a.dpi),ensure_ascii=False))
