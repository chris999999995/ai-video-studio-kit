"""Local, read-only proof verification. No model or media-generation calls."""
import json, math, hashlib, time, os, re, tempfile, shutil
from pathlib import Path

def need(ok,msg):
    if not ok:
        raise ValueError(msg)

def digest(p):
    h=hashlib.sha256()
    with Path(p).open("rb") as f:
        for b in iter(lambda:f.read(1048576),b""):
            h.update(b)
    return h.hexdigest()

def detail(x):
    return isinstance(x,str) and len(x.strip())>=8 and not re.search("待核|未验证|未通过|未处理|待验|占位|TODO|不确定",x,re.I)

def load(p):
    p=Path(p)
    need(p.is_file() and not p.is_symlink() and p.stat().st_size<=8388608,"记录文件不可读")
    v=json.loads(p.read_text())
    need(isinstance(v,dict),"须为对象")
    return v

def finite(x):
    return type(x) in (int,float) and math.isfinite(x) and x>=0

def regression(code,data):
    need(isinstance(data,dict),"缺回归测量")
    if code in ("reaction","reveal"):
        keys=("trigger","notice","action","smile","shutter") if code=="reaction" else ("compare","mark","reveal")
        v=[data.get(k) for k in keys]
        need(all(map(finite,v)) and v==sorted(v) and v[-1]>v[0],code+" 时间次序有误")
        if code=="reaction":
            need(v[0]<v[1] and v[2]<v[3]<v[4],"表演抢跑或提前定格")
            if "word" in data or "turn" in data:
                need(all(finite(data.get(k)) for k in ("turn","word","settle")) and
                     abs(data["word"]-data["turn"])<=0.1 and data["turn"]<data["settle"]<=v[3],"关键字须对应起转，落定后再笑")
    elif code=="price":
        vals=[data.get(k) for k in ("approved","card","speech","subtitle","hidden")]
        need(all(map(finite,vals)) and len(set(vals))==1,"价格漏核或冲突")
    elif code=="speech":
        a=data.get("offset_ms")
        need(isinstance(a,list) and a and all(type(n) in (int,float) and abs(n)<=100 for n in a)
             and data.get("intact") is True,"音画或断字回归失败")
    elif code=="continuity":
        for k in ("left","right"):
            pair=data.get(k)
            need(isinstance(pair,list) and len(pair)==2 and re.fullmatch("[0-9a-f]{64}",str(pair[0])) and pair[0]==pair[1],"邻镜比对失败")
    else:
        raise ValueError("未知回归规则")

def validate(p,project,artifact,version,rows,rules,all_rows=None,check_fresh=True):
    p=Path(p)
    data=load(p)
    now=time.time()
    need(data.get("project")==project and data.get("version")==version and
         re.fullmatch(r"[\w.\-]{1,60}",version),"项目或版本不符")
    need(artifact.is_file() and artifact.stat().st_size>0 and artifact.resolve()!=p.resolve(),"交件无效")
    base=digest(artifact)
    need(data.get("sha256")==base,"成品版本变化")
    ts=data.get("reviewed")
    floor=[artifact.stat().st_mtime]+[r["ts"] for r in rows]
    if check_fresh:
        floor.append(now-604800)
    need(finite(ts) and max(floor)<=ts<=now+3,"复核早于反馈、成片或过期")
    for k in ("maker","reviewer"):
        need(isinstance(data.get(k),str) and re.fullmatch(r"[\w.-]{2,64}",data[k]),"制作与复核身份必填")
    need(data["maker"].casefold()!=data["reviewer"].casefold(),"不得由制作人自签")
    need(data.get("decision")=="通过","复核未通过")
    pool=all_rows if all_rows is not None else rows
    ref=data.get("measurements")
    full_mode=bool(ref) or bool(rules)
    if not full_mode:
        items=data.get("items",{})
        need(isinstance(items,dict),"逐条复核缺失")
        required=set()
        for r in rows:
            uid=r["id"]
            d=items.get(uid)
            need(isinstance(d,dict) and
                 (d.get("source") is None or d.get("source")==r["origin"]) and
                 d.get("decision") in ["已修复","已核对","已被更正","已撤回"] and
                 detail(d.get("change")),"否决项未逐条核销 "+uid[:10])
            if d["decision"] in ("已撤回","已被更正"):
                need(any(z["ts"]>r["ts"] and z["id"]==d.get("by") for z in pool),"缺后续更正依据")
            required.add(uid)
        need(set(items)==required,"复核清单含无效或未匹配项")
        return dict(ids=sorted(required),version=version,sha256=base,reviewed=ts,
                    proof=digest(p),rules={},steward_mode="light")
    # Full measurement mode: separate versioned report validated at gate and after copying.
    need(isinstance(ref,str) and ref,"缺可复查记录")
    f=p.parent/ref
    need(f.resolve() not in (p.resolve(),artifact.resolve()) and digest(f)==data.get("measurements_sha256"),"复核原件变化")
    m=load(f)
    need(m.get("project")==project and m.get("version")==version and m.get("sha256")==base
         and m.get("passed") is True and 0< f.stat().st_mtime<=ts+3,"测量与成品不符")
    need(isinstance(m.get("observations"),dict) and isinstance(data.get("items"),dict),"逐条复核缺失")
    checks=m.get("checks",{})
    need(isinstance(checks,dict) and checks,"至少一项实测")
    for code,metrics in checks.items():
        regression(code,metrics)
    required=set()
    for r in rows:
        uid=r["id"]
        d=data["items"].get(uid)
        ob=m["observations"].get(uid)
        need(isinstance(d,dict) and isinstance(ob,dict) and d.get("source")==r["origin"] and
             d.get("decision") in ["已修复","已核对","已被更正","已撤回"] and
             detail(d.get("change")) and detail(ob.get("result")) and ob.get("shot") and
             finite(ob.get("at")),"反馈未逐条对应 "+uid)
        if d["decision"] in ("已撤回","已被更正"):
            need(any(z["ts"]>r["ts"] and z["id"]==d.get("by") for z in pool),"缺后续更正依据")
        code=ob.get("check")
        need(code in checks,"未关联本条实测 "+uid)
        if r["topic"]=="表演时序":
            need(code=="reaction" or detail(ob.get("exception")),"表演时序缺复核")
        if r["topic"]=="商业核对" and re.search(r"价|元",r["note"]):
            need(code=="price" or detail(ob.get("exception")),"报价缺复核")
        if re.search("换.*转|转头.*换|换.*定格",r["note"]) and code=="reaction":
            need("word" in checks[code],"缺起转或落定时刻")
        required.add(uid)
    need(set(data["items"])==required==set(m["observations"]),"证据清单过期或含其他反馈")
    replies=data.get("rules",{})
    need(isinstance(replies,dict),"规则答卷无效")
    for rule in rules:
        a=replies.get(rule["id"])
        need(isinstance(a,dict) and a.get("version")==rule["version"] and detail(a.get("basis")),"历史案例版本或复核缺失")
        if a.get("result")=="不适用":
            need(rule["check"] not in checks and rule["topic"] not in {r["topic"] for r in rows}
                 and detail(m.get("exceptions",{}).get(rule["id"])),"适用规则不可跳过")
        else:
            need(a.get("result")=="通过" and rule["check"] in checks,"历史回归无实测")
    return dict(ids=sorted(required),version=version,sha256=base,reviewed=ts,
                proof=digest(p),measurements=digest(f),rules={x["id"]:x["version"] for x in rules},
                steward_mode="full")

