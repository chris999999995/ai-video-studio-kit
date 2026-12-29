"""静态价格屏的配置核对。与字幕是否显示无关。"""
import re
import unicodedata
from decimal import Decimal
from math import isfinite

_NUMBER = r"(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?"
_MONEY = re.compile(rf"¥\s*({_NUMBER})|(?<![0-9.])({_NUMBER})\s*(?:元|块钱)")


def amounts(text):
    text = unicodedata.normalize("NFKC", text)
    return {Decimal((a or b).replace(",", "")) for a, b in _MONEY.findall(text)}


def check_prices(spec, timeline):
    errors, warnings, matched = [], [], []
    screens = {}
    captions = []
    for cap in spec.get("captions", []):
        values = amounts("".join(s["text"] for s in cap.get("segments", [])))
        if values:
            captions.append((float(cap["start"]), float(cap["end"]), values))

    for i, card in enumerate(spec.get("static_price_screens", [])):
        label = f"static_price_screens[{i}]"
        if "start" in card and "end" in card:
            start, end = float(card["start"]), float(card["end"])
        elif card.get("seg") in timeline:
            a, b = timeline[card["seg"]]
            start = a + float(card.get("start_off", 0))
            end = b + float(card.get("end_off", 0))
        else:
            warnings.append(f"{label} 无时间轴，未比对")
            continue
        items = card.get("screens", [])
        if not items or not isfinite(end - start) or start >= end:
            errors.append(f"{label} 缺屏或时间无效")
            continue
        cursor = start
        for j, item in enumerate(items):
            # 与 draw_static_price_screens 保持一致，末屏填满剩余时间。
            length = (float(item["dur"]) if "dur" in item else
                      (end - start) * float(item.get("ratio", 1 / len(items))))
            if not isfinite(length) or length <= 0 or cursor >= end:
                errors.append(f"{label}.screens[{j}] 无有效展示时间")
                break
            left = cursor
            cursor = end if j == len(items) - 1 else min(end, cursor + length)
            where = f"{label}.screens[{j}] {left:.3f}–{cursor:.3f}s"
            price = amounts(str(item.get("big_text", "")) + str(item.get("unit", "")))
            # 以字幕中点归属单屏，避免切点附近仅擦边的相邻报价。
            spoken_text = set()
            for a, b, values in captions:
                if a < b and left <= (a + b) / 2 < cursor:
                    spoken_text.update(values)
            screens[i, j] = price, spoken_text
            if not price and not spoken_text:
                continue
            if len(price) != 1 or len(spoken_text) != 1:
                warnings.append(f"{where} 卡片或同期字幕缺少唯一可识别金额，待核")
            elif price != spoken_text:
                errors.append(f"{where} 卡片 {next(iter(price))} 元与字幕 {next(iter(spoken_text))} 元冲突")
            else:
                matched.append(f"{where} {next(iter(price))} 元")

    facts = spec.get("business_facts", [])
    if not isinstance(facts, list):
        errors.append("business_facts 应为数组")
        facts = []
    for k, fact in enumerate(facts):
        try:
            i, j = fact["card"], fact["screen"]
            expected = Decimal(str(fact["amount_yuan"]))
            if type(i) is not int or type(j) is not int or not expected.is_finite() or expected < 0:
                raise ValueError
            price, caption = screens[i, j]
        except (KeyError, TypeError, ValueError, ArithmeticError):
            errors.append(f"business_facts[{k}] 格式错误或指定屏缺失，无法核对")
            continue
        for name, actual in (("卡片", price), ("字幕", caption)):
            if actual != {expected}:
                errors.append(f"business_facts[{k}] 第{i + 1}卡第{j + 1}屏{name}缺失或不符合 {expected} 元")
    return {"price_errors": errors, "price_warnings": warnings, "price_matches": matched,
            "business_facts_supplied": bool(facts), "audio_transcript_checked": False,
            "visual_reviewed": False}
