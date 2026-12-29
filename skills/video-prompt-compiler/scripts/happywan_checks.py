"""Local heuristics for HappyWan. Never contact a provider or infer visual acceptance."""
import re

INPUTS = {"text", "first", "first_last", "multi", "live", "post"}
ACTIONS = {"trace_hairline", "write", "occlusion", "other"}
SINGLE = re.compile(r"单首帧|仅(?:给|用|有)?(?:一张)?首帧|只(?:有|给|用)(?:一张)?首帧")
TRACE = re.compile(r"(?:画|描|绘|勾|划|运笔).{0,10}发际线|发际线.{0,10}(?:画线|运笔|描线)")
DONE = re.compile(r"已(?:经)?(?:画|描|绘)好|画完后|已完成|已经画完|不再画|(?:禁止|不做|避免|不要|不|无须).{0,6}(?:运笔|画线|画发际线|描线)")
WRITING = re.compile(r"写字|手写|书写|运笔|写(?:下|出|上)?(?:今日|价格|数字|金额|价)|画线|描线")
COVER = re.compile(r"摘帽|摘下.{0,3}帽|掀盖|掀开|脱帽|翻转|转腕")

# 扩展高价值防翻车规则
NEGATIVE_ATTIRE_RE = re.compile(
    r"(?:(吊带|礼服|长裙|赤脚|光脚|紧身衣|短裤|拖鞋|睡衣)[^，。；\n]{0,12}(不采用|不进入画面|不要|忽略|禁止|不出现))"
    r"|(?:(不要|禁止|避免|不采用|不出现)[^，。；\n]{0,8}(吊带|礼服|长裙|赤脚|光脚|紧身衣|短裤|拖鞋|睡衣))"
)

NEGATIVE_VISUAL_RE = re.compile(
    r"(?:(?:不要出现|禁止出现|避免出现|切勿出现|不可出现|别出现|不要画|不要有|不要带|不出现)[^，。；\n]{0,16}"
    r"(?:检测仪|仪器|水印|海报|乱码|招牌|广告牌|横幅|二维码|价格牌|价目表|贴纸|标语|logo|LOGO))"
    r"|(?:(?:检测仪|仪器|水印|海报|乱码|招牌|广告牌|横幅|二维码|价格牌|价目表|贴纸|标语|logo|LOGO)"
    r"[^，。；\n]{0,12}(?:不进入画面|不要出现|不出现|禁止出现|不采用|不要|禁止|移除|去掉|消除))"
)

BANNED_PROP_ACTIONS = [
    ("红印", "『红印』与『全程素面无印章图案』语义自相矛盾，实测易生成空章或乱码，请删掉盖章动作"),
    ("盖章", "『盖章』属于高风险跨帧状态变化且易触发空章/穿模，请改为手掌轻按/拂过静置文件"),
    ("印章", "『印章』易触发盖章矛盾且增加桌面道具密度，建议移除或改为纯静置道具"),
    ("翻开", "『翻开』书册易导致跨镜书页姿态瞬跳或道具消失，建议保持静置不改变开合状态"),
    ("翻页", "『翻页』易导致跨镜书页姿态瞬跳或纸张穿模，请改为手掌轻按或拆镜展示结果"),
]

ORDINAL_MISSING_PUNCT_RE = re.compile(
    r"(?:^|[，。！？；：、])(第[一二三四五六七八九十]+(?:步|类)?|[一二三四五]是)(?![，、：:步类个件条次批天年时间人名家种笔位款项句镜轮层关眼遍回排份期季月])"
)

SELF_HARM_DB_RE = re.compile(r"-20\s*db", re.IGNORECASE)


def review(shots, declarations, overall, global_text, sound_text=""):
    errors, warnings = [], []
    if declarations is None:
        declarations = [{} for _ in shots]
    if not isinstance(declarations, list) or len(declarations) != len(shots):
        return ["shots 必须逐镜对应提示词"], []

    all_visual_parts = [overall, global_text]
    for shot, declared in zip(shots, declarations):
        tag = f"镜{shot['index']}"
        if not isinstance(declared, dict):
            errors.append(tag + " 的声明必须是对象")
            continue
        mode, action = declared.get("input"), declared.get("action")
        if ("input" in declared and mode not in tuple(INPUTS)) or (
            "action" in declared and action not in tuple(ACTIONS)
        ):
            errors.append(tag + " 未知 input 或 action，见 05b")
            continue
        if mode in ("live", "post"):
            continue
        text = re.sub(r'台词[^：:。；\n]*[：:]\s*[「“"].*?[」”"]', "", shot["text"])
        all_visual_parts.append(text)
        single = mode == "first" or (mode is None and SINGLE.search(overall + global_text + text))
        trace = action == "trace_hairline" or any(
            TRACE.search(part) and not DONE.search(part)
            for part in re.split(r"[，,。；;\n]", text)
        )
        if single and trace:
            errors.append(tag + " 单首帧动态画发际线有越界反例，改已完成状态、实拍或后期。首尾帧方案需小测")
        elif trace or WRITING.search(text) or action == "write":
            warnings.append(tag + " 运笔检查接触与轨迹，字价后贴。检查首尾约束和真实输入")
        if COVER.search(text) or action == "occlusion":
            warnings.append(tag + " 复杂遮挡先拆接触前后，检查穿模和道具去向")
        if re.search(r"屏幕|手机|菜单|价目|大字", text):
            warnings.append(tag + " 屏幕和菜单核对透视、遮挡与可读性，逐项核准金额")
        if re.search(r"微距|毛茬|绒毛", text):
            warnings.append(tag + " 证据镜关美颜，检查纹理和闪动")
        if shot["dialogue"].count("价") >= 3:
            warnings.append(tag + " 重复硬字尾韵，先听干声有无挤字、共振再对口型")

        # ④ 台词序数词漏停顿标点拦截
        if shot["dialogue"]:
            for om in ORDINAL_MISSING_PUNCT_RE.finditer(shot["dialogue"]):
                token = om.group(1)
                errors.append(
                    f"[序数词漏停顿标点] {tag}台词『{token}』后缺少逗号/顿号/冒号（原文：「{shot['dialogue']}」），易导致配音连读不断气，请改为『{token}，』"
                )

    visual_blob = "\n".join(p for p in all_visual_parts if p)

    # ① 负面服装点名诱发拦截
    neg_attire = NEGATIVE_ATTIRE_RE.search(visual_blob)
    if neg_attire:
        errors.append(
            f"[负面服装概率诱发] 检测到点名负面衣物『{neg_attire.group(0)}』，易反向诱发模型画出该衣物；请删除原图衣物名称，只正面描写目标服装"
        )

    # ② 负面视觉禁用物点名诱发拦截
    neg_visual = NEGATIVE_VISUAL_RE.search(visual_blob)
    if neg_visual:
        errors.append(
            f"[负面视觉诱发] 检测到否定式点名画面禁用物『{neg_visual.group(0)}』，易反向诱发模型画入该元素；请先在首帧净化并改为纯正面描写"
        )

    # ③ 高危道具动作拦截
    prop_scope = "\n".join([global_text] + all_visual_parts[2:])
    for bad_word, reason in BANNED_PROP_ACTIONS:
        if bad_word in prop_scope:
            errors.append(f"[高危道具动作/语义矛盾] 检测到『{bad_word}』：{reason}")

    # ⑤ 声音段 -20dB 自伤词拦截
    sound_scope = sound_text if sound_text else visual_blob
    if SELF_HARM_DB_RE.search(sound_scope):
        errors.append("[声音段自伤词] 【声音】段出现了『-20dB』自造音量词（实测会导致环境音/BGM异常，必须删除）")

    return errors, warnings
