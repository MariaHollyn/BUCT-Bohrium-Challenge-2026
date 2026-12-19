"""Export from make_figure and measure the finished file, not the requested settings."""
import json,sys,math,re,runpy,io,warnings,shutil,subprocess,uuid,os
from pathlib import Path

def visible_variation(im):
    """Check variation between pixels, not between channels of the same pixel."""
    from PIL import Image
    if 'A' in im.getbands() or 'transparency' in im.info:
        rgba=im.convert('RGBA')
        # White artwork on transparency can be meaningful on a dark backdrop.
        for shade in (255,0):
            background=Image.new('RGBA',im.size,(shade,shade,shade,255))
            background.alpha_composite(rgba)
            if any(lo!=hi for lo,hi in background.getextrema()[:3]):return True
        return False
    return any(lo!=hi for lo,hi in im.convert('RGB').getextrema())

def poppler_pdf(path):
    """Use Poppler as an offline fallback; do not infer paths or fonts from pixels."""
    from PIL import Image
    info,render=shutil.which('pdfinfo'),shutil.which('pdftoppm')
    if not info or not render:raise FileNotFoundError('missing pdfinfo or pdftoppm')
    path=Path(path).resolve(); tmp=path.parent/('pdf-check-'+uuid.uuid4().hex)
    tmp.mkdir(); infofile=tmp/'page.txt'; bitmap=tmp/'view.png'
    try:
        with infofile.open('xb') as fp:
            subprocess.run([info,'-box',str(path)],check=True,timeout=25,stdout=fp,
                           stderr=subprocess.DEVNULL,env={**os.environ,'LC_ALL':'C'})
        raw=infofile.read_text(encoding='utf8',errors='replace')
        if not re.search(r'^Pages:\s+1\s*$',raw,re.M):raise ValueError('expected one PDF page')
        dimensions=re.search(r'^Page size:\s+([\d.]+)\s+x\s+([\d.]+)\s+pts',raw,re.M)
        rotation=re.search(r'^Page rot:\s+(-?\d+)',raw,re.M)
        if not dimensions or not rotation:raise ValueError('unknown PDF page geometry')
        w,h=map(float,dimensions.groups())
        if int(rotation[1])%180:w,h=h,w
        subprocess.run([render,'-f','1','-l','1','-singlefile','-scale-to','1600','-png',
                        str(path),str(tmp/'view')],check=True,timeout=40,
                       stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        with Image.open(bitmap) as im:
            im.load();nonblank=visible_variation(im)
        return dict(decoded=True,nonblank=nonblank,width_mm=w*25.4/72,height_mm=h*25.4/72,
                    renderer='Poppler',page_rotation=int(rotation[1]),pages=1)
    finally:
        for f in (infofile,bitmap):
            if f.resolve().parent==tmp and f.is_file() and not f.is_symlink():f.unlink()
        if tmp.parent==path.parent and not any(tmp.iterdir()):tmp.rmdir()

def eps_read(path):
    s=path.read_bytes().decode('latin1');box=re.findall(r'^%%(?:HiRes)?BoundingBox:\s*([-+.\d]+)\s+([-+.\d]+)\s+([-+.\d]+)\s+([-+.\d]+)',s,re.M)
    if not s.startswith('%!PS-Adobe') or not box:raise ValueError('missing EPS signature or box')
    x,y,a,b=map(float,box[-1]);return dict(format='EPS',width_mm=(a-x)*25.4/72,height_mm=(b-y)*25.4/72,has_paths=bool(re.search(r'(?m)^[-.\d]+ [-.\d]+ (?:m|moveto)\b',s)),font_types=sorted(set(re.findall(r'/FontType\s+(\d+)',s))),raster_operators=len(re.findall(r'\b(?:colorimage|image|imagemask)\b',s)))

def eps_preview(path,measurements):
    """Render the actual exported EPS, or explicitly leave the check unresolved."""
    from PIL import Image
    exe=next((shutil.which(k) for k in ('gs','gswin64c','gswin32c') if shutil.which(k)),None)
    if not exe:raise FileNotFoundError('Ghostscript is not installed')
    w,h=measurements['width_mm'],measurements['height_mm']
    if not (0<w<=1500 and 0<h<=1500):raise ValueError('EPS box is outside the preview limit')
    src=Path(path).resolve();tmp=src.parent/('eps-check-'+uuid.uuid4().hex);tmp.mkdir()
    try:
        command=[exe,'-q','-dSAFER','-dBATCH','-dNOPAUSE','-dEPSCrop','-sDEVICE=png16m',
                 '-r108','-sOutputFile=page-%d.png','-f',str(src)]
        done=subprocess.run(command,cwd=tmp,timeout=35,check=True,stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,env={k:v for k,v in os.environ.items() if k not in ('GS_OPTIONS','GS_LIB')})
        frames=list(tmp.glob('page-*.png'))
        if len(frames)!=1:raise ValueError('expected exactly one rendered EPS page')
        with Image.open(frames[0]) as im:
            im.load()
            if abs(im.width-w*108/25.4)>4 or abs(im.height-h*108/25.4)>4:
                raise ValueError('rendered size differs from EPS box')
            return dict(decoded=True,nonblank=visible_variation(im),renderer='Ghostscript',
                        render_exit=done.returncode,render_args=command[1:-1],preview_pixels=list(im.size))
    finally:
        for f in tmp.glob('page-*.png'):
            if f.resolve().parent==tmp and f.is_file() and not f.is_symlink():f.unlink()
        if tmp.parent==src.parent and not any(tmp.iterdir()):tmp.rmdir()

def measure(path,fmt):
    m={'size_bytes':path.stat().st_size};notes=[]
    if fmt=='TIFF':
        from PIL import Image
        with Image.open(path) as im:
            im.load()
            if im.format!='TIFF':raise ValueError('not a TIFF')
            tags=im.tag_v2;unit=tags.get(296)
            m.update(format=im.format,width_px=im.width,height_px=im.height,color_mode=im.mode,
                     compression=im.info.get('compression'),resolution_unit=unit,frames=im.n_frames,
                     transparent='A' in im.getbands() and im.getchannel('A').getextrema()[0]<255,
                     decoded=True,nonblank=visible_variation(im))
            bits=tags.get(258)
            if bits is not None:
                bits=list(bits) if isinstance(bits,(tuple,list)) else [bits]
                m['bits_per_sample']=bits[0] if len(set(bits))==1 else bits
            if im.n_frames!=1:notes.append('multiple TIFF frames; only frame 1 inspected')
            if unit in (2,3) and 282 in tags and 283 in tags:
                dx,dy=(float(tags[k])*(2.54 if unit==3 else 1.0) for k in (282,283))
                if all(math.isfinite(v) and v>0 for v in (dx,dy)):
                    m.update(dpi_x=dx,dpi_y=dy,dpi=dx if dx==dy else [dx,dy],
                             width_mm=im.width*25.4/dx,height_mm=im.height*25.4/dy)
    elif fmt=='PDF':
        if not path.read_bytes().startswith(b'%PDF-'):raise ValueError('invalid PDF signature')
        m['format']='PDF'
        try:
            import fitz
            with fitz.open(path) as doc:
                if len(doc)!=1:raise ValueError('expected a single page')
                page=doc[0];pix=page.get_pixmap();fonts=page.get_fonts();paths=page.get_drawings();widths=[v['width'] for v in paths if v.get('color') and v.get('width') is not None]
                from PIL import Image
                rgb=Image.frombytes('RGB',(pix.width,pix.height),pix.samples)
                m.update(decoded=True,nonblank=visible_variation(rgb),renderer='PyMuPDF',pages=1,width_mm=page.rect.width*25.4/72,height_mm=page.rect.height*25.4/72,has_paths=bool(paths),images=len(page.get_images()),fonts=[v[3] for v in fonts])
                if fonts:m['fonts_embedded']=all(bool(doc.extract_font(v[0])[3]) for v in fonts)
                if widths:m['min_linewidth_pt']=min(widths)
        except ImportError:
            try:m.update(poppler_pdf(path))
            except (OSError,ValueError,subprocess.SubprocessError) as exc:
                notes.append('PDF rendering unavailable or invalid: '+str(exc))
    else:
        m.update(eps_read(path))
        try:m.update(eps_preview(path,m))
        except (OSError,ValueError,subprocess.SubprocessError) as exc:
            notes.append('EPS DSC metadata only; rendering unverified: '+str(exc))
    return m,notes

def evaluate(req,m):
    checks={};aliases={'max_file_size_bytes':'size_bytes','max_bytes':'size_bytes','min_dpi':'dpi','color_space':'color_mode','min_line_width_pt':'min_linewidth_pt','embed_fonts':'fonts_embedded','preserve_vector':'has_paths','allow_transparency':'transparent'}
    for k,v in req.items():
        if k in ('file_name','tolerance_mm','dpi_tolerance','description','title'):continue
        f=aliases.get(k,k);a=m.get(f);ok=False
        if f=='dpi':
            axes=[m.get('dpi_x'),m.get('dpi_y')]
            a=None if None in axes else (axes[0] if axes[0]==axes[1] else axes)
            targets=v if isinstance(v,(list,tuple)) else [v,v]
            if a is not None and len(targets)==2:
                if k=='min_dpi':ok=all(q+1e-6>=float(t) for q,t in zip(axes,targets))
                else:ok=all(abs(q-float(t))<=float(req.get('dpi_tolerance',.01)) for q,t in zip(axes,targets))
        elif a is not None:
            if f in ('width_mm','height_mm'):ok=abs(float(a)-float(v))<=float(req.get('tolerance_mm',.1))
            elif k.startswith('max_'):ok=float(a)<=float(v)
            elif k.startswith('min_'):ok=float(a)+1e-6>=float(v)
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
    name=req['file_name'];fmt=str(req.get('format',Path(name).suffix[1:])).upper()
    if fmt=='TIF':fmt='TIFF'
    if fmt not in ('TIFF','EPS','PDF') or name!=Path(name).name or name!=PureWindowsPath(name).name or Path(name).suffix.lower() not in ({'.tif','.tiff'} if fmt=='TIFF' else {'.'+fmt.lower()}):raise ValueError('unsupported or inconsistent file_name')
    target=out/name;req['format']=fmt
    if target.is_symlink() or (out/'preflight.json').is_symlink():raise ValueError('refuse symlink')
    notes=[];hints={};m={};caught=[]
    with mpl.rc_context({'pdf.fonttype':42,'ps.fonttype':42,'savefig.bbox':None}), warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always');fig=runpy.run_path(str(script),run_name='artwork_source')['make_figure']()
        try:
            w=float(req.get('width_mm',fig.get_figwidth()*25.4));h=float(req.get('height_mm',fig.get_figheight()*25.4));dpi=float(req.get('dpi',req.get('min_dpi',300)))
            if not all(math.isfinite(z) and z>0 for z in (w,h,dpi)) or w*h*(dpi/25.4)**2>100000000:raise ValueError('unsafe or invalid canvas size')
            if fmt=='TIFF':
                # Choose the nearest realizable pixel grid before rendering. No interpolation.
                nx,ny=round(w*dpi/25.4),round(h*dpi/25.4)
                if min(nx,ny)<1 or nx*ny>100000000:raise ValueError('invalid requested pixel grid')
                hints['requested_pixel_grid']=[nx,ny]
                hints['quantization_mm']=[nx*25.4/dpi-w,ny*25.4/dpi-h]
                fig.set_size_inches((nx+1e-7)/dpi,(ny+1e-7)/dpi,forward=True)
            else:fig.set_size_inches(w/25.4,h/25.4,forward=True)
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
                    if mode!='RGBA' and 'A' in im.getbands():
                        matte=Image.new('RGBA',im.size,'white');matte.alpha_composite(im.convert('RGBA'))
                        rendered=matte.convert(mode)
                    else:rendered=im.convert(mode)
                    rendered.save(target,format='TIFF',compression=req.get('compression','tiff_lzw'),dpi=(dpi,dpi))
            else:fig.savefig(target,format=fmt.lower(),dpi=dpi,transparent=transparent)
            m,extra=measure(target,fmt);notes+=extra
            if fmt=='TIFF' and [m['width_px'],m['height_px']]!=hints['requested_pixel_grid']:
                notes.append('exported pixel grid differs from planned canvas; inspect savefig settings')
        finally:plt.close(fig)
    notes.extend(sorted({str(v.message) for v in caught if 'Glyph' in str(v.message)}));checks=evaluate(req,m)
    for key in ('decoded','nonblank'):
        if key not in checks:checks[key]=dict(required=True,measured=m.get(key),**{'pass':m.get(key) is True})
    checks['file_name']={'required':name,'measured':target.name,'pass':target.is_file() and target.name==name}
    report={'file_name':name,'checks':checks,'measurements':m,'source_hints':hints,'review':notes,'all_pass':bool(checks) and all(x['pass'] for x in checks.values()) and not notes,'scope':'machine checks only; verify glyphs, rendering, clipping and native image resolution separately'}
    (out/'preflight.json').write_text(json.dumps(report,ensure_ascii=False,allow_nan=False,indent=2),encoding='utf-8')
    return report

if __name__=='__main__':run(*sys.argv[1:])
