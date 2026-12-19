"""Trace paper claims to actual excerpts; locate omissions and ambiguous repeats."""
from pathlib import Path
import re,sys
from deck import load,write,require,stamp,timing

def numeric_edge(text, start, end):
    # A fragment of a larger, signed or decimal number is not an exact quotation.
    prev=text[:start];tail=text[end:]
    if text[start].isdigit() and re.search(r'(?:[0-9+−-]|\d[.,]|\d[eE])$',prev):return False
    if text[end-1].isdigit() and re.match(r'(?:[0-9%‰]|[.,]\d|[eE][+−-]?\d)',tail):return False
    return True

# Textual consistency warnings are not a substitute for an evidence review.
# Keep decimal precision, signs and case-sensitive units. Do not invent conversions.
_TOKEN = re.compile(r'(?<![\w.])([+−-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+−-]?\d+)?)\s*(%|‰|°C|°F|[A-Za-zµμΩ]+(?:[/·][A-Za-zµμΩ]+)*)(?![A-Za-zµμΩ])')

def quantities(text):
    for match in _TOKEN.finditer(str(text)):
        yield (match[1].replace('−','-'),match[2].replace('μ','µ'))

def visible_text(shapes):
    for obj in shapes:
        if obj.get('text'):yield 'shape:'+str(obj['id']),obj['text']
        for i,row in enumerate(obj.get('table',[])):
            for j,value in enumerate(row):yield f"cell:{obj['id']}:{i}:{j}",value
        yield from visible_text(obj.get('children',[]))

def check_quantities(pages,results,slides=None):
    review=[];audit=[]
    for n,page in enumerate(pages,1):
        sources={}
        for row in results:
            if row['slide']==n and row['status']=='located':
                for value in quantities(row['excerpt']):sources.setdefault(value,[]).append(row['ref'])
        content=[('claim',page['claim'])]
        for k,lines in page.get('slots',{}).items():content.extend(('slot:'+str(k),text) for text in lines)
        for m in page.get('media',[]):
            content.append(('caption',m.get('caption','')))
            for cells in m.get('table',[]):content.extend(('planned table',s) for s in cells)
        if slides is not None:content.extend(visible_text(slides[n-1]['shapes']))
        for location,text in content:
            for pair in quantities(text):
                refs=sources.get(pair,[])
                audit.append(dict(slide=n,location=location,quantity=pair[0],unit=pair[1],refs=refs,
                                  status='literal match' if refs else 'inspect'))
                if not refs:review.append(f'page {n} {location}: check {pair[0]} {pair[1]} against source')
    return audit,review

def compare(plan,base,deck_path=None):
    budget=timing(plan);results=[];cache={}
    def key(t):return ' '.join(t.replace('\u00ad','').split())
    for n,p in enumerate(plan['pages'],1):
        require(set(p['refs'])==set(p['evidence']),f'page {n}: locator set differs')
        for ref,entry in p['evidence'].items():
            f=base/entry['source'];pg=entry.get('page');raw=entry.get('quote','');excerpt=key(raw)
            require(excerpt and f.is_file(),f'page {n}: missing quote or file')
            if (f,pg) not in cache:
                if f.suffix.lower()=='.pdf':
                    require(type(pg)==int and pg>0,'PDF pages start at 1')
                    try:
                        from pypdf import PdfReader
                        text=PdfReader(str(f)).pages[pg-1].extract_text() or ''
                    except ImportError:
                        import fitz
                        with fitz.open(f) as doc:text=doc[pg-1].get_text()
                else:text=f.read_text(encoding='utf-8-sig')
                cache[f,pg]=key(text)
            text=cache[f,pg]
            candidates=[m.start() for m in re.finditer('(?='+re.escape(excerpt)+')',text)
                        if numeric_edge(text,m.start(),m.start()+len(excerpt))]
            hits=len(candidates);idx=candidates[0] if hits else -1
            results.append({'slide':n,'ref':ref,'source':stamp(f),'page':pg,'excerpt':raw,'matches':hits,'offset_normalized':idx,'candidate_offsets':candidates[:10],'nearby_text':text[max(0,idx-65):idx+len(excerpt)+65] if hits==1 else None,'status':'located' if hits==1 else 'inspect','claim':p['claim'],'limits':entry.get('limits','')})
    slides=None
    if deck_path is not None:
        from deck import scan
        slides=scan(deck_path)['slides']
        require(len(slides)==len(plan['pages']),'presentation and evidence plan have different page counts')
    audit,review=check_quantities(plan['pages'],results,slides)
    return {'timing':budget,'evidence':results,'quantities':audit,
            'deck_checked':stamp(deck_path) if slides is not None else None,
            'review':[x['ref'] for x in results if x['status']!='located']+review,
            'scope':'Literal number-unit consistency on the same page, not scientific validation. Verify bare numbers, plot text, units in column headers, derived quantities, diagrams, and meaning manually.'}
if __name__=='__main__':
    f=Path(sys.argv[1]);result=compare(load(f),f.parent,Path(sys.argv[3]) if len(sys.argv)>3 else None);write(sys.argv[2],result);sys.exit(1 if result['review'] else 0)
