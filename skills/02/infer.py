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
    res['alpha']=alpha
    if p.get('mean_ci') is True:
        for label,values in buckets.items():
            n=len(values);se=st.stdev(values)/math.sqrt(n) if n>=2 else None
            center=st.mean(values);span=float(stats.t.isf(alpha/2,n-1))*se if se else None
            res['by_group'][label].update(mean_se=se,mean_ci=[center-span,center+span] if span is not None else None,
                mean_ci_note='pointwise Student interval for independent observations' if span is not None else 'unavailable: n<2 or constant data')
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
            if len(buckets)>1:
                strata={};opposed=[]
                for label in buckets:
                    members=[v for v in data if v['group']==label]
                    xs=[v['x'] for v in members];ys=[v['y'] for v in members]
                    row={'n':len(members),'r':None,'evidence_records':[v['record_no'] for v in members]}
                    if len(xs)<3 or min(len(set(xs)),len(set(ys)))<2:
                        row['reason']='n<3 or no variation'
                    else:
                        coef=float((stats.pearsonr if method=='pearson' else stats.spearmanr)(xs,ys)[0])
                        if math.isfinite(coef):
                            row['r']=coef
                            if coef*res['r']<0:opposed.append(label)
                        else:row['reason']='nonfinite estimate'
                    strata[label]=row
                res.update(within_group_association=strata,opposite_sign_groups=opposed,
                    grouping_note='Descriptive stratified check, no stratum-level tests. Sign differences are a sensitivity flag, not evidence of a causal mechanism.')
    else: raise ValueError('unsupported method; write a task-specific extension, do not substitute a different test')
    return res

def interpretation(s,p,data):
    def f(x):return '未估计' if x is None else format(x,'.7g')
    def bounds(v):return '未估计' if v is None else '['+f(v[0])+', '+f(v[1])+']'
    def prob(v):return '数值下溢，非精确零' if v==0 else f(v)
    method=s['method'];unit=s.get('unit') or '单位未指定';alpha=s.get('alpha',.05)
    lines=['# '+str(p['y'])+'：统计结果与解释','',f'分析记录 {len(data)} 条；方法 {method}；响应单位 {unit}。',
           '设计：'+str(p.get('design') or '仅描述，不作总体推断。'),'样本量为进入本次计算的记录数；分母与排除见 flow.json。','']
    for name,row in s['by_group'].items():
        note=f"- {name}：n={row['n']}，均值 {f(row['mean'])}，样本标准差 {f(row['sd'])}，中位数 {f(row['median'])}，四分位区间 {bounds([row['q25'],row['q75']])}。"
        if 'mean_ci' in row:note+=f" 均值的 {(1-alpha)*100:g}% 逐组 t 区间 {bounds(row['mean_ci'])}。"
        lines.append(note)
    lines+=['','## 估计与边界','']
    if method in ('paired','welch'):
        for row in s.get('contrasts',[s]):
            which=str(row['left'])+' − '+str(row['right']) if method=='welch' else str(p['x'])+' − '+str(p['y'])
            msg=f"{which}：均差 {f(row['difference'])} {unit}。"
            if 'pointwise_ci' not in row:lines.append(msg+' 标准误为零，无法给出常规 t 推断。');continue
            ci=row['pointwise_ci'];direction='区间跨越或触及零，不能证明无差异' if ci[0]<=0<=ci[1] else ('区间全为正' if ci[0]>0 else '区间全为负')
            msg+=f" {(1-alpha)*100:g}% 逐对区间 {bounds(ci)} {unit}，{direction}；t={f(row['t'])}，df={f(row['df'])}，双侧 p={prob(row['p_two_sided'])}。"
            if method=='welch':msg+=f" Holm p={prob(row['holm_p'])}；合并尺度 Hedges g={f(row['hedges_g_pooled'])}。"
            else:msg+=' 配对 dz='+f(row['paired_dz'])+'。'
            lines.append(msg)
        lines.append('区间针对原量纲的均差，不是个体范围。多组比较按预设检验族解释校正 p，区间未做同时覆盖调整。')
    elif method in ('pearson','spearman'):
        lines.append(f"合并相关系数 {f(s['r'])}，双侧 p={prob(s['p_two_sided'])}。"+(f" {(1-alpha)*100:g}% 区间 {bounds(s['ci'])}。" if 'ci' in s else ''))
        for g,v in s.get('within_group_association',{}).items():lines.append(f"- {g}，组内 n={v['n']}，相关系数 {f(v['r'])}。"+(' 样本不足或常量。' if v['r'] is None else ''))
        if s.get('opposite_sign_groups'):lines.append('组内与总体方向不一致：'+'、'.join(s['opposite_sign_groups'])+'。请检查分层构成，不能把总体趋势直接推广到组内。')
        lines.append('组内计算是描述性核查，不构成额外显著性检验。相关不能解释为因果。')
        if method=='spearman':lines.append('秩相关 p 为渐近近似；小样本或大量并列值需按设计另核对置换分布。')
    elif method=='anova':lines.append(f"F{tuple(s['df'])}={f(s['F'])}，p={prob(s['p'])}，η²={f(s['eta_squared'])}；总体检验不定位具体组对。")
    elif method=='kruskal':lines.append(f"H={f(s['H'])}，df={s['df']}，p={prob(s['p'])}。比较的是秩分布，不能无条件解释为中位数差。")
    else:lines.append('描述性统计未检验组间差异。')
    lines+=['','来源：used.csv 与 statistics.json；异常标记不等于自动剔除。实际重要性应按事先约定的领域阈值评估。']
    return '\n'.join(lines)+'\n'

if __name__=='__main__':
    p,c,r,o=begin();data=extract(c,r,p,o);result=analyze(data,p);write(o,'statistics.json',result)
    (o/'interpretation.md').write_text(interpretation(result,p,data),encoding='utf8')
