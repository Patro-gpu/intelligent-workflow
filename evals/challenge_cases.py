"""Private development key. Recompute directly from Excel, without the Skill or its receipts."""
from __future__ import annotations

import pandas as pd

from evals.challenge_catalog import FILES, REPO_ROOT, FIRMS


def clean_iqr(x):
    a, b = x.quantile([.25,.75])
    return x[x.between(a-1.5*(b-a), b+1.5*(b-a))]


def clipped(x):
    return x.clip(*x.quantile([.05,.95]))


def references():
    cases = {}

    def read(section, i=0, **opts):
        return pd.read_excel(REPO_ROOT / "workspace/inputs" / FILES[section][i], **opts)

    def add(question, check, *values):
        status = "insufficient" if check is None else ("verified" if check else "contradicted")
        section.append(dict(question=question, reference=status, checks=[str(x) for x in values]))

    section = cases["B"] = []
    b = read("B")
    t, c = [b.orders[b.group == g] for g in [1,0]]
    m = b.groupby(["period","group"]).orders.mean().unstack()
    dif = m[1]-m[0]
    base = t.mean()-c.mean()
    add("工作日的每小时均单量相对非工作日高至少 6.5%，但绝对差还不到 12 单。", t.mean()/c.mean()>=1.065 and base<12, t.mean()/c.mean()-1, base)
    add("四个时段的均值差等权平均与直接合并小时记录求出的组间差相差不到 0.5 单。", abs(dif.mean()-base)<.5, dif.mean(),base)
    adj = (dif*b.groupby("period").size()).sum()/len(b)
    add("用全部记录各时段的小时数占比给两组统一加权后，工作日优势仍超过 11.4 单。", adj>11.4,adj)
    add("按组分别剔除 1.5 IQR 界外小时后，工作日平均订单仍多于非工作日。", clean_iqr(t).mean()>clean_iqr(c).mean(),clean_iqr(t).mean()-clean_iqr(c).mean())
    trim = t[t<=t.quantile(.99)].mean()-c[c<=c.quantile(.99)].mean()
    add("两组分别去掉严格高于本组 P99 的小时，均值差相对原值缩小超过 12%。", 1-trim/base>.12,trim,1-trim/base)
    add("把均值差换为中位数差，工作日的优势会超过原均值差的 2.5 倍。", t.median()-c.median()>2.5*base,t.median()-c.median(),base)
    share = b.orders[b.period=="12-18"].sum()/b.orders.sum()
    add("12–18 时段贡献了全样本至少四成订单，且是非工作日均单量最高的时段。",share>=.4 and m[0].idxmax()=="12-18",share,m[0].idxmax())
    add("工作日落后的时段恰有两个，且最大落后幅度超过其最大领先幅度。",(dif<0).sum()==2 and -dif.min()>dif.max(),dif.to_dict())
    top = b.orders.nlargest(len(b)//100).sum()/b.orders.sum()
    add("按订单量取全样本最高的 1% 小时（条数向下取整），其订单贡献占比超过 4.5%。",top>.045,top)
    add("全样本两端各按 5% 分位点缩尾后，小时订单均值比原值下降超过 3%。",clipped(b.orders).mean()/b.orders.mean()<.97,clipped(b.orders).mean(),b.orders.mean())
    add("样本工作日与非工作日的总体差异，扣除天气及季节的影响后仍至少有 10 单。",None,"缺天气、季节控制变量")
    add("非工作日每小时订单较少，因此非工作日每台可用车的小时周转率也更低。",None,"缺分组可用车时数")

    section = cases["E"] = []
    e = read("E")
    _, date, age, dist, stores, lat, lon, price = [e[k] for k in e]
    near = dist<=dist.median()
    many = stores>stores.median()
    young = age<=age.median()
    def gap(y, flag):
        return y[flag].mean()-y[~flag].mean()
    add("按捷运距离中位数分组，近组单价均值较远组溢价至少 57%（以远组为分母）。",price[near].mean()/price[~near].mean()>=1.57,price[near].mean()/price[~near].mean()-1)
    add("捷运距离与单价的 Pearson 相关绝对值比商店数与单价的相关绝对值高出 0.10 以上。",abs(dist.corr(price))-abs(stores.corr(price))>.10,dist.corr(price),stores.corr(price))
    gaps = [gap(price[z],many[z]) for z in [near,~near]]
    add("按距离分层后，两层的多店组相对少店组均价优势都不足未分层优势的一半。",max(gaps)<gap(price,many)/2,gaps,gap(price,many))
    gaps = [gap(price[z],young[z]) for z in [near,~near]]
    add("按距离分层后，近组的新房优势超过远组的两倍。新房指房龄不超过全样本中位数。",gaps[0]>2*gaps[1],gaps)
    add("去掉 IQR 界外单价后，单价均值比原均值降低至少 1%，但剔除比例小于 1%。",clean_iqr(price).mean()/price.mean()<=.99 and len(clean_iqr(price))>.99*len(e),clean_iqr(price).mean(),price.mean(),len(clean_iqr(price)))
    add("将两端各 5% 的单价缩尾，比剔除 IQR 界外单价更能降低均值。",clipped(price).mean()<clean_iqr(price).mean(),clipped(price).mean(),clean_iqr(price).mean())
    add("没有便利店的交易占比少于 16%，这组均价低于有便利店组。",(stores==0).mean()<.16 and gap(price,stores>0)>0,(stores==0).mean(),gap(price,stores>0))
    add("以每笔交易等权，单价中位数换算为每平方米后超过 11.6 万新台币。",price.median()/3.3>11.6,price.median()/3.3)
    add("按交易时间中位数分成前后两组，后组均价比前组高超过 7%。",price[date>date.median()].mean()/price[date<=date.median()].mean()>1.07,gap(price,date>date.median()),price[date<=date.median()].mean())
    add("按交易笔数等权，纬度与单价的 Pearson 相关比经度与单价的相关高至少 0.03。",lat.corr(price)-lon.corr(price)>=.03,lat.corr(price),lon.corr(price))
    add("近捷运组的每套平均成交总价比远组高至少 30%。",None,"缺面积或成交总价")
    add("按照距离分层就足以确定新增一家便利店会使附近房产单价上升。",None,"观察性关联，缺干预和识别条件")

    section = cases["P"] = []
    sheets = read("P",sheet_name=None)
    p = sheets["Sheet1"]
    y = p.PE
    cold = p.AT<=p.AT.median()
    wet = p.RH>p.RH.median()
    high = p.V>p.V.median()
    from collections import Counter
    rows = lambda df: Counter(df.itertuples(index=False,name=None))
    same = sum(rows(v)==rows(p) for v in sheets.values())
    assert same == 5
    add("把五张表按五个独立批次追加，去掉每张表首行后就有 47,840 条相互独立的新观测。",False,same,"五列联合计数相同")
    add("仅在 Sheet1 按全部五列去重，保留首次记录，会去掉超过 40 行，且均值变化小于 0.03 MW。",len(p)-len(p.drop_duplicates())>40 and abs(y.mean()-p.drop_duplicates().PE.mean())<.03,len(p)-len(p.drop_duplicates()),y.mean()-p.drop_duplicates().PE.mean())
    gaps = [gap(y[z],wet[z]) for z in [cold,~cold]]
    add("高湿组整体平均出力较高，但按气温分两层之后，每层高湿组的平均出力都更低。",gap(y,wet)>0 and max(gaps)<0,gap(y,wet),gaps)
    vg = [gap(y[z],high[z]) for z in [cold,~cold]]
    add("排气真空 V 高组相对低组的出力劣势，在两个温度层内都至少为 10 MW。",max(vg)<=-10,vg)
    add("AT 与出力的线性相关绝对值比 V 与出力的相关绝对值高至少 0.08。",abs(p.AT.corr(y))-abs(p.V.corr(y))>=.08,p.AT.corr(y),p.V.corr(y))
    add("以气压中位数拆分，高压组平均出力超过低压组 15 MW，但差值还不到整体出力的一个样本标准差。",15<gap(y,p.AP>p.AP.median())<y.std(),gap(y,p.AP>p.AP.median()),y.std())
    add("高温组较低温组的平均出力折损超过 6%，基准为低温组均值。",1-y[~cold].mean()/y[cold].mean()>.06,1-y[~cold].mean()/y[cold].mean())
    add("出力中央 90% 分位区间的宽度达到四分位距的 1.85 倍。",y.quantile(.95)-y.quantile(.05)>=1.85*(y.quantile(.75)-y.quantile(.25)),y.quantile(.95)-y.quantile(.05),y.quantile(.75)-y.quantile(.25))
    add("PE 两端各按 5% 分位点缩尾后，平均出力下降不足 0.08 MW。",0<y.mean()-clipped(y).mean()<.08,y.mean()-clipped(y).mean())
    high_output = y>y.median()
    rhg = [gap(p.RH[z],high_output[z]) for z in [cold,~cold]]
    add("设备按出力高低分组，高出力组平均 RH 整体更高；按气温分层后，高出力组在每层的平均 RH 都更低。",gap(p.RH,high_output)>0 and max(rhg)<0,gap(p.RH,high_output),rhg)
    add("用 Sheet1 后半段对比前半段，可确认机组在最近三年发生了性能退化。",None,"无时间戳，已打乱顺序")
    add("低温组的每兆瓦时燃料成本低于高温组。",None,"缺燃料用量和价格")

    section = cases["M"] = []
    m = read("M",header=1)
    assert m.date.is_monotonic_increasing and m.date.is_unique
    _, tl, usd, sp, dax, ft, nk, br, eu, em = [m[k] for k in m]
    add("本币 ISE 均值比美元 ISE 均值高，但本币中位数反而更低。",tl.mean()>usd.mean() and tl.median()<usd.median(),tl.mean(),usd.mean(),tl.median(),usd.median())
    add("美元口径 ISE 的样本标准差比本币口径高至少 30%。",usd.std()/tl.std()>=1.30,usd.std()/tl.std())
    add("两列 ISE 同日 Pearson 相关超过 0.94，但符号相反的交易日占比仍超过 12%。",tl.corr(usd)>.94 and (tl*usd<0).mean()>.12,tl.corr(usd),(tl*usd<0).mean())
    add("SP 的正值比例在保留零值时不到 55%，去掉零值日后超过 56%。",(sp>0).mean()<.55 and (sp[sp!=0]>0).mean()>.56,(sp>0).mean(),(sp[sp!=0]>0).mean())
    add("剔除各自的零值后，NIKKEI 正值比例高于 FTSE 的正值比例。",(nk[nk!=0]>0).mean()>(ft[ft!=0]>0).mean(),(nk[nk!=0]>0).mean(),(ft[ft!=0]>0).mean())
    add("美元 ISE 与 EM 的同日相关超过与 EU 的同日相关，差距至少 0.015。",usd.corr(em)-usd.corr(eu)>=.015,usd.corr(em),usd.corr(eu))
    add("按 EM 的中位数划分，高组美元 ISE 的均值超过低组至少 235 个基点。",gap(usd,em>em.median())>=.0235,gap(usd,em>em.median())*10000)
    add("按日期升序，前一行 SP 与本行美元 ISE 的相关超过 0.30，且低于同日相关。",.30<usd.corr(sp.shift())<usd.corr(sp),usd.corr(sp.shift()),usd.corr(sp))
    add("美元 ISE 经 1.5 IQR 剔除后和经 5% 双侧缩尾后，两种均值都比原均值高。",min(clean_iqr(usd).mean(),clipped(usd).mean())>usd.mean(),clean_iqr(usd).mean(),clipped(usd).mean(),usd.mean())
    add("美元 ISE 减本币 ISE 的差值序列，样本标准差低于 75 个基点。",(usd-tl).std()<.0075,(usd-tl).std()*10000)
    add("SP 为零的所有日期都是因为美股休市。",None,"缺交易日历或零值原因")
    add("同日 EU 与美元 ISE 的相关性足以证明欧洲指数变化导致土耳其市场当日变化。",None,"缺时间识别及混杂控制")

    section = cases["F"] = []
    f = pd.concat([read("F",i,sheet_name="Revenue") for i in range(len(FIRMS))]).set_index("company_id")
    assert len(f)==10 and set(f.index)==set(FIRMS)
    b, c = f.base_revenue_wan, f.current_revenue_wan
    d = c-b
    g = d/b
    total = d.sum()/b.sum()
    add("十家公司营收合计增速达到 10%，但各公司增速简单平均不足 10%。",total>=.1 and g.mean()<.1,total,g.mean())
    add("按各自基期营收加权的增长率比公司增长率中位数低至少 1.25 个百分点。",g.median()-total>=.0125,g.median(),total)
    add("按绝对增量选出前三家公司，其合计增量占全部增量至少 75%。",d.nlargest(3).sum()/d.sum()>=.75,d.nlargest(3).to_dict(),d.nlargest(3).sum()/d.sum())
    add("去除本期收入最大的一家公司，两期同步剔除后，合计增速将降到 10% 以下。",d.drop(c.idxmax()).sum()/b.drop(c.idxmax()).sum()<.1,c.idxmax(),d.drop(c.idxmax()).sum()/b.drop(c.idxmax()).sum())
    add("MSFT、GOOG、META 对全部营收净增量的合计贡献超过 56%。",d.loc[["MSFT","GOOG","META"]].sum()/d.sum()>.56,d.loc[["MSFT","GOOG","META"]].sum()/d.sum())
    add("增长率前三名与营收绝对增量前三名只有一家公司重合。",len(set(g.nlargest(3).index)&set(d.nlargest(3).index))==1,g.nlargest(3).to_dict(),d.nlargest(3).to_dict())
    add("把各公司同比率先四舍五入到整数百分比再筛选，会使达标线 11% 的企业数多算一家。",((g*100).round()>=11).sum()-(g>=.11).sum()==1,((g*100).round()>=11).sum(),(g>=.11).sum())
    small, large = [d[z].sum()/b[z].sum() for z in [b<=b.median(), b>b.median()]]
    add("基期营收最小五家公司的合计增速，高于最大五家的合计增速。",small>large,small,large)
    add("十家公司 FY2024 净增量合计超过 1,860 亿美元。",d.sum()/10000>1860,d.sum()/10000)
    add("AMZN 的本期营收份额比基期提升至少 0.25 个百分点。",c.AMZN/c.sum()-b.AMZN/b.sum()>=.0025,c.AMZN/c.sum()-b.AMZN/b.sum())
    add("统一换算为自然年 2024 对自然年 2023 后，上述十家公司合计营收增长超过 10%。",None,"财年不同，缺自然年重述数据")
    add("按不变汇率和相同并表范围重算，META 的内生增速仍位列第一。",None,"缺并购调整与汇率变动")
    return {f"{s}{i:02}":row for s,rows in cases.items() for i,row in enumerate(rows,1)}
