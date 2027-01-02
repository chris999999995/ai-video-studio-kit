#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AI 短视频提示词机器校验器 (validate_prompt.py) v1.12.0

v1.12.0（2026-12-29）：
- 多模态引用语法兼容：参考图（图片1=/图1=/@图片1=/@image1=）、参考音频（音频1=/@音频1=/@audio1=）、
  参考视频（视频1=/@视频1=/@video1=）均校验从 1 连续编号与声明/引用闭合；引用参考视频输出计费叠加提醒。
- 单镜补拍轻量模式（--single-shot / 任务单 single_shot: true / 形式「单镜补拍」）：
  允许 1.5–15 秒四段式单镜或免四段标题的纯文本单镜，照常执行模板花括号、负面词诱发、模型高危动作与字数上限检查。
- 新增模型专属预检：happywan（含 5 项防翻车规则）、seedance（4–15/30s 时长、首尾帧 adaptive、音频格式）、
  hua_series（按型号检查 4000 / 15000 字上限）、kling（精密产品特写红线）。
"""

import argparse
import re
import sys
from pathlib import Path

SECTIONS = ["【总体描述】", "【全局约束】", "【逐镜头】", "【声音】"]

PUNCT_RE = re.compile(
    r"[\s，。！？、；：“”‘’「」『』（）()\[\]【】《》〈〉—…·\-~,.\!\?;:\"'/\\|]+"
)

# 实战高危动作/自相矛盾词（触发道具消失、书页瞬跳、空章矛盾）
BANNED_PROP_ACTIONS = [
    ("红印", "『红印』与『全程素面无印章图案』语义自相矛盾，实测会生成空章或乱码，请删掉盖章动作"),
    ("盖章", "『盖章』属于高风险跨帧状态变化且与素面冲突，请改为手掌轻按/拂过静置文件"),
    ("印章", "『印章』易触发盖章矛盾且增加桌面道具密度，桌面静置道具请控制在 2~3 件以内"),
    ("翻开", "『翻开』书册会导致跨镜书页姿态瞬跳或道具消失，道具必须全程静置不改变开合状态"),
    ("翻页", "『翻页』会导致跨镜书页姿态瞬跳或纸张穿模，请改为手掌在静置文件上方轻按或拂过"),
]

# 负面造型点名诱发词（提到「吊带/赤脚」反而让模型高概率画出吊带裙）
NEGATIVE_ATTIRE_TRIGGER_RE = re.compile(
    r"(?:(吊带|礼服|长裙|赤脚|光脚|紧身衣|短裤|拖鞋|睡衣)[^，。；\n]{0,12}(不采用|不进入画面|不要|忽略|禁止|不出现))"
    r"|(?:(不要|禁止|避免|不采用|不出现)[^，。；\n]{0,8}(吊带|礼服|长裙|赤脚|光脚|紧身衣|短裤|拖鞋|睡衣))"
)

# 负面视觉禁用物点名诱发词（写「不要出现检测仪/水印/海报乱码不进入画面」易反向诱发）
NEGATIVE_VISUAL_TRIGGER_RE = re.compile(
    r"(?:(?:不要出现|禁止出现|避免出现|切勿出现|不可出现|别出现|不要画|不要有|不要带|不出现)[^，。；\n]{0,16}"
    r"(?:检测仪|仪器|水印|海报|乱码|招牌|广告牌|横幅|二维码|价格牌|价目表|贴纸|标语|logo|LOGO))"
    r"|(?:(?:检测仪|仪器|水印|海报|乱码|招牌|广告牌|横幅|二维码|价格牌|价目表|贴纸|标语|logo|LOGO)"
    r"[^，。；\n]{0,12}(?:不进入画面|不要出现|不出现|禁止出现|不采用|不要|禁止|移除|去掉|消除))"
)

# 分论点序数词后漏停顿标点拦截（防配音连读不断气 · v1.2 新增）
ORDINAL_MISSING_PUNCT_RE = re.compile(
    r"(?:^|[，。！？；：、])(第[一二三四五六七八九十]+(?:步|类)?|[一二三四五]是)(?![，、：:步类个件条次批天年时间人名家种笔位款项句镜轮层关眼遍回排份期季月])"
)

# v1.3 85 分下限门禁正则
FIXED_CAMERA_RE = re.compile(r"(固定机位|机位固定|镜头固定|定机位)")
SHOT1_PERSON_RE = re.compile(r"(@图片1|@image1|女会计|男顾问|女顾问|女主管|顾问|会计|主管|主播|店长|老板|人物|女性|男性)", re.IGNORECASE)
SHOT1_ATTIRE_RE = re.compile(r"(身穿|穿着|外搭|西装|衬衫|外套|针织|卫衣|毛衣|连衣裙|工装|围裙|制服|T恤|上衣)")
WALKING_TRIGGER_RE = re.compile(r"(倒退跟拍|边走边讲|向前走动|缓步向前|通道[^。；\n]{0,12}走)")
WALKING_CLEARANCE_RE = re.compile(r"(一米|1米|远离[^。；\n]{0,8}桌|桌沿[^。；\n]{0,12}(间距|间隔|不贴近|不穿插)|杜绝[^。；\n]{0,6}穿模)")
WALKING_VERTICAL_RE = re.compile(r"(竖线平直|平直不畸变|不畸变|竖线[^。；\n]{0,6}直)")
EMPTY_PAPER_RE = re.compile(r"(白色素面文件|素面文件|素面报表|素面纸|纯白素面[^。；\n]{0,6}纸|纸面素面无字)")
PAPER_INK_RE = re.compile(r"(表格线|手写墨迹|示意字符|墨迹)")
GRADED_PAUSE_RE = re.compile(r"(0\.35|0\.4|0\.5|零点三五|零点四|零点五)")
SHOT_BREATH_RE = re.compile(r"(略停半拍|停半拍|自然换气|换气后再切|略停[^。；\n]{0,8}切镜)")

# 双通道多模态引用正则（兼容 图片1=/图1=/@图片1=/@image1=、音频1=/@音频1=/@audio1=、视频1=/@视频1=/@video1=）
_UNIT_GUARD = r"(?![0-9]|\s*(?:秒|分钟|帧|幅|个|条|段|[pPkK]|MB|MiB|GB|fps|FPS|Hz|bps|[xX×:]\d))"
IMG_DECL_RE = re.compile(r"(?:@?(?:图片|图)|@image)(\d+)\s*[=＝]", re.IGNORECASE)
IMG_REF_RE = re.compile(rf"(?:@(?:图片|图|image)(\d+)|(?:图片|图)(\d+){_UNIT_GUARD})", re.IGNORECASE)
AUDIO_DECL_RE = re.compile(r"(?:@?音频|@audio)(\d+)\s*[=＝]", re.IGNORECASE)
AUDIO_REF_RE = re.compile(rf"(?:@(?:音频|audio)(\d+)|音频(\d+){_UNIT_GUARD})", re.IGNORECASE)
VIDEO_DECL_RE = re.compile(r"(?:@?视频|@video)(\d+)\s*[=＝]", re.IGNORECASE)
VIDEO_REF_RE = re.compile(rf"(?:@(?:视频|video)(\d+)|视频(\d+){_UNIT_GUARD})", re.IGNORECASE)

SHOT_PATTERN = re.compile(
    r"^(?:镜\d+[a-zA-Z]?|第\d+个镜头)\s*[（(]\s*(\d+(?:\.\d+)?)\s*[-–~至]\s*(\d+(?:\.\d+)?)\s*秒\s*[）)](.*)$",
    re.MULTILINE,
)

HUA_SERIES_PROMPT_LIMITS = {
    "happywan": 20000,
    "hua 2.6flash": 15000,
    "720fast": 4000,
    "2.0-720p": 4000,
    "480fast": 4000,
    "2.0-480p": 4000,
}

MODEL_CHECK_LABELS = {
    "wan": "万相 (Wan3.0)",
    "happywan": "HappyWan 本地预检",
    "seedance": "Seedance 本地预检",
    "hua_series": "MultiModal-Hua 本地预检",
    "kling": "可灵 (Kling) 本地预检",
}


def extract_prompt_body(raw_text: str) -> str:
    m = re.search(r"^\s*【总体描述】", raw_text, re.MULTILINE)
    if not m:
        return raw_text.strip()
    body = raw_text[m.start():]
    lines = []
    in_sound = False
    for line in body.splitlines():
        if line.strip().startswith("【声音】"):
            in_sound = True
        if in_sound and (
            line.strip().startswith("```")
            or line.strip().startswith("---")
            or line.strip().startswith("## ")
        ):
            break
        lines.append(line)
    return "\n".join(lines)


def count_clean_chars(dialogue: str) -> str:
    return PUNCT_RE.sub("", dialogue)


def _extract_nums(pattern, text: str):
    nums = set()
    for m in pattern.finditer(text):
        val = next((g for g in m.groups() if g is not None), None)
        if val is not None:
            nums.add(int(val))
    return sorted(nums)


def _check_modality_chain(
    label: str,
    prefix: str,
    eng_prefix: str,
    decl_re,
    ref_re,
    decl_scope: str,
    ref_scope: str,
    plain_single_shot: bool,
    warn_if_none: bool,
    errors: list,
    warnings: list,
):
    declared = _extract_nums(decl_re, decl_scope)
    if plain_single_shot:
        used = _extract_nums(ref_re, decl_re.sub("", ref_scope))
    else:
        used = _extract_nums(ref_re, ref_scope)

    if declared:
        expected_seq = list(range(1, len(declared) + 1))
        if declared != expected_seq:
            errors.append(
                f"[{label}跳号] 声明的{label}编号必须从 1 连续递增，当前声明为: {[prefix + str(i) for i in declared]}"
            )
        missing_ref = sorted(set(declared) - set(used))
        extra_ref = sorted(set(used) - set(declared))
        if missing_ref:
            errors.append(
                f"[{label}悬空未用] 声明了 {[prefix + str(i) for i in missing_ref]}，但在正文中从未引用"
            )
        if extra_ref:
            errors.append(
                f"[{label}未声明先用] 正文引用了 {[prefix + str(i) for i in extra_ref]}，但未在声明处登记"
            )
    else:
        if used:
            expected_seq = list(range(1, len(used) + 1))
            if used != expected_seq:
                errors.append(
                    f"[{label}跳号] 正文引用的{label}编号必须从 1 连续递增，当前引用为: {[prefix + str(i) for i in used]}"
                )
            if not plain_single_shot:
                errors.append(
                    f"[缺少{label}指代句] 正文引用了 {[prefix + str(i) for i in used]}，但【总体描述】未写『{prefix}N=…』或『@{eng_prefix}N=…』指代句"
                )
        elif warn_if_none:
            warnings.append("[无参考图模式] 未检测到『图片1=…』指代句（若为纯文生视频可忽略）")

    return declared, used


def _run_model_specific_checks(
    model_checks,
    model_name,
    body,
    sec_overall,
    sec_global,
    sec_shots,
    sec_sound,
    shots,
    total_dur,
    duration_known: bool,
    declarations,
    declared_imgs,
    used_imgs,
    declared_audios,
    used_audios,
    single_shot: bool,
    plain_single_shot: bool,
    errors: list,
    warnings: list,
):
    norm_model = (model_name or "").strip().lower()
    char_len = len(body)

    if model_checks == "happywan":
        from happywan_checks import review
        failures, notices = review(shots, declarations, sec_overall, sec_global, sec_sound)
        errors.extend(failures)
        warnings.extend(notices)
        if char_len > 20000:
            errors.append(f"[字数超限] HappyWan 提示词上限 20000 字（多模态网关），当前 {char_len} 字")
        elif char_len > 5000:
            warnings.append(f"[字数通道提醒] 当前提示词 {char_len} 字，超出 标准网关 通道 5000 字上限（多模态网关 happywan 上限 20000 字）")
        return

    if model_checks == "wan":
        # 万相专属检查（05 卡），不分表现形式都跑
        neg_attire_match = NEGATIVE_ATTIRE_TRIGGER_RE.search(body)
        if neg_attire_match:
            errors.append(
                f"[负面服装概率诱发] 检测到点名负面衣物『{neg_attire_match.group(0)}』！实测点名『吊带/赤脚不采用』反而高概率诱发模型画出该衣物。请彻底删掉原图衣物名称，只写『服装完全以正文文字描述为准』"
            )
        neg_visual_match = NEGATIVE_VISUAL_TRIGGER_RE.search(body)
        if neg_visual_match:
            errors.append(
                f"[负面视觉诱发] 检测到否定式点名画面禁用物『{neg_visual_match.group(0)}』，易反向诱发模型画入该元素；请先在首帧净化并改为纯正面描写"
            )

        for bad_word, reason in BANNED_PROP_ACTIONS:
            if bad_word in sec_global or bad_word in sec_shots:
                errors.append(f"[高危道具动作/语义矛盾] 检测到『{bad_word}』：{reason}")

        for s in shots:
            if not s["dialogue"]:
                continue
            for om in ORDINAL_MISSING_PUNCT_RE.finditer(s["dialogue"]):
                token = om.group(1)
                errors.append(
                    f"[序数词漏停顿标点] 第 {s['index']} 镜台词『{token}』后缺少逗号/顿号（原文：「{s['dialogue']}」），实测会导致配音连读不断气，请改为『{token}，』"
                )

        if "-20dB" in sec_sound or "-20db" in sec_sound.lower():
            errors.append("[声音段自伤词] 【声音】段出现了『-20dB』自造音量词（实测会导致环境音/BGM异常，必须删除）")

        if char_len > 5000:
            errors.append(f"[字数超限] Wan3.0（标准网关 通道）提示词上限 5000 字，当前 {char_len} 字")

        if not plain_single_shot:
            # 8.2 镜1首帧服装双重正面锚定检查
            if re.search(r"(服装|西装|衬衫|外套|针织|工装|围裙)", sec_global) and SHOT1_PERSON_RE.search(shots[0]["text"]):
                if not SHOT1_ATTIRE_RE.search(shots[0]["text"]):
                    errors.append(
                        "[缺镜1服装双重锚定(85分下限拦截)] 镜1人物出场描述未正面复述目标服装（如『身穿……衬衫与……西装外套』），存在首帧漏换衣风险（05卡第五节）"
                    )

            # 8.3 镜间换气与分级停顿检查（多镜口播，单镜补拍模式跳过）
            if not single_shot:
                spoken_shots = [s for s in shots if s["dialogue"]]
                if len(spoken_shots) >= 3:
                    breath_count = sum(1 for s in shots[:-1] if SHOT_BREATH_RE.search(s["text"]))
                    if breath_count < 2:
                        errors.append(
                            f"[缺镜尾换气留白(85分下限拦截)] 非末镜仅 {breath_count} 镜写了『说完略停半拍自然换气后再切镜』，易出现跨镜无缝抢句（05卡三.4）"
                        )
                    if not GRADED_PAUSE_RE.search(sec_sound):
                        errors.append(
                            "[缺分级停顿(85分下限拦截)] 【声音】段未写明跨镜/分论点 0.35–0.5 秒（零点三五至零点五秒）清晰换气停顿（05卡三.4）"
                        )
                    if "跨镜无缝抢句" not in sec_sound and "跨镜抢句" not in sec_sound:
                        errors.append(
                            "[缺抢句禁令(85分下限拦截)] 【声音】段『禁止』行缺少『跨镜无缝抢句』条款（05卡三.4）"
                        )

            # 8.5 B 类内容纸面空纸防回归拦截
            if EMPTY_PAPER_RE.search(sec_global + "\n" + sec_shots) and not PAPER_INK_RE.search(sec_global + "\n" + sec_shots):
                errors.append(
                    "[内容纸面空纸假(85分下限拦截)] 检测到『素面文件/素面纸』且未写『浅灰表格线与手写墨迹』，成片会变纯白空纸露假（05卡第七节）"
                )
        return

    if model_checks == "seedance":
        max_dur = 15.0 if norm_model == "seedance-2.0" else 30.0
        min_dur = 4.0
        if duration_known and (total_dur < min_dur - 1e-3 or total_dur > max_dur + 1e-3):
            label_m = norm_model or "Seedance-2.5"
            errors.append(
                f"[Seedance时长超界] {label_m} 仅支持 {int(min_dur)}–{int(max_dur)} 秒，当前总时长为 {total_dur} 秒"
            )
        has_first_last = bool(re.search(r"首尾帧|首帧.{0,8}尾帧|尾帧", body)) or any(
            isinstance(d, dict) and d.get("input") == "first_last" for d in (declarations or [])
        )
        if has_first_last:
            warnings.append(
                "[Seedance首尾帧画幅提醒] 检测到首尾帧用法，Seedance 2.5 系列首尾帧模式画幅须用 adaptive（不传固定 --ratio）"
            )
        has_audio = bool(declared_audios or used_audios)
        has_img = bool(declared_imgs or used_imgs)
        if has_audio:
            if norm_model == "seedance-2.0" and not has_img:
                errors.append("[Seedance音频约束] seedance-2.0 使用参考音频时必须同时配参考图")
            warnings.append("[Seedance音频格式提醒] Seedance 参考音频仅收 mp3/wav（不收 aac），且与首尾帧互斥")
        if norm_model == "seedance-2.5-flash":
            warnings.append("[Seedance清晰度提醒] seedance-2.5-flash 最高支持 720P")
        if char_len > 5000:
            errors.append(f"[字数超限] Seedance（标准网关）提示词上限 5000 字，当前 {char_len} 字")
        neg_attire_match = NEGATIVE_ATTIRE_TRIGGER_RE.search(body)
        if neg_attire_match:
            errors.append(f"[负面服装概率诱发] 检测到点名负面衣物『{neg_attire_match.group(0)}』，请改为纯正面服装描写")
        neg_visual_match = NEGATIVE_VISUAL_TRIGGER_RE.search(body)
        if neg_visual_match:
            errors.append(f"[负面视觉诱发] 检测到否定式点名画面禁用物『{neg_visual_match.group(0)}』，请先在首帧净化并改为纯正面描写")
        return

    if model_checks == "hua_series":
        limit = HUA_SERIES_PROMPT_LIMITS.get(norm_model)
        if limit is not None:
            if char_len > limit:
                errors.append(
                    f"[MultiModal-Hua字数超限] 型号 {model_name} 提示词上限为 {limit} 字，当前 {char_len} 字"
                )
        else:
            if char_len > 15000:
                errors.append(f"[MultiModal-Hua字数超限] 当前提示词 {char_len} 字，超出 MultiModal-Hua 15000 字上限")
            elif char_len > 4000:
                warnings.append(
                    f"[MultiModal-Hua字数提醒] 当前提示词 {char_len} 字，如走 fast/2.0 档上限为 4000 字，hua 2.6flash 上限为 15000 字"
                )
        neg_attire_match = NEGATIVE_ATTIRE_TRIGGER_RE.search(body)
        if neg_attire_match:
            errors.append(f"[负面服装概率诱发] 检测到点名负面衣物『{neg_attire_match.group(0)}』，请改为纯正面服装描写")
        neg_visual_match = NEGATIVE_VISUAL_TRIGGER_RE.search(body)
        if neg_visual_match:
            errors.append(f"[负面视觉诱发] 检测到否定式点名画面禁用物『{neg_visual_match.group(0)}』，请先在首帧净化并改为纯正面描写")
        for bad_word, reason in BANNED_PROP_ACTIONS:
            if bad_word in sec_global or bad_word in sec_shots:
                errors.append(f"[高危道具动作/语义矛盾] 检测到『{bad_word}』：{reason}")
        return

    if model_checks == "kling":
        if re.search(r"(黄铜细字|铭牌特写|精密文字|细小文字|产品特写[^，。；\n]{0,12}(文字|刻度|字样|logo|标牌))", body, re.IGNORECASE):
            errors.append(
                "[可灵产品特写红线] 精密产品文字特写（如黄铜细字、铭牌）严禁用 AI 凭空生成，请一律改用实拍产品特写 + 后期贴片"
            )
        neg_attire_match = NEGATIVE_ATTIRE_TRIGGER_RE.search(body)
        if neg_attire_match:
            errors.append(f"[负面服装概率诱发] 检测到点名负面衣物『{neg_attire_match.group(0)}』，请改为纯正面服装描写")
        neg_visual_match = NEGATIVE_VISUAL_TRIGGER_RE.search(body)
        if neg_visual_match:
            errors.append(f"[负面视觉诱发] 检测到否定式点名画面禁用物『{neg_visual_match.group(0)}』，请先在首帧净化并改为纯正面描写")


def validate_prompt(
    text: str,
    duration: float = None,
    min_rate: float = 6.0,
    max_rate: float = 7.0,
    min_shot_dur: float = 2.5,
    expected_script_dialogue: str = None,
    allow_fixed_camera: bool = False,
    profile="host",
    require_rate=None,
    model_checks="wan",
    declarations=None,
    single_shot: bool = False,
    model_name: str = None,
):
    if profile not in ("host", "story", "visual", "product"):
        raise ValueError("未识别的形式策略")
    host = profile == "host"
    if require_rate is None:
        require_rate = host and not single_shot
    errors = []
    warnings = []
    body = extract_prompt_body(text)

    if not body.strip():
        return False, ["[内容为空] 提示词内容为空"], warnings, {}

    # 1. 四段结构与顺序检测（单镜补拍模式支持免写四段标题的纯文本单镜）
    positions = []
    missing_secs = []
    for sec in SECTIONS:
        m = re.search(rf"^\s*{re.escape(sec)}", body, re.MULTILINE)
        if not m:
            missing_secs.append(sec)
        else:
            positions.append((m.start(), sec))

    plain_single_shot = single_shot and len(positions) == 0

    if not plain_single_shot:
        for sec in missing_secs:
            errors.append(f"[结构缺失] 缺少必需段落：{sec}")
        if len(positions) == 4:
            if [p[0] for p in positions] != sorted([p[0] for p in positions]):
                errors.append("[结构顺序错误] 四段顺序必须为：【总体描述】→【全局约束】→【逐镜头】→【声音】")
        if errors:
            return False, errors, warnings, {}

        sec_overall = body[positions[0][0]:positions[1][0]]
        sec_global = body[positions[1][0]:positions[2][0]]
        sec_shots = body[positions[2][0]:positions[3][0]]
        sec_sound = body[positions[3][0]:]
    else:
        sec_overall = body
        sec_global = body
        sec_shots = body
        sec_sound = body

    # 2. 模板花括号污染检查
    if re.search(r"\{\{.*?\}\}", body):
        errors.append("[变量污染] 正文中包含未解析的 `{{...}}` 模板花括号，模型会将其画成乱码文字")

    # 3. 逐镜头解析
    shots = []
    duration_known = True
    if plain_single_shot:
        m_single = SHOT_PATTERN.search(body)
        if m_single:
            t_start = float(m_single.group(1))
            t_end = float(m_single.group(2))
            if abs(t_start - 0.0) > 1e-3:
                errors.append(f"[时间轴起点错误] 第 1 镜必须从 0 秒开始，当前为 {t_start} 秒")
            dur = round(t_end - t_start, 3)
            if duration is not None and abs(t_end - duration) > 1e-3:
                errors.append(f"[总片长不符] 末镜结束时间 ({t_end}s) 与目标片长 ({duration}s) 不一致")
        elif duration is not None:
            t_start = 0.0
            t_end = float(duration)
            dur = round(t_end, 3)
        else:
            t_start = 0.0
            t_end = 5.0
            dur = 5.0
            duration_known = False

        dlg_text = ""
        if "无台词" not in body and "（无台词）" not in body:
            dlg_text = "".join(re.findall(r'台词[^：:。；\n]*[：:]\s*[「“"](.*?)[」”"]', body))
        shots.append({
            "index": 1,
            "start": t_start,
            "end": t_end,
            "dur": dur,
            "text": body,
            "dialogue": dlg_text,
            "clean_dialogue": count_clean_chars(dlg_text),
        })
        total_dur = t_end
        if duration_known:
            if dur <= 0:
                errors.append(f"[镜头时长非法] 单镜时长 <= 0 ({dur}秒)")
            elif dur + 1e-3 < min_shot_dur:
                errors.append(f"[单镜时长过短] 单镜仅 {dur:.2f} 秒，低于硬底线 {min_shot_dur} 秒")
            if dur < 1.5 - 1e-3 or dur > 15.0 + 1e-3:
                errors.append(f"[单镜时长超界] 单镜补拍模式允许 1.5–15 秒，当前为 {dur} 秒")
    else:
        matches = list(SHOT_PATTERN.finditer(sec_shots))
        if not matches:
            errors.append("[分镜格式错误] 【逐镜头】段未匹配到标准镜头行，格式须为 `镜1（0-3.0秒）...` 或 `第1个镜头（0-3.0秒）...`")
            return False, errors, warnings, {}

        if not host:
            named = re.findall(r"^\s*(?:镜\d+|第\d+个镜头)", sec_shots, re.MULTILINE)
            if len(named) != len(matches):
                errors.append("[镜头格式] 有无法解析的镜头行")
            for idx, match in enumerate(matches, 1):
                if not match.group(3).strip():
                    errors.append(f"第{idx}镜缺画面动作")
                if "{{" in match.group(3):
                    errors.append("存在未完成的模板")
        for idx, m in enumerate(matches):
            t_start = float(m.group(1))
            t_end = float(m.group(2))
            chunk_start = m.start()
            chunk_end = matches[idx + 1].start() if idx + 1 < len(matches) else len(sec_shots)
            full_chunk = sec_shots[chunk_start:chunk_end].strip()

            dlg_match = re.search(r"台词[^：:]*[：:]\s*[「“\"](.*?)[」”\"]", full_chunk)
            dlg_text = dlg_match.group(1) if dlg_match else ""
            if "无台词" in full_chunk or "（无台词）" in full_chunk:
                dlg_text = ""
            elif not dlg_match and "台词" in full_chunk:
                warnings.append(f"[台词引号检查] 第 {idx+1} 镜包含『台词』字样但未用「...」包裹，请检查是否漏提取")

            if not host and "无台词" not in full_chunk:
                dlg_text = "".join(re.findall(r'台词[^：:。；\n]*[：:]\s*[「“"](.*?)[」”"]', full_chunk))
            shots.append({
                "index": idx + 1,
                "start": t_start,
                "end": t_end,
                "dur": round(t_end - t_start, 3),
                "text": full_chunk,
                "dialogue": dlg_text,
                "clean_dialogue": count_clean_chars(dlg_text),
            })

        # 时间轴连续性校验
        if abs(shots[0]["start"] - 0.0) > 1e-3:
            errors.append(f"[时间轴起点错误] 第 1 镜必须从 0 秒开始，当前为 {shots[0]['start']} 秒")

        for i in range(len(shots)):
            s = shots[i]
            if s["dur"] <= 0:
                errors.append(f"[镜头时长非法] 第 {s['index']} 镜时长 <= 0 ({s['start']}-{s['end']}秒)")
            elif s["dur"] + 1e-3 < min_shot_dur:
                errors.append(
                    f"[单镜时长过短] 第 {s['index']} 镜仅 {s['dur']:.2f} 秒，低于硬底线 {min_shot_dur} 秒"
                )
            if host and ("全景" in s["text"] or "航拍" in s["text"]) and s["dur"] + 1e-3 < 3.0:
                errors.append(
                    f"[全景镜时长不足] 第 {s['index']} 镜含全景/航拍描述，时长仅 {s['dur']:.2f} 秒（铁律要求全景独立成镜 >= 3.0 秒）"
                )
            if i > 0:
                prev_end = shots[i - 1]["end"]
                if abs(s["start"] - prev_end) > 1e-3:
                    errors.append(
                        f"[时间切点断层] 第 {i} 镜结束于 {prev_end} 秒，但第 {s['index']} 镜开始于 {s['start']} 秒"
                    )

        total_dur = shots[-1]["end"]
        if single_shot:
            if total_dur < 1.5 - 1e-3 or total_dur > 15.0 + 1e-3:
                errors.append(f"[单镜时长超界] 单镜补拍模式允许 1.5–15 秒，当前总时长为 {total_dur} 秒")
            if len(shots) > 1:
                warnings.append(f"[单镜模式多镜提醒] 当前启用了单镜补拍模式，但分镜包含 {len(shots)} 镜")
        elif model_checks == "wan" and (total_dur < 15.0 - 1e-3 or total_dur > 30.0 + 1e-3):
            warnings.append(f"[时长边界提醒] 当前总片长 {total_dur}s（标准推荐范围为 15~30 秒）")
        if duration is not None and abs(total_dur - duration) > 1e-3:
            errors.append(f"[总片长不符] 末镜结束时间 ({total_dur}s) 与目标片长 ({duration}s) 不一致")

    # 4. 台词字数与语速密度校验（默认围绕 6.0 ~ 7.0 字/秒）
    all_clean_dlg = "".join(s["clean_dialogue"] for s in shots)
    total_chars = len(all_clean_dlg)
    avg_rate = total_chars / total_dur if total_dur > 0 else 0.0

    if require_rate and (avg_rate < min_rate - 1e-3 or avg_rate > max_rate + 1e-3):
        errors.append(
            f"[语速密度超界] 全片去标点共 {total_chars} 字 / {total_dur:.1f}s = {avg_rate:.2f} 字/秒，不在目标带 [{min_rate:.1f}, {max_rate:.1f}] (按所选规则) 内"
        )

    if expected_script_dialogue is not None:
        exp_clean = count_clean_chars(expected_script_dialogue)
        if exp_clean != all_clean_dlg:
            errors.append(
                f"[台词拼接不一致] 逐镜拼接台词与定稿脚本不一致！\n  脚本定稿({len(exp_clean)}字): {exp_clean}\n  逐镜拼接({total_chars}字): {all_clean_dlg}"
            )

    # 5. 多模态指代链闭合检查（参考图 / 参考音频 / 参考视频）
    img_ref_scope = body if plain_single_shot else (sec_global + "\n" + sec_shots)
    av_ref_scope = body if plain_single_shot else (sec_global + "\n" + sec_shots + "\n" + sec_sound)

    declared_imgs, used_imgs = _check_modality_chain(
        "参考图", "图片", "image", IMG_DECL_RE, IMG_REF_RE,
        sec_overall, img_ref_scope, plain_single_shot, not plain_single_shot, errors, warnings
    )
    declared_audios, used_audios = _check_modality_chain(
        "参考音频", "音频", "audio", AUDIO_DECL_RE, AUDIO_REF_RE,
        sec_overall, av_ref_scope, plain_single_shot, False, errors, warnings
    )
    declared_videos, used_videos = _check_modality_chain(
        "参考视频", "视频", "video", VIDEO_DECL_RE, VIDEO_REF_RE,
        sec_overall, av_ref_scope, plain_single_shot, False, errors, warnings
    )
    if declared_videos or used_videos:
        warnings.append(
            "[参考视频计费提醒] 检测到引用参考视频，注意多模态网关等通道会将参考视频时长叠加进计费秒数"
        )

    if not host and not plain_single_shot:
        for sec, part in zip(SECTIONS, (sec_overall, sec_global, sec_shots, sec_sound)):
            if not part.strip()[len(sec):].strip():
                errors.append(sec + "内容为空")
        if profile == "story" and "视线" not in sec_global + sec_shots:
            errors.append("微剧情请交代人物视线或明确本场不涉及视线")

    # 6. 模型专属预检
    _run_model_specific_checks(
        model_checks=model_checks,
        model_name=model_name,
        body=body,
        sec_overall=sec_overall,
        sec_global=sec_global,
        sec_shots=sec_shots,
        sec_sound=sec_sound,
        shots=shots,
        total_dur=total_dur,
        duration_known=duration_known,
        declarations=declarations,
        declared_imgs=declared_imgs,
        used_imgs=used_imgs,
        declared_audios=declared_audios,
        used_audios=used_audios,
        single_shot=single_shot,
        plain_single_shot=plain_single_shot,
        errors=errors,
        warnings=warnings,
    )

    if host and not plain_single_shot:
        # 口播形式约束（01、02 卡）
        if "零文字" not in sec_global and "无字" not in sec_global:
            errors.append("[全局约束缺失] 未在【全局约束】中检测到『零文字/素面无字』纯净画面条款")
        if "视线" not in sec_global:
            errors.append("[全局约束缺失] 未在【全局约束】中检测到『视线对准镜头/锁镜头』A-roll 视线铁律（⑬）")
        if "手掌" not in sec_global:
            warnings.append("[动作边界提醒] 【全局约束】未显式提及『手掌级宽动作』限制")
        if "禁止" not in sec_sound or "匀速念稿" not in sec_sound:
            errors.append("[声音段缺失] 【声音】段缺少『禁止：匀速念稿、播音腔…』高动态防机械禁令")

        if not allow_fixed_camera:
            fixed_hits = []
            for s in shots:
                m_fix = FIXED_CAMERA_RE.search(s["text"])
                if m_fix:
                    fixed_hits.append(f"镜{s['index']}({m_fix.group(1)})")
            if fixed_hits:
                errors.append(
                    f"[退回固定机位(85分下限拦截)] 【逐镜头】检测到固定机位：{', '.join(fixed_hits)}！"
                    "默认要求 0 固定机位全动态运镜；如属特殊题材请传 --allow-fixed-camera"
                )

        if WALKING_TRIGGER_RE.search(sec_global + "\n" + sec_shots):
            if not WALKING_CLEARANCE_RE.search(sec_global + "\n" + sec_shots):
                errors.append(
                    "[走动缺安全距离(85分下限拦截)] 启用了通道走动/跟拍，但未写死『远离侧边桌沿一米以上/保持清晰间隔防腿桌穿模』（01卡㉖）"
                )
            if not WALKING_VERTICAL_RE.search(sec_global + "\n" + sec_shots):
                errors.append(
                    "[走动缺竖线防畸变(85分下限拦截)] 启用了通道走动/跟拍，但未写明『背景竖线平直不畸变』（01卡㉖）"
                )

        for s in shots:
            dlg = s["dialogue"]
            if not dlg:
                continue
            clean_len = len(s["clean_dialogue"])
            shot_rate = clean_len / s["dur"] if s["dur"] > 0 else 0.0
            if clean_len > 24 or shot_rate > 7.8:
                warnings.append(
                    f"[人味配速提醒] 第 {s['index']} 镜台词达 {clean_len} 字 ({shot_rate:.2f}字/s)，略偏挤赶稿；"
                    "建议 1–3 镜均匀控制在 19–22 字以达 P36 级自然连贯语速（01卡㉘）"
                )
            if s["index"] <= 3:
                inner_dlg = re.sub(r"[。！？!?…]+$", "", dlg.strip())
                inner_breaks = re.findall(r"[，,；;、？?！!：:]", inner_dlg)
                if len(inner_breaks) >= 2:
                    warnings.append(
                        f"[两截成镜提醒] 第 {s['index']} 镜句内有 {len(inner_breaks)} 个停顿标点（拆成 {len(inner_breaks)+1} 截），"
                        "建议收拢为「两截成镜（最多1个句内折点）」以提升配音连贯人味（02卡二）"
                    )
        if re.search(r"(前倾贴近镜头|探身贴镜)", sec_global + "\n" + sec_shots):
            if not re.search(r"(不碰桌|不出画|清晰间距)", sec_global + "\n" + sec_shots):
                warnings.append(
                    "[探身安全提醒] 启用了探身贴镜，建议写死『胸口与桌沿保持清晰间距不碰桌、不出画』防穿模（01卡㉖）"
                )

    stats = {
        "shot_count": len(shots),
        "total_duration": total_dur if duration_known else None,
        "total_clean_chars": total_chars,
        "avg_rate": round(avg_rate, 2) if duration_known else 0.0,
        "char_count": len(body),
        "single_shot_mode": single_shot,
        "plain_single_shot": plain_single_shot,
        "declared_images": [f"图片{i}" for i in (declared_imgs or used_imgs)],
        "declared_audios": [f"音频{i}" for i in (declared_audios or used_audios)],
        "declared_videos": [f"视频{i}" for i in (declared_videos or used_videos)],
        "concatenated_dialogue": all_clean_dlg,
        "shots_summary": [
            f"镜{s['index']}({s['start']}-{s['end']}s, {s['dur']}s): {len(s['clean_dialogue'])}字 ({len(s['clean_dialogue'])/s['dur'] if s['dur']>0 else 0:.2f}字/s)"
            for s in shots
        ],
    }
    return len(errors) == 0, errors, warnings, stats


def main():
    parser = argparse.ArgumentParser(description="AI 短视频提示词机器校验器 v1.12.0 四维选卡与单镜轻量模式")
    parser.add_argument("file", help="提示词 Markdown 或文本文件路径")
    parser.add_argument("--duration", type=float, default=None, help="期望总片长（秒）")
    parser.add_argument("--min-rate", type=float, default=6.0, help="允许最低平均语速（字/秒，默认 6.0，基准 6.0~7.0）")
    parser.add_argument("--max-rate", type=float, default=7.0, help="允许最高平均语速（字/秒，默认 7.0，基准 6.0~7.0）")
    parser.add_argument("--min-shot", type=float, default=2.5, help="单镜最短秒数（默认 2.5；单镜补拍默认 1.5）")
    parser.add_argument("--script-dialogue", type=str, default=None, help="与脚本定稿台词全文比对拼接是否一字不差")
    parser.add_argument("--allow-fixed-camera", action="store_true", help="仅特殊题材允许使用固定机位（默认严格拦截）")
    parser.add_argument("--single-shot", action="store_true", help="单镜补拍轻量模式（1.5–15 秒，支持四段式或纯文本单镜）")
    parser.add_argument("--model", type=str, default=None, help="显式指定模型名（未传 --job 时生效，支持别名自动归一）")
    parser.add_argument("--job", type=Path, help="四维选卡任务 JSON。省略时使用原校验方式")
    parser.add_argument('--portrait-out', type=Path, help='输出校验通过的真人四段式提示词')
    args = parser.parse_args()

    def supplied(k):
        return any(v == k or v.startswith(k + "=") for v in sys.argv[1:])

    profile = "host"
    form = {"rate": [6, 7], "minShot": 2.5}
    model_checks = "wan"
    model_name = args.model
    single_shot = bool(args.single_shot)
    task = None

    if args.job:
        from route import resolve
        try:
            task = resolve(args.job)
        except (OSError, ValueError, StopIteration, KeyError) as exc:
            parser.error("选卡失败，检查任务与卡文件 " + str(exc))
        form = task["形式"]
        model_checks = task.get("模型检查")
        model_name = task["选择"][4]
        profile = form["profile"]
        if task.get("单镜模式"):
            single_shot = True
        if profile not in ("host", "visual", "story", "product"):
            parser.error("未登记的表现形式策略")
        if not supplied("--min-shot"):
            args.min_shot = form["minShot"]
        if form["rate"] is not None:
            if not supplied("--min-rate"):
                args.min_rate = form["rate"][0]
            if not supplied("--max-rate"):
                args.max_rate = form["rate"][1]
        print(" × ".join(task["选择"]))
        print("档位 · " + task["档位"])
        if task["档位缺口"]:
            print("档位缺口（推荐时先告诉用户）· " + task["档位缺口"])
        for check in [task["业务验收"]] + task["成片待看"]:
            print("待看片核验 · " + check)
    else:
        if args.model:
            from route import get_card
            try:
                mcard = get_card("models", args.model)
            except ValueError as exc:
                parser.error(str(exc))
            model_checks = mcard.get("checks")
        if single_shot:
            profile = "visual"
            form = {"rate": None, "minShot": 1.5}
            if not supplied("--min-shot"):
                args.min_shot = 1.5

    path = Path(args.file)
    if not path.exists():
        print(f"ERROR: 文件不存在: {path}", file=sys.stderr)
        sys.exit(2)

    text = path.read_text(encoding="utf-8")
    if args.portrait_out:
        if not task or 'portrait_profile' not in task:
            parser.error('--portrait-out 需要带真人出镜的 --job')
        from portrait_feedback import compile_prompt
        text = compile_prompt(text, task['portrait_profile'])
        print('真人提示词', task['portrait_profile'])
    ok, errors, warnings, stats = validate_prompt(
        text,
        duration=args.duration,
        min_rate=args.min_rate,
        max_rate=args.max_rate,
        min_shot_dur=args.min_shot,
        expected_script_dialogue=args.script_dialogue,
        allow_fixed_camera=args.allow_fixed_camera,
        profile=profile,
        require_rate=form["rate"] is not None,
        model_checks=model_checks,
        declarations=task.get("逐镜声明") if task else None,
        single_shot=single_shot,
        model_name=model_name,
    )

    print("==========================================")
    print(f"校验文件: {path.name}")
    print("模型专属检查:", MODEL_CHECK_LABELS.get(model_checks, "未登记"))
    if single_shot:
        print("校验模式: 单镜补拍轻量模式" + ("（纯文本单镜）" if stats.get("plain_single_shot") else "（四段式单镜）"))
    print("==========================================")
    if stats:
        dur_disp = f"{stats['total_duration']} 秒" if stats["total_duration"] is not None else "未指定"
        print(f"- 镜头总数: {stats['shot_count']} 镜 | 总时长: {dur_disp} | 字符数: {stats['char_count']}")
        if form["rate"] is not None:
            print(f"- 台词字数(去标点): {stats['total_clean_chars']} 字 | 平均语速: {stats['avg_rate']} 字/秒 (目标带 {args.min_rate}~{args.max_rate})")
        else:
            print("该形式不设口播配速下限")
        print(f"- 参考图链: {', '.join(stats['declared_images']) if stats['declared_images'] else '无'}")
        if stats["declared_audios"]:
            print(f"- 参考音频链: {', '.join(stats['declared_audios'])}")
        if stats["declared_videos"]:
            print(f"- 参考视频链: {', '.join(stats['declared_videos'])}")
        print("- 分镜明细:")
        for line in stats["shots_summary"]:
            print(f"    {line}")
        print(f"- 台词拼接全文: {stats['concatenated_dialogue']}")
        print("------------------------------------------")

    for w in warnings:
        print(f"⚠️  WARN: {w}")
    for e in errors:
        print(f"❌ ERROR: {e}")

    if ok:
        if args.portrait_out:
            with args.portrait_out.open('x', encoding='utf-8') as target:
                target.write(text)
        print("✅ ALL CHECKS PASSED (机器校验全绿通过)" if not args.job else "提示词检查通过，成片待验")
        sys.exit(0)
    else:
        print(f"🛑 FAILED: 共发现 {len(errors)} 项硬性错误，请修正后再交付！")
        sys.exit(1)


if __name__ == "__main__":
    main()
