"""Read-only duplicate and coverage report. No network or media decoding."""
import argparse
import hashlib
import json
import re
from math import gcd
from pathlib import Path

def source_id(meta, item):
    ids = set()
    if meta.get("video_id") is not None:
        code = str(meta["video_id"]).strip()
        if re.fullmatch(r"[0-9]{10,22}",code):
            ids.add(code)
    for value in (meta.get("source_url_or_path"),meta.get("source_url"),meta.get("url"),item.get("证据来源")):
        ids.update(re.findall(r"/video/([0-9]{10,22})\b", str(value)))
    if len(ids)>1:
        raise ValueError("同一时间轴主作品编号冲突，请先核对来源")
    return next(iter(ids), "需人工配对")


def aspect_check(meta):
    spec = meta.get("spec") if isinstance(meta.get("spec"),dict) else {}
    label = str(spec.get("aspect") or meta.get("aspect") or meta.get("aspect_ratio") or "")
    for raw in [spec.get("analyzed_copy"),meta.get("resolution_analyzed"),meta.get("viewed_resolution")]:
        m = re.search(r"(\d{2,5})\s*[xX×]\s*(\d{2,5})",str(raw))
        if not m:
            continue
        w,h = map(int,m.groups())
        if min(w,h)==0:
            continue
        g=gcd(w,h)
        actual=f"{w//g}:{h//g}"
        if label and label.replace(" ","")!=actual:
            return {"解析像素比":actual,"标注待核":True,"处理":"核对裁切与显示比例，交片画幅另定"}
        return {"解析像素比":actual}
    return {}


def inspect(paths):
    seen, entries = {}, []
    for i, path in enumerate(paths, 1):
        raw = path.read_bytes()
        checksum = hashlib.sha256(raw).hexdigest()
        row = {"序号": i, "文件": path.name, "SHA256": checksum}
        entries.append(row)
        if checksum in seen:
            row["重复于"] = seen[checksum]
            continue
        seen[checksum] = i
        body = raw.decode("utf-8-sig")
        if path.suffix.lower() == ".md":
            row["文档"] = "报告，正文引用可能包含其他作品，请对照主来源"
            row["提及作品"] = sorted(set(re.findall(r"/video/([0-9]{10,22})\b", body)))
        elif path.suffix.lower() in (".json",".txt"):
            item = json.loads(body)
            if not isinstance(item, dict):
                raise ValueError("JSON 顶层须为对象")
            meta = item.get("meta", {})
            if not isinstance(meta, dict):
                raise ValueError("meta 须为对象")
            verify=item.get("verification",{})
            if not isinstance(verify,dict):
                raise ValueError("verification 须为对象")
            shots = item.get("shots", [])
            segments = item.get("segments", [])
            points = item.get("evidence_points", item.get("证据点", []))
            if any(not isinstance(seq,list) for seq in (shots,segments,points)):
                raise ValueError("shots、segments、evidence_points 应为数组")
            flags = [v for v in (meta.get("fully_watched"),meta.get("watched_completely"),
                                verify.get("fully_watched"),item.get("完整观看")) if v is not None]
            watched = bool(flags) and all(x is True for x in flags)
            spec = item.get("解析规格")
            spec = spec if isinstance(spec,dict) else {}
            heard = meta.get("audio_reviewed",verify.get("audio_reviewed",spec.get("原声已试听")))
            method = " ".join(str(x) for x in [meta.get('watch_method'),verify.get('method'),
                          verify.get('limits'),meta.get('timecode_precision'),item.get('核验说明')])
            sampling = bool(re.search(r"抽帧|采样|联络表|1\s*fps",method,re.I))
            if re.search("未.{0,6}(试听|听过|听取)",method):
                heard=False
            row.update({"主作品": source_id(meta,item), "申报镜头条目":len(shots),
                        "分段条目":len(segments),"采样点":len(points),
                        "申报完整观看":watched, "申报已听原声":heard is True})
            row.update(aspect_check(meta))
            if sampling or not watched or not shots or segments:
                row["画面限制"] = "分段、采样或申报完整不证明连续审看。时间码精度另核，条目数不等于切镜数或工时"
            if heard is not True:
                row["声音限制"] = "转写或存在音轨不足以证明语速、音效与同步"
        else:
            raise ValueError("只接受 Markdown、JSON 和包含 JSON 的粘贴文本")
    grouped = {}
    for entry in entries:
        vid=entry.get("主作品")
        if vid and vid!="需人工配对":
            grouped.setdefault(vid,[]).append(entry["序号"])
    return {"时间轴分组":grouped,"文件数":len(entries),"不同内容文件数":len(seen),"清单":entries,
            "说明":"重复文件仅计一次。不同内容文件数不代表作品数，来源、权利、完整性和意见另核。"}

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+", type=Path)
    args = parser.parse_args()
    try:
        result = inspect(args.files)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))

