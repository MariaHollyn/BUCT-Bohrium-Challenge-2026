"""Patch a unique literal in a single editable text run, preserving all untouched OPC parts."""
from pathlib import Path
import sys,zipfile,copy
from deck import load,write,require,scan,stamp,package,ET,qn

def apply(source,ops,dest):
    require(not Path(dest).exists(),'choose a fresh output path')
    state=scan(source);before=package(source);edited={};changes=[]
    require(ops,'empty edit list')
    with zipfile.ZipFile(source) as z:
        require(not any(n.startswith('_xmlsignatures/') for n in z.namelist()),'signed presentation needs separate handling')
        for op in ops:
            pg=op['page'];require(1<=pg<=len(state['slides']),'bad page')
            part=state['slides'][pg-1]['part'].lstrip('/')
            if part not in edited:edited[part]=ET.fromstring(z.read(part),ET.XMLParser(resolve_entities=False,no_network=True))
            ns={'p':'http://schemas.openxmlformats.org/presentationml/2006/main','a':'http://schemas.openxmlformats.org/drawingml/2006/main'}
            target_cell=op.get('cell')
            if target_cell is not None:
                require(isinstance(target_cell,list) and len(target_cell)==2 and all(type(v) is int and v>=0 for v in target_cell),'cell must contain zero-based [row,column]')
                rows=edited[part].xpath('//p:graphicFrame[p:nvGraphicFramePr/p:cNvPr[@id=$sid]]/a:graphic/a:graphicData/a:tbl',sid=str(op['id']),namespaces=ns)
                require(len(rows)==1,'target is not a unique native table')
                trs=rows[0].xpath('./a:tr',namespaces=ns);ri,ci=target_cell
                require(ri<len(trs),'row out of bounds')
                cells=trs[ri].xpath('./a:tc',namespaces=ns)
                require(ci<len(cells),'column out of bounds');cell=cells[ci]
                require(cell.get('gridSpan','1')=='1' and cell.get('rowSpan','1')=='1' and all(cell.get(k,'0') in ('0','false') for k in ['vMerge','hMerge']),'merged cell needs manual review')
                require(not cell.xpath('.//a:fld | .//a:br',namespaces=ns),'field or split text in cell')
                if 'row_label' in op:
                    label=''.join(cells[0].xpath('./a:txBody/a:p/a:r/a:t/text()',namespaces=ns))
                    require(label==op['row_label'],'row label changed')
                shapes=[cell]
            else:
                shapes=edited[part].xpath('//p:sp[p:nvSpPr/p:cNvPr[@id=$sid]]',sid=str(op['id']),namespaces=ns)
                require(len(shapes)==1,'target is not a unique editable shape')
            old,new=op['before'],op['after'];require(old and new and old!=new and '\n' not in new and op['reason'].strip(),'need exact, justified single-run edit')
            path='./a:txBody/a:p' if target_cell is not None else './p:txBody/a:p'
            paragraphs=shapes[0].xpath(path,namespaces=ns)
            if target_cell is not None:
                require(len(paragraphs)==1,'multiline cell needs review')
                require(''.join(paragraphs[0].xpath('./a:r/a:t/text()',namespaces=ns))==old,'cell text changed or incomplete match')
            if 'paragraph_index' in op:
                pi=op['paragraph_index']
                require(type(pi) is int and 0<=pi<len(paragraphs),'paragraph index out of bounds')
                paragraphs=[paragraphs[pi]]
            nodes=[node for paragraph in paragraphs for node in paragraph.xpath('./a:r/a:t',namespaces=ns)]
            if 'run_index' in op:
                ri=op['run_index']
                require('paragraph_index' in op and type(ri) is int and 0<=ri<len(nodes),'run index out of bounds or missing paragraph')
                nodes=[nodes[ri]]
            require(not any(n.getparent().xpath('./a:rPr/a:hlinkClick | ./a:rPr/a:hlinkMouseOver',namespaces=ns) for n in nodes if old in (n.text or '')),'linked text requires explicit link review')
            require(sum((n.text or '').count(old) for n in nodes)==1,'missing, split or ambiguous literal; inspect scan and style boundaries')
            node=next(n for n in nodes if old in (n.text or ''));prev=node.text;node.text=prev.replace(old,new,1)
            changes.append(dict(op,part=part,original_run=prev,revised_run=node.text))
        with zipfile.ZipFile(dest,'x') as out:
            for f in z.infolist():
                data=ET.tostring(edited[f.filename],encoding='UTF-8',xml_declaration=True,standalone=True) if f.filename in edited else z.read(f)
                out.writestr(f,data)
    after=package(dest);delta=sorted(k for k,v in before.items() if after.get(k)!=v)
    require(set(before)==set(after) and set(delta)==set(edited),'unexpected part changes')
    check=scan(dest);require(len(check['slides'])==len(state['slides']),'page count changed')
    for op in changes:
        if op.get('cell') is None:continue
        ri,ci=op['cell'];after_slide=check['slides'][op['page']-1]
        target=[s for s in after_slide['shapes'] if s['id']==op['id'] and 'table' in s]
        require(len(target)==1 and target[0]['table'][ri][ci]==op['after'],'cell readback mismatch')
    return dict(source=stamp(source),output=stamp(dest),changes=changes,parts_changed=delta,all_other_parts_equal=True,status='render_and_review')
if __name__=='__main__':write(sys.argv[4],apply(sys.argv[1],load(sys.argv[2]),sys.argv[3]))
