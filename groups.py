"""Build contiguous observation intervals without computing the operator's decision."""

import csv
import io


def summarize(packet):
    """Encode every slot, including gaps. Keep the first and peak receipts for each span."""
    lookup = {}
    for row in csv.DictReader(io.StringIO(packet["receipts"])):
        row = {key: int(val) for key, val in row.items()}
        key = row["frame"]
        if key in lookup or key not in range(1, packet["required_frames"] + 1):
            raise ValueError("Unexpected or duplicate frame number")
        lookup[key] = row
    limit = packet["budget_us"]
    spans = []
    last = None
    for number in range(1, packet["required_frames"] + 1):
        row = lookup.get(number)
        if row is None:
            state = "缺行"
            sample = dict(frame=number, ready_us=None)
        else:
            start = "已超期" if row["start_lag_us"] > limit else "按时"
            end = "已超期" if row["ready_us"] > limit else "按时"
            check = "一致" if row["read_ok"] else "不一致"
            state = f"提交{start}，返回{end}，读回{check}"
            sample = {k: row[k] for k in ("frame", "start_lag_us", "ready_us")}
        if state != last:
            spans.append(dict(start=number, end=number, observation=state,
                              first=sample, peak=sample))
            last = state
        else:
            spans[-1]["end"] = number
            if row and row["ready_us"] > spans[-1]["peak"]["ready_us"]:
                spans[-1]["peak"] = sample

    if sum(item["end"] - item["start"] + 1 for item in spans
           if item["observation"] != "缺行") != packet["skill_stats"]["count"]:
        raise ValueError("Skill summary and interval count disagree")
    if max(row["ready_us"] for row in lookup.values()) != packet["skill_stats"]["max"]:
        raise ValueError("Skill and span peaks disagree")
    return dict(required_frames=packet["required_frames"], budget_us=limit,
                skill_stats=packet["skill_stats"], spans=spans)


GROUP_PROMPT = """你是现场拍摄实验的复核员。请向采集员解释本次短测能否跟上帧率，优先查哪一步，给出一条回执证据。
输入按时间列出全部连续区间 spans。每段有同样的提交、返回、读回状态。
first 是该段第一帧，peak 是该段总延迟最大的帧。budget_us 是每帧预算，单位微秒。
start_lag_us 从计划时刻算到写入开始，ready_us 从计划时刻算到刷盘返回，二者都从零算起。
SkillHub 的统计用于复核峰值和样本数。离群不等同于超期。不得臆测设备故障或真实丢帧。

按优先顺序判断，只选择第一条适用的规则，并从对应回执复制 frame 和 ready_us：
1. 有“缺行”段，选 REPEAT，使用该段 first，ready_us 必须是 null。
2. 有“读回不一致”段，选 CHECK_DATA，使用该段 first。
3. 有“返回已超期”段，选时间最早的这种段的 first，不能用后面的更慢帧。
   对该段，若“提交已超期”选 CHECK_START，排查提交前的调度。若“提交按时”选 REDUCE_RATE，建议先降帧率再测。
4. 其余情况选 SAMPLE_OK，用全局最高 ready_us 对应的 peak，并列取最早一帧。结论仅适用于这次短测。
explanation 写一句简短中文，向采集员说明关键帧的证据和建议。不要输出思考过程。"""


def timeline(packet):
    """Short chronological table with the same observations. No answer key."""
    compressed = summarize(packet)
    rows = []
    for span in compressed["spans"]:
        first, peak = span["first"], span["peak"]
        reading = first.get("start_lag_us")
        rows.append(
            f'帧号 {span["start"]}–{span["end"]} | {span["observation"]} | '
            f'首帧 {first["frame"]} | 首帧提交延迟 {reading if reading is not None else "null"} | '
            f'首帧总用时 {first["ready_us"] if first["ready_us"] is not None else "null"} | '
            f'本区间最慢帧 {peak["frame"]} | 最慢总用时 {peak["ready_us"] if peak["ready_us"] is not None else "null"}'
        )
    return dict(required_frames=packet["required_frames"], budget_us=packet["budget_us"],
                skill_stats=packet["skill_stats"], observations=rows)


TIMELINE_PROMPT = """你是实验室现场记录员。请用这次短测的回执回答：现在应该先做什么？哪一帧支持这个建议？
输入 observations 内各行按帧号递增顺序列出。每一行包含一组连续的帧，首帧是该行最早的帧号。
时间单位微秒，budget_us 为每帧预算。SkillHub 的统计离群点与超期是不同的判断。不能只看平均值。
仅从下列流程选择一条操作，按顺序判断，跳过不满足条件的步骤：
1. 任何一行显示缺行，选 REPEAT。填该行首帧号，ready_us 为 null，要求重新采样。
2. 任何一行显示读回不一致，选 CHECK_DATA。填该行首帧号与首帧总用时，要求核对文件。
3. 从最上面一行开始扫描，一遇到“返回已超期”就停。只使用这行的首帧号与首帧总用时。
   此时忽略后续行，即使后续有更大延迟或提交已超期。只看所选这一行：
   提交按时、返回已超期 → REDUCE_RATE，建议降帧率复测；
   提交已超期、返回已超期 → CHECK_START，建议先查提交前的调度。
4. 若没有上述情况，选 SAMPLE_OK。用统计中 max 对应的最慢帧号与最慢总用时，并列取最早帧。
frame 只能填写实际帧号。ready_us 填原始总用时，不要换单位。
explanation 用一到两句自然中文解释证据和建议，用“第几帧”表述，不推断设备损坏、真实丢帧或长期性能。"""


def landmarks(packet):
    """Summarize independent telemetry channels with no cross-channel action selection."""
    rows = []
    ids = set()
    for row in csv.DictReader(io.StringIO(packet["receipts"])):
        receipt = {k: int(v) for k, v in row.items()}
        if receipt["frame"] in ids or not 1 <= receipt["frame"] <= packet["required_frames"]:
            raise ValueError("Unexpected frame identity")
        ids.add(receipt["frame"])
        rows.append(receipt)
    n = packet["required_frames"]
    missing = sorted(set(range(1, n + 1)) - ids)
    budget = packet["budget_us"]
    metrics = packet["skill_stats"]
    if metrics["count"] != len(rows):
        raise ValueError("Unexpected skill count")
    event_channels = {
        "读回失败": [r for r in rows if r["read_ok"] == 0],
        "刷盘返回超过期限": [r for r in rows if r["ready_us"] > budget],
        "开始写入前已超过期限": [r for r in rows if r["start_lag_us"] > budget],
        "达到技能统计的峰值": [r for r in rows if r["ready_us"] == metrics["max"]],
    }
    if not event_channels["达到技能统计的峰值"]:
        raise ValueError("No matching peak in receipts")
    return {
        "required_frames": n, "budget_us": budget, "skill_stats": metrics,
        "unobserved_frame_ids": missing,
        "channels": {label: {"count": len(items), "first": items[0] if items else None}
                     for label, items in event_channels.items()},
    }


LANDMARK_PROMPT = """采集员需要一条行动建议、一条帧证据和一句解释。
输入为同一次短测的独立统计通道。count 为次数，first 为该通道首次出现的原始回执。
先检查以下条件，按先后次序选择动作。输出 frame、ready_us 都使用同一帧的原值。
· unobserved_frame_ids 不为空：REPEAT，引用最早缺失编号，ready_us=null，重新采样。
· 否则若读回失败：CHECK_DATA，引用首个读回失败帧，核对文件。
· 否则若有刷盘返回超过期限：引用“刷盘返回超过期限”的 first。只分析这一帧。
  若这一帧的 start_lag_us 小于等于 budget_us，说明它按时提交，选 REDUCE_RATE，建议降低帧率复测。
  若这一帧的 start_lag_us 大于 budget_us，说明它提交之前已经迟到，选 CHECK_START，建议先检查调度。
  开始超期和返回超期可能是不同帧，不能改用后面发生的事件。
· 其他：SAMPLE_OK，用“达到技能统计的峰值”中的首帧作为证据。结论仅限此轮短测。
不要拿 IQR 判定超期。explanation 使用一句中文，写出关键帧号和可直接执行的建议。
时间为微秒。不要推断盘坏了、真实相机丢帧或长期性能。"""
