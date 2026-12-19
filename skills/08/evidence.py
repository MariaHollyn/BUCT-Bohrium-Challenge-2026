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

def compare(plan,base):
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
    return {'timing':budget,'evidence':results,'review':[x['ref'] for x in results if x['status']!='located'],'scope':'text occurrence only; verify meaning, units, figures and uncertainty manually'}
if __name__=='__main__':
    f=Path(sys.argv[1]);result=compare(load(f),f.parent);write(sys.argv[2],result);sys.exit(1 if result['review'] else 0)
