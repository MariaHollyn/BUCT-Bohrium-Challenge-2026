"""Estimate-first numerical helpers; never select the hypothesis from a p value."""
import math,statistics as st
from collections import defaultdict
from itertools import combinations
from ledger import begin,extract,write

def summary(a):
    a=sorted(a);n=len(a)
    def q(p):
        k=(n-1)*p;i=int(k);return a[i]+(a[min(i+1,n-1)]-a[i])*(k-i)
    lo,hi=q(.25),q(.75);span=hi-lo
    return dict(n=n,mean=st.mean(a),sd=st.stdev(a) if n>=2 else None,median=q(.5),q25=lo,q75=hi,min=a[0],max=a[-1],outside_tukey_fences=sum(x<lo-1.5*span or x>hi+1.5*span for x in a))

def groups(data,p):
    buckets=defaultdict(list)
    for row in data:buckets[row['group']].append(row['y'])
    return {g:buckets[g] for g in (p.get('groups') or sorted(buckets))}

def compare(a,b,alpha,paired=False):
    from scipy import stats
    if min(len(a),len(b))<2 or (paired and len(a)!=len(b)):raise ValueError('insufficient or unmatched sample')
    if paired:
        diff=[x-y for x,y in zip(a,b)];se=st.stdev(diff)/math.sqrt(len(diff));df=len(diff)-1;est=st.mean(diff)
    else:
        v,w=st.variance(a)/len(a),st.variance(b)/len(b);se=math.sqrt(v+w)
        df=(v+w)**2/(v*v/(len(a)-1)+w*w/(len(b)-1)) if se else None
        est=st.mean(a)-st.mean(b)
    if not se:return {'difference':est,'inference':None,'reason':'zero standard error'}
    t=est/se; margin=float(stats.t.isf(alpha/2,df))*se
    return dict(difference=est,se=se,df=df,t=t,p_two_sided=float(2*stats.t.sf(abs(t),df)),confidence=1-alpha,pointwise_ci=[est-margin,est+margin])

def analyze(data,p):
    buckets=groups(data,p);method=p.get('method','describe');alpha=float(p.get('alpha',.05))
    if not 0<alpha<1:raise ValueError('alpha out of range')
    res={'method':method,'outcome':p['y'],'unit':p.get('unit'),'by_group':{k:summary(v) for k,v in buckets.items()},'tukey_flags':'descriptive only; retained, linear quantiles','design':p.get('design')}
    if method=='describe':return res
    if not p.get('design'):raise ValueError('design must state unit of observation, independence and assumptions')
    import scipy
    from scipy import stats
    res['scipy']=scipy.__version__
    if method in ('welch','anova','kruskal'):
        if len(buckets)<2 or min(map(len,buckets.values()))<2:raise ValueError('need two or more groups with n>=2')
        res['diagnostics']={k:{'shapiro_p':float(stats.shapiro(a).pvalue) if 3<=len(a)<=5000 and len(set(a))>1 else None} for k,a in buckets.items()}
        lev=stats.levene(*buckets.values(),center='median')
        res['brown_forsythe_p']=float(lev.pvalue) if math.isfinite(lev.pvalue) else None
        if method=='welch':
            pairs=[]
            for g,h in combinations(buckets,2):pairs.append(dict(left=g,right=h,**compare(buckets[g],buckets[h],alpha)))
            for row in pairs:
                xg,yg=buckets[row['left']],buckets[row['right']]
                nx,ny=len(xg),len(yg);nu=nx+ny-2
                pooled=math.sqrt(((nx-1)*st.variance(xg)+(ny-1)*st.variance(yg))/nu)
                correction=math.exp(math.lgamma(nu/2)-.5*math.log(nu/2)-math.lgamma((nu-1)/2))
                row.update(n_left=nx,n_right=ny,hedges_g_pooled=correction*row['difference']/pooled if pooled else None)
            valid=[a for a in pairs if 'p_two_sided' in a];adj=0
            for i,a in enumerate(sorted(valid,key=lambda r:r['p_two_sided'])):
                adj=max(adj,(len(pairs)-i)*a['p_two_sided']);a['holm_p']=min(adj,1.)
            res['contrasts']=pairs;res['estimand']='left minus right mean, original units; pointwise CI, Holm over all pairs'
        elif method=='anova':
            all_y=[r['y'] for r in data];mu=st.mean(all_y);total=sum((v-mu)**2 for v in all_y)
            test=stats.f_oneway(*buckets.values())
            if not total or not math.isfinite(test.statistic):raise ValueError('undefined pooled ANOVA')
            res.update(F=float(test.statistic),df=[len(buckets)-1,len(data)-len(buckets)],p=float(test.pvalue),eta_squared=sum(len(a)*(st.mean(a)-mu)**2 for a in buckets.values())/total)
        else:
            test=stats.kruskal(*buckets.values());res.update(H=float(test.statistic),df=len(buckets)-1,p=float(test.pvalue),scope='rank distributions; not necessarily medians')
    elif method in ('paired','pearson','spearman'):
        if not p.get('x') or p['x']==p['y']:raise ValueError('two distinct fields required')
        if method=='paired':
            ux,uy=(str(p.get(k) or '').strip() for k in ('x_unit','unit'))
            if ux!=uy:raise ValueError('paired units differ or one is unspecified; convert before subtracting')
            if not ux and not p.get('verified_same_scale'):raise ValueError('paired scale not verified')
        a,b=([r[k] for r in data] for k in ('x','y'))
        if method=='paired':
            delta=[u-v for u,v in zip(a,b)]
            result=compare(a,b,alpha,True);sd=st.stdev(delta)
            res.update(direction='x minus y within rows; verify subject alignment',n_pairs=len(a),
                paired_dz=st.mean(delta)/sd if sd else None,
                difference_summary=summary(delta),diagnostics={'difference_shapiro_p':float(stats.shapiro(delta).pvalue) if sd and 3<=len(delta)<=5000 else None},**result)
        else:
            if len(a)<3 or min(len(set(a)),len(set(b)))<2:raise ValueError('too few pairs or constant variable')
            t=(stats.pearsonr if method=='pearson' else stats.spearmanr)(a,b)
            res.update(r=float(t[0]),p_two_sided=float(t[1]),n_pairs=len(a),scope='pooled association, not causality')
            if method=='pearson' and len(a)>3 and hasattr(t,'confidence_interval'):res.update(ci=list(map(float,t.confidence_interval(1-alpha))),confidence=1-alpha)
    else: raise ValueError('unsupported method; write a task-specific extension, do not substitute a different test')
    return res

if __name__=='__main__':
    p,c,r,o=begin();data=extract(c,r,p,o);write(o,'statistics.json',analyze(data,p))
