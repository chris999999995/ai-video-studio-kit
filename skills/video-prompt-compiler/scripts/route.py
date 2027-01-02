"""Resolve a job into a local reading plan and explicit review questions. Never calls a model."""
import json
import subprocess
import shutil
import os
import sys
from pathlib import Path

REF = Path(__file__).resolve().parents[1] / 'references'


def _load_cards(axis):
    return json.loads((REF / 'cards' / (axis + '.json')).read_text(encoding='utf-8'))


def resolve_model_card(name, cards=None):
    """Normalize model name (case-insensitive + aliases) to (canonical_key, card)."""
    if cards is None:
        cards = _load_cards('models')
    if not isinstance(name, str) or not name.strip():
        raise ValueError('未登记的选项 models=%s。可选 %s。禁止静默回退。' % (name, '、'.join(cards)))
    raw = name.strip()
    if raw in cards:
        return raw, cards[raw]
    norm = raw.lower()
    for key, card in cards.items():
        if key.lower() == norm:
            return key, card
    for key, card in cards.items():
        aliases = card.get('aliases', [])
        if any(isinstance(a, str) and a.strip().lower() == norm for a in aliases):
            return key, card
    raise ValueError('未登记的选项 models=%s。可选 %s。禁止静默回退。' % (name, '、'.join(cards)))


def get_card(axis, name):
    cards = _load_cards(axis)
    if axis == 'models':
        _, card = resolve_model_card(name, cards)
        return card
    if not isinstance(name, str) or name not in cards:
        raise ValueError('未登记的选项 %s=%s。可选 %s。禁止静默回退。' % (axis, name, '、'.join(cards)))
    return cards[name]


def feedback_context(folder):
    if os.getenv("VIDEO_REVIEW_REGISTER") != "1":
        return None
    command = shutil.which("content-review")
    if not command:
        return None
    directory = folder.resolve()
    try:
        run = subprocess.run([command, "register", str(directory)], text=True,
                             capture_output=True, timeout=120, check=True)
        return json.loads(run.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return {"状态": "本地审片登记不可用，仅预览；请直接核对同目录 feedback.jsonl 并核销显式否决后再交付。"}


def resolve(path):
    f = Path(path).expanduser()
    j = json.loads(f.read_text(encoding='utf-8'))
    if not isinstance(j, dict):
        raise ValueError('任务须为 JSON 对象')
    lname = j.get('level')
    if lname is None:
        raise ValueError('先定档：任务单缺 level（L0–L5，见 cards/levels.json），定档后再选卡')
    lv = get_card('levels', lname)
    head = '%s（%s）' % (lname, lv['name'])
    if lv['status'] == '未搭':
        raise ValueError('%s底座还没搭。现有：%s。缺：%s。建议：%s。请用户选：降一档先做、先做验证样片，或立项补能力。不要套用低档的卡。' % (head, lv['have'], lv['gap'], lv['next']))
    if not lv['compiler']:
        raise ValueError('%s%s。现有：%s。缺：%s。' % (head, lv['use'], lv['have'], lv['gap']))
    goal = get_card('goals', j.get('goal'))
    form = get_card('forms', j.get('form'))
    quality = get_card('quality', j.get('quality'))
    canonical_model, model = resolve_model_card(j.get('model'))
    if model['format'] != 'four_sections':
        raise ValueError('此模型尚无可用的格式检查器')
    if 'reference' in j and not quality['reference']:
        raise ValueError('有指定参考时请选择指定参考片，或移除 reference')
    if 'single_shot' in j and not isinstance(j['single_shot'], bool):
        raise ValueError('single_shot 须为布尔值')
    checks = list(quality['checks'])
    portrait = j.get('portrait', j['form'] in ('口播','长口播装配','微剧情'))
    if portrait:
        from portrait_feedback import decisions
        revision = str(j.get('model_revision') or 'unknown')
        rules, retest = decisions(f.parent, canonical_model, revision) if f.name != 'stdin' else ([], [])
        if retest:
            checks.append("模型版本变化，先复测旧修正 " + ", ".join(retest))
    if j.get('speech_pace') == 'natural' or (
            portrait and 'natural_pace' in rules and form['profile'] == 'host'
            and form.get('rate') and 'speech_pace' not in j):
        if form['profile'] != 'host' or not form.get('rate'):
            raise ValueError('自然语速档适用于口播任务')
        form = dict(form, rate=[0, 5.5])
        checks.append('自然口播先按平均每秒最多5.5字试排。超出先删重复话，给重音留停顿。逐句听样，镜头内拥挤要单独调整。')
    if quality['reference']:
        ref = j.get('reference')
        if not isinstance(ref, dict) or not isinstance(ref.get('file'), str) or not (f.parent / ref['file']).is_file():
            raise ValueError('指定参考片需可读的 reference.file，相对路径从任务文件算起')
        cues = ref.get('cues')
        if not isinstance(cues, list) or not cues or not all(isinstance(x, str) and x.strip() for x in cues):
            raise ValueError('请从参考片提取对照点 reference.cues')
        checks += cues
    names = [goal['source'], '02', '01', model['source'], '06', '08', '09', '10', '11']
    checks.extend([
        "静音遮字能看懂因果、动作触发与改变吗？对照镜是否真有可见差异？",
        "闭眼听语流，再看字音与动作锚点、手机遮挡，分别记录证据和未验项。",
        "核批准事实对照成片声画和隐藏字幕；技术通过不能代替发布批准。",
    ])
    transfer = j.get("creative_transfer", False)
    if not isinstance(transfer, bool):
        raise ValueError("creative_transfer 须为布尔值")
    if quality["reference"] or j["form"] in ("创意广告", "方法讲解") or transfer:
        names = ["13", "12"] + names
        checks.append("对照后分别问还好看吗、原感受还在吗。最相近的失败例差在哪个条件？推演和实测分列。")
        checks.extend([
            "参考中哪种感受有可见依据？去掉同款底色还认得出吗？保留和舍弃了什么？",
            "比较不同载体，记录谁选、为何选。参考、基准样张和首个应用能否并排说清？",
            "每个变体新增什么判断？选择与结果何时看清？商品对过核准实物吗？无关项略过。",
        ])
    if lname == "L2":
        checks.append("换一个镜头，复核邻镜、轨道、切点和累计偏移。")
    files = [next(REF.glob(code + '-*.md')).name for code in names if code]
    result = {
        '选择': [lname] + [j[k] for k in ('goal', 'form', 'quality', 'model')],
        '模型标准名': canonical_model,
        '档位': head + '｜' + lv['status'] + '｜' + lv['use'],
        '档位缺口': lv['gap'] if lv['status'] == '部分' else '',
        '按需读卡': files,
        '业务验收': goal['check'],
        '形式': form,
        '适配': model['guide'],
        '模型检查': model.get('checks'),
        '成片待看': checks,
        '状态': '仅选卡，不表示已生成、已验收或模型可调用',
    }
    if bool(form.get("singleShot")) or bool(j.get("single_shot", False)):
        result["单镜模式"] = True
    if j["form"] == "创意广告":
        result["取材范围"] = "01、02 保留分镜确认和物理连续性，跳过旧口播硬规则。无对白用动作与声音事件编排，声音段可以写静默。"
    if j["form"] == "方法讲解":
        result["取材范围"] = "02、09 只取方法讲解及通用条目，不套原口播模板。实际生成镜头与后期版式分别编排。"
        checks.append("先让人看清变量再下判断，手机静音能否看懂？用没讲过的新例验证是否学会。")
    if j["form"] == "单镜补拍":
        result["取材范围"] = "单镜补拍或最难镜独立小测（1.5–15秒）：跳过多镜换气与长片时长限制，可用 --single-shot 校验四段式或纯文本单镜。"
    if "12" in names:
        result["审美判断"] = ["谁的偏好与具体时刻", "可竞争的解释和单项对照", "还好看与仍有原感觉分判", "保留的关系、舍弃的形式、相近反例", "推荐与落选、改选条件、最小试验"]
        result["创意复核"] = {
            "策划": "单图排除或组图归纳。先改变关系再加码，用同一标准选，记录推荐与确认",
            "脚本": "每镜新增认知与可见决定，消费片可省创作过程",
            "生成": "先对照参考、基准、首个应用。锁定实物，每次只测一个变化",
            "后期": "比较并排，决定聚焦，验证放大，必要时回扣。分看语音、字幕和结果",
            "验收": "去包装辨共同点，单看认产品或行为，对照事实，删重复例",
        }
    if portrait:
        result['portrait_profile'] = dict(model=canonical_model, revision=revision,
                                          rules=rules, retest=retest)
        result['真人样片核对'] = {
            '定妆': '对照本人自然抓拍的眼睑、眉高、嘴角、纹理和左右差异。保留真实特征，禁止人为造缺陷或过度对称修饰。',
            '大陆日常写实': '默认手机主摄1x，近景退后用2x。眼平、自然透视、边缘不拉脸，环境可读。核对实际窗光、顶光、墙面反射和肤色，避免棚拍重虚化。客户另定风格优先。',
            '动作': '先试最难的短句。静音查嘴角外扯、脸颊和下颌跳动，开声查闭唇音、停顿和收口。异常回看原片，长句备工位或随行镜。',
            '后期': '逐镜记录人像轻修与光影实际开关，证据和微距保护。回读字幕和口播，标记动作、台词、节拍切点与音乐入退；对比已通过版，检查邻镜与音轨。',
            '复验': '保留时间点、失败与采用片段、下一次能否自动检测。先本地测量，再只看异常段。未验标为未验，审美取舍按客户隔离。'
        }
    if "shots" in j:
        if not isinstance(j["shots"], list):
            raise ValueError("shots 须为数组")
        if model.get("checks") in ("happywan", "seedance"):
            result["逐镜声明"] = j["shots"]
    if f.name != "stdin" and (f.parent / "feedback.jsonl").is_file():
        result["项目反馈"] = "先读任务同目录反馈 feedback.jsonl，按版本和适用范围核对，避免重新选用否决素材"
    context = feedback_context(f.parent) if f.name != "stdin" else None
    if context is not None:
        result["反馈核对"] = context
        checks.append("读本轮现行规则、任务 feedback.jsonl 与项目反馈巡检提示：显式否决必须逐条核销，自动巡检作防漏提醒不连坐锁死多片项目；按 10、11 卡核验后才可交付。")
    return result


if __name__ == '__main__':
    if len(sys.argv) != 2:
        sys.exit('用法：python3 scripts/route.py 任务.json')
    try:
        print(json.dumps(resolve(sys.argv[1]), ensure_ascii=False, indent=2))
    except (OSError, ValueError, StopIteration, KeyError) as exc:
        sys.exit('选卡失败，请核对任务与卡文件：' + str(exc))
