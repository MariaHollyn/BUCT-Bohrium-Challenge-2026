"""Map source shapes to destination placeholders, with explicit omissions."""
from pathlib import Path
import sys,copy
from deck import load,write,require,scan,stamp,build,Presentation,ST,read_notes

def migrate(source,plan,dest,assets):
    spec=copy.deepcopy(plan);src=Presentation(str(source));used=set();trace=[];warnings=[];all_content=set();paths=Path(assets)
    require(not paths.exists(),'use new working asset directory');paths.mkdir(parents=True)
    for i,slide in enumerate(src.slides,1):
        for s in slide.shapes:
            if not (s.is_placeholder and s.has_text_frame and not s.text.strip() and not s.has_table and not s.has_chart and s.shape_type not in (ST.PICTURE,ST.GROUP)):
                all_content.add((i,s.shape_id))
    for j,p in enumerate(spec['pages'],1):
        pg=p['source_page'];require(1<=pg<=len(src.slides),'invalid source page');orig=src.slides[pg-1];shapes={s.shape_id:s for s in orig.shapes};p['slots']={};p['media']=[];p['outline_levels']={}
        old_notes=read_notes(orig)
        # This is a source-derived field, not a plan override. The original
        # notes can already include references, timings and local line breaks.
        p.pop('_original_notes_text',None)
        if old_notes:
            if p.get('keep_notes',True):
                p['notes']=old_notes
                p['_original_notes_text']=old_notes
            else:require(p.get('notes_reason'),'justify changing existing speaker notes')
        title=shapes[p['source_title']];require(title.has_text_frame and title.text.strip(),'missing title')
        p['claim']=title.text;used.add((pg,title.shape_id));trace.append([pg,title.shape_id,j,'title'])
        for target,source_id in p['mapping'].items():
            s=shapes[source_id];idx=int(target);trace.append([pg,source_id,j,idx]);used.add((pg,source_id))
            if s.has_table:
                require(not any(c.is_merge_origin or c.is_spanned for row in s.table.rows for c in row.cells),'merged table needs native reconstruction')
                p['media'].append(dict(idx=idx,table=[[cell.text for cell in row.cells] for row in s.table.rows]))
            elif s.shape_type==ST.PICTURE or (s.is_placeholder and hasattr(s,'image')):
                require(not any([s.crop_left,s.crop_top,s.crop_right,s.crop_bottom,s.rotation]),'preserve source crop and rotation separately')
                file=paths/('asset-%s-%s.%s'%(pg,s.shape_id,s.image.ext));file.write_bytes(s.image.blob);p['media'].append(dict(idx=idx,image=str(file),alt=s.name))
            elif s.has_text_frame:
                require(not s._element.xpath('.//a:fld | .//a:hlinkClick | .//a:rPr[@baseline]'),'protect links, superscripts and fields manually')
                p['slots'][str(idx)]=[a.text for a in s.text_frame.paragraphs if a.text.strip()]
                p['outline_levels'][str(idx)]=[a.level for a in s.text_frame.paragraphs if a.text.strip()]
                warnings.append([pg,source_id,'paragraph levels preserved; inspect emphasis, indent style and line breaks'])
            else:raise ValueError('chart, group or embedded object requires native reconstruction')
    omitted={(e['page'],e['id']) for e in spec.get('omit',[]) if e.get('reason','').strip()}
    require(omitted.isdisjoint(used) and omitted==all_content-used,'unmapped or incorrectly omitted: '+repr((all_content-used)^omitted))
    report=build(spec,dest);report.update(source=stamp(source),trace=trace,omissions=spec.get('omit',[]),review=warnings)
    return report
if __name__=='__main__':write(sys.argv[5],migrate(sys.argv[1],load(sys.argv[2]),sys.argv[3],sys.argv[4]))
