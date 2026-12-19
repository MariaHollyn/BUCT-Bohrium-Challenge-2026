"""Export from make_figure and measure the finished file, not the requested settings."""
import json,sys,math,re,runpy,io,warnings
from pathlib import Path

def eps_read(path):
    s=path.read_bytes().decode('latin1');box=re.findall(r'^%%(?:HiRes)?BoundingBox:\s*([-+.\d]+)\s+([-+.\d]+)\s+([-+.\d]+)\s+([-+.\d]+)',s,re.M)
    if not s.startswith('%!PS-Adobe') or not box:raise ValueError('missing EPS signature or box')
    x,y,a,b=map(float,box[-1]);return dict(format='EPS',width_mm=(a-x)*25.4/72,height_mm=(b-y)*25.4/72,has_paths=bool(re.search(r'(?m)^[-.\d]+ [-.\d]+ (?:m|moveto)\b',s)),font_types=sorted(set(re.findall(r'/FontType\s+(\d+)',s))),raster_operators=len(re.findall(r'\b(?:colorimage|image|imagemask)\b',s)))

def measure(path,fmt):
    m={'size_bytes':path.stat().st_size};notes=[]
    if fmt=='TIFF':
        from PIL import Image
        with Image.open(path) as im:
            im.load();dpi=im.info.get('dpi');m.update(format=im.format,width_px=im.width,height_px=im.height,color_mode=im.mode,compression=im.info.get('compression'),transparent='A' in im.getbands() and im.getchannel('A').getextrema()[0]<255,decoded=True)
            if dpi and min(dpi)>0 and im.tag_v2.get(296) in (2,3):m.update(dpi=float(min(dpi)),width_mm=im.width*25.4/dpi[0],height_mm=im.height*25.4/dpi[1])
            m['nonblank']=any(lo!=hi for lo,hi in im.convert('RGB').getextrema())
    elif fmt=='PDF':
        if not path.read_bytes().startswith(b'%PDF-'):raise ValueError('invalid PDF signature')
        m['format']='PDF'
        try:
            import fitz
            with fitz.open(path) as doc:
                if len(doc)!=1:raise ValueError('expected a single page')
                page=doc[0];pix=page.get_pixmap();fonts=page.get_fonts();paths=page.get_drawings();widths=[v['width'] for v in paths if v.get('color') and v.get('width') is not None]
                m.update(decoded=True,nonblank=min(pix.samples)!=max(pix.samples),width_mm=page.rect.width*25.4/72,height_mm=page.rect.height*25.4/72,has_paths=bool(paths),images=len(page.get_images()),fonts=[v[3] for v in fonts])
                if fonts:m['fonts_embedded']=all(bool(doc.extract_font(v[0])[3]) for v in fonts)
                if widths:m['min_linewidth_pt']=min(widths)
        except ImportError:notes.append('PyMuPDF unavailable; PDF render, page box and fonts unknown')
    else:
        m.update(eps_read(path));notes.append('EPS DSC metadata only; inspect actual rendering separately')
    return m,notes

def evaluate(req,m):
    checks={};aliases={'max_file_size_bytes':'size_bytes','max_bytes':'size_bytes','min_dpi':'dpi','color_space':'color_mode','min_line_width_pt':'min_linewidth_pt','embed_fonts':'fonts_embedded','preserve_vector':'has_paths','allow_transparency':'transparent'}
    for k,v in req.items():
        if k in ('file_name','tolerance_mm','dpi_tolerance','description','title'):continue
        f=aliases.get(k,k);a=m.get(f);ok=False
        if a is not None:
            if f in ('width_mm','height_mm'):ok=abs(float(a)-float(v))<=float(req.get('tolerance_mm',.1))
            elif k.startswith('max_'):ok=float(a)<=float(v)
            elif k.startswith('min_'):ok=float(a)+1e-6>=float(v)
            elif f=='dpi':ok=abs(float(a)-float(v))<=float(req.get('dpi_tolerance',.01))
            elif k=='allow_transparency':ok=bool(v) or not a
            elif isinstance(v,str):ok=str(a).casefold()==v.casefold()
            else:ok=a==v
        checks[k]={'required':v,'measured':a,'pass':bool(ok)}
    return checks

def run(reqfile,script,directory):
    import matplotlib as mpl
    mpl.use('Agg');import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D
    from pathlib import PureWindowsPath
    req=json.loads(Path(reqfile).read_text(encoding='utf-8-sig'));out=Path(directory);out.mkdir(exist_ok=True,parents=True)
    name=req['file_name'];fmt=str(req.get('format',Path(name).suffix[1:])).upper().replace('TIF','TIFF') if str(req.get('format',Path(name).suffix[1:])).upper()=='TIF' else str(req.get('format',Path(name).suffix[1:])).upper()
    if fmt not in ('TIFF','EPS','PDF') or name!=Path(name).name or name!=PureWindowsPath(name).name or Path(name).suffix.lower() not in ({'.tif','.tiff'} if fmt=='TIFF' else {'.'+fmt.lower()}):raise ValueError('unsupported or inconsistent file_name')
    target=out/name;req['format']=fmt
    if target.is_symlink() or (out/'preflight.json').is_symlink():raise ValueError('refuse symlink')
    notes=[];hints={};m={};caught=[]
    with mpl.rc_context({'pdf.fonttype':42,'ps.fonttype':42,'savefig.bbox':None}), warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always');fig=runpy.run_path(str(script),run_name='artwork_source')['make_figure']()
        try:
            w=float(req.get('width_mm',fig.get_figwidth()*25.4));h=float(req.get('height_mm',fig.get_figheight()*25.4));dpi=float(req.get('dpi',req.get('min_dpi',300)))
            if not all(math.isfinite(z) and z>0 for z in (w,h,dpi)) or w*h*(dpi/25.4)**2>100000000:raise ValueError('unsafe or invalid canvas size')
            fig.set_size_inches(w/25.4,h/25.4,forward=True)
            lower=req.get('min_linewidth_pt',req.get('min_line_width_pt'))
            if lower is not None:
                for artist in fig.findobj(match=Line2D):
                    if artist.get_linewidth()>0:artist.set_linewidth(max(float(lower),artist.get_linewidth()))
            fig.canvas.draw();bbox=fig.get_tightbbox(fig.canvas.get_renderer());hints['source_bbox_inches']=list(map(float,bbox.extents)) if bbox is not None else None
            if bbox is not None and (bbox.xmin<-.001 or bbox.ymin<-.001 or bbox.xmax>fig.get_figwidth()+.001 or bbox.ymax>fig.get_figheight()+.001):notes.append('source artists may extend beyond fixed canvas; review margins')
            transparent=bool(req.get('transparent',False));source_images=[list(x.get_array().shape) for ax in fig.axes for x in ax.images];hints['source_images']=source_images
            if fmt=='TIFF':
                from PIL import Image
                buf=io.BytesIO();fig.savefig(buf,format='png',dpi=dpi,transparent=transparent);buf.seek(0)
                with Image.open(buf) as im:
                    mode=req.get('color_mode',req.get('color_space','RGBA' if transparent else 'RGB'))
                    if mode not in ('L','RGB','CMYK','RGBA'):raise ValueError('unsupported mode; inspect requested color profile')
                    im.convert(mode).save(target,format='TIFF',compression=req.get('compression','tiff_lzw'),dpi=(dpi,dpi))
            else:fig.savefig(target,format=fmt.lower(),dpi=dpi,transparent=transparent)
            m,extra=measure(target,fmt);notes+=extra
        finally:plt.close(fig)
    notes.extend(sorted({str(v.message) for v in caught if 'Glyph' in str(v.message)}));checks=evaluate(req,m)
    for key in ('decoded','nonblank'):
        if key not in checks:checks[key]=dict(required=True,measured=m.get(key),**{'pass':m.get(key) is True})
    checks['file_name']={'required':name,'measured':target.name,'pass':target.is_file() and target.name==name}
    report={'file_name':name,'checks':checks,'measurements':m,'source_hints':hints,'review':notes,'all_pass':bool(checks) and all(x['pass'] for x in checks.values()) and not notes,'scope':'machine checks only; verify glyphs, rendering, clipping and native image resolution separately'}
    (out/'preflight.json').write_text(json.dumps(report,ensure_ascii=False,allow_nan=False,indent=2),encoding='utf-8')
    return report

if __name__=='__main__':run(*sys.argv[1:])
