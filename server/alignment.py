# -*- coding: utf-8 -*-
"""
课镜 ClassLens · 页级对齐服务（PageAnchor DP，移植自 05_spike 的 align_spike.py）
================================================================================
方法：TF-IDF（中文字符二元组 + ASCII 词，剔除纯虚词二元组）相似度
      = 0.6×IDF加权包含度 + 0.4×余弦（短句对长页文本，纯余弦会被页长稀释）。
DP 三状态转移：
  - forward   正常前进（停留 / 前进 1 页 / 带惩罚跳页）
  - backtrack 带惩罚的有限回退（老师翻回前页重讲），max_back 限制回退步数
  - gap       与所有页相似度都低于 gap_threshold 的句子归"拓展/板书"，
              不强行挂页（输出 extensions，pageNo=null）
另保留两个 spike 级启发式（均可开关，供消融实验）：
  - 回翻线索词 boost（回到/上一页/再强调…，+cue_boost）
  - 热词 boost（句子与页同含热词时 +hotword_boost，热词来自 ASR/课程词表）

消融用法（--ablation）：
  python -m server.alignment --slides ... --transcript ... --out pred.json \
      --ablation no_backtrack|no_gap|no_cue|no_hotwords|all_off|full
依赖：numpy（.venv 已含）。无需 sklearn / jieba。
"""
from __future__ import annotations

import argparse
import json
import math
import re
from collections import Counter
from dataclasses import dataclass, field, replace

import numpy as np

ASCII_WORD = re.compile(r"[a-zA-Z0-9]+")
CJK_RUN = re.compile(r"[\u4e00-\u9fff]+")
NEG = -1e9

# 常见虚词/口语用字：两个字都在集合里的二元组视为功能词，剔除后再算包含度，
# 避免"我们/这个/就是/一下"之类稀释相似度。内容词（可导/条件/洛必达）不受影响。
STOP_CHARS = set(
    "我你他她它它们这那的了是在有和就都而及与着或不也很到说要会让把被对从向于之其此该等吧吗呢啊呀哦嗯"
    "大家上下里中来去看听想知道个一些么什怎为因所但可还再又只才刚已经常非更最太挺好多少几每各另别没无"
    "如果"
)

# 回翻线索词（spike 级启发式，正式版以句向量为主、线索词可保留为辅助特征）
BACKTRACK_CUES = ("回到", "上一页", "前一页", "翻回", "再看一遍", "刚才讲的", "再强调")

# 契约 gapThreshold 默认 0.35 是正式版（句向量尺度）约定；本实现为词面尺度，
# spike 在合成样本上粗调的词面阈值为 0.22。两者按比例换算，API 字段语义不变。
# 详见 docs/server-notes.md「阈值尺度换算」。
CONTRACT_GAP_DEFAULT = 0.35
LEXICAL_GAP_DEFAULT = 0.22
LEXICAL_GAP_SCALE = LEXICAL_GAP_DEFAULT / CONTRACT_GAP_DEFAULT


def tokenize(text: str):
    """中文按字符二元组切（无需分词器，剔除纯虚词二元组），英文/数字按词切。"""
    text = text.lower()
    toks = ASCII_WORD.findall(text)
    for run in CJK_RUN.findall(text):
        if len(run) == 1:
            if run not in STOP_CHARS:
                toks.append(run)
        else:
            toks.extend(
                run[i:i + 2] for i in range(len(run) - 1)
                if not (run[i] in STOP_CHARS and run[i + 1] in STOP_CHARS)
            )
    return toks


def tfidf_matrix(docs):
    n = len(docs)
    df = Counter()
    tfs = []
    for d in docs:
        c = Counter(d)
        tfs.append(c)
        for t in c:
            df[t] += 1
    vocab = sorted(df)
    idx = {t: i for i, t in enumerate(vocab)}
    m = np.zeros((n, len(vocab)))
    for r, c in enumerate(tfs):
        for t, cnt in c.items():
            idf = math.log((n + 1) / (df[t] + 1)) + 1.0
            m[r, idx[t]] = (1.0 + math.log(cnt)) * idf
    norms = np.linalg.norm(m, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return m / norms


def similarity_matrix(pages_text, sentences_text):
    """短句 vs 长页文本：余弦会被页长稀释，故用 包含度(IDF加权) 0.6 + 余弦 0.4 混合。"""
    page_toks = [tokenize(t) for t in pages_text]
    sent_toks = [tokenize(t) for t in sentences_text]
    docs = page_toks + sent_toks
    n = len(docs)
    df = Counter()
    for d in docs:
        for t in set(d):
            df[t] += 1
    idf = {t: math.log((n + 1) / (df[t] + 1)) + 1.0 for t in df}

    m = tfidf_matrix(docs)
    p = len(pages_text)
    cos = m[:p] @ m[p:].T  # (P, Ns)

    page_sets = [set(d) for d in page_toks]
    cont = np.zeros((p, len(sent_toks)))
    for j, d in enumerate(sent_toks):
        c = Counter(d)
        total = sum(idf[t] for t in c)
        if total == 0:
            continue
        for pi, ps in enumerate(page_sets):
            covered = sum(idf[t] for t in c if t in ps)
            cont[pi, j] = covered / total
    return 0.6 * cont + 0.4 * cos


def dp_align(S, gap_threshold=0.22, allow_backtrack=True, back_penalty=0.05,
             max_back=2, jump_penalty=0.2, gap_entry=0.05, gap_exit=0.10):
    """返回每个句子的状态序列：0..P-1 为页索引，P 为 GAP。"""
    P, N = S.shape
    GAP = P
    ns = P + 1
    dp = np.full((N, ns), NEG)
    parent = np.full((N, ns), -1, dtype=int)

    def emit(s, i):
        return gap_threshold if s == GAP else float(S[s, i])

    def trans(q, p):
        if p == GAP:
            return 0.0 if q == GAP else -gap_entry
        if q == GAP:
            return -gap_exit
        if p == q or p == q + 1:
            return 0.0
        if p > q + 1:
            return -jump_penalty * (p - q - 1)
        if allow_backtrack and q - p <= max_back:
            return -back_penalty * (q - p)
        return NEG

    for s in range(ns):
        dp[0, s] = emit(s, 0)
    for i in range(1, N):
        for p in range(ns):
            e = emit(p, i)
            best, bq = NEG, -1
            for q in range(ns):
                if dp[i - 1, q] <= NEG / 2:
                    continue
                t = trans(q, p)
                if t <= NEG / 2:
                    continue
                v = dp[i - 1, q] + t + e
                if v > best:
                    best, bq = v, q
            dp[i, p] = best
            parent[i, p] = bq
    last = int(np.argmax(dp[N - 1]))
    states = [last]
    for i in range(N - 1, 0, -1):
        last = int(parent[i, last])
        states.append(last)
    states.reverse()
    return states


@dataclass
class AlignParams:
    """对齐参数（全部可开关，供消融实验）。gap_threshold 为词面尺度。"""
    gap_threshold: float = LEXICAL_GAP_DEFAULT
    allow_backtrack: bool = True
    back_penalty: float = 0.05
    max_back: int = 2
    jump_penalty: float = 0.2
    gap_entry: float = 0.05
    gap_exit: float = 0.10
    cue_boost: float = 0.25          # 回翻线索词启发式；0=关闭
    hotword_boost: float = 0.15      # 热词命中 boost；0=关闭
    hotwords: tuple = field(default_factory=tuple)

    def to_dict(self):
        return {
            "gapThreshold": self.gap_threshold,
            "allowBacktrack": self.allow_backtrack,
            "backPenalty": self.back_penalty,
            "maxBack": self.max_back,
            "jumpPenalty": self.jump_penalty,
            "backtrackCueBoost": self.cue_boost,
            "hotwordBoost": self.hotword_boost,
            "hotwords": list(self.hotwords),
        }


def params_from_job_options(options: dict | None) -> AlignParams:
    """把契约 JobCreateRequest.options 映射为词面尺度对齐参数。

    gapThreshold 按 LEXICAL_GAP_SCALE 换算（契约 0.35 → 词面 0.22），
    保证默认行为与 spike 验证过的合成样本一致；用户显式传值同比例缩放。
    """
    options = options or {}
    contract_gap = float(options.get("gapThreshold", CONTRACT_GAP_DEFAULT))
    return AlignParams(
        gap_threshold=contract_gap * LEXICAL_GAP_SCALE,
        allow_backtrack=bool(options.get("allowBacktrack", True)),
        hotwords=tuple(options.get("hotwords") or ()),
    )


# 消融预设：在基线参数上叠加的开关（--ablation 用）
ABLATION_PRESETS = {
    "full": {},
    "no_backtrack": {"allow_backtrack": False},
    "no_gap": {"gap_threshold": -1.0},          # gap 发射分恒负 → 永不选 gap
    "no_cue": {"cue_boost": 0.0},
    "no_hotwords": {"hotwords": (), "hotword_boost": 0.0},
    "all_off": {"allow_backtrack": False, "gap_threshold": -1.0,
                "cue_boost": 0.0, "hotwords": (), "hotword_boost": 0.0},
}


def apply_ablation(params: AlignParams, name: str) -> AlignParams:
    if name not in ABLATION_PRESETS:
        raise ValueError(f"未知消融预设: {name}（可选: {sorted(ABLATION_PRESETS)}）")
    return replace(params, **ABLATION_PRESETS[name])


def boost_backtrack_cues(S, sentences, cue_boost=0.25):
    """回翻线索词启发式：含线索词且与某页有词面锚定(S>0.1)时给该页 +cue_boost。"""
    hits = 0
    if cue_boost <= 0:
        return hits
    for j, sent in enumerate(sentences):
        if any(c in sent["text"] for c in BACKTRACK_CUES):
            boosted = False
            for p in range(S.shape[0]):
                if S[p, j] > 0.1:
                    S[p, j] = min(1.0, S[p, j] + cue_boost)
                    boosted = True
            if boosted:
                hits += 1
    return hits


def boost_hotwords(S, pages_meta, sentences, hotwords, hotword_boost=0.15):
    """热词接口：句子与页同含热词且已有词面锚定(S>0.1)时 +hotword_boost。

    热词来自 options.hotwords / 课程词表；MockASR 下同时提升含热词句的置信度。
    """
    hits = 0
    if not hotwords or hotword_boost <= 0:
        return hits
    for j, sent in enumerate(sentences):
        matched = [h for h in hotwords if h and h in sent["text"]]
        if not matched:
            continue
        boosted = False
        for p, page in enumerate(pages_meta):
            if any(h in page.get("text", "") for h in matched) and S[p, j] > 0.1:
                S[p, j] = min(1.0, S[p, j] + hotword_boost)
                boosted = True
        if boosted:
            hits += 1
    return hits


def build_result(lesson_id, pages_meta, sentences, S, states, params):
    """与 spike 输出同构：sentencePages/sentenceStates/boundaries/pages/extensions。"""
    P = len(pages_meta)
    GAP = P
    sentence_pages, sentence_states = {}, {}
    page_sentences = {p: [] for p in range(P)}
    page_backtrack = {p: False for p in range(P)}
    boundaries = []
    last_page = None
    gap_runs = []
    cur_run = []

    for i, sent in enumerate(sentences):
        st = states[i]
        sid = sent["id"]
        if st == GAP:
            sentence_pages[sid] = None
            sentence_states[sid] = "gap"
            cur_run.append(i)
            continue
        if cur_run:
            gap_runs.append(cur_run)
            cur_run = []
        page_sentences[st].append(i)
        sentence_pages[sid] = pages_meta[st]["pageNo"]
        if last_page is not None and st != last_page:
            kind = "backtrack" if st < last_page else "advance"
            if kind == "backtrack":
                page_backtrack[st] = True
                sentence_states[sid] = "backtrack"
            else:
                sentence_states[sid] = "forward"
            boundaries.append({
                "pageNo": pages_meta[st]["pageNo"],
                "startMs": sent["startMs"],
                "confidence": round(float(np.clip(S[st, i], 0, 1)), 3),
                "kind": kind,
            })
        else:
            sentence_states[sid] = "forward"
        last_page = st
    if cur_run:
        gap_runs.append(cur_run)

    pages_out = []
    for p in range(P):
        idxs = page_sentences[p]
        if not idxs:
            continue
        confs = [float(S[p, i]) for i in idxs]
        pages_out.append({
            "pageNo": pages_meta[p]["pageNo"],
            "title": pages_meta[p].get("title", ""),
            "startMs": min(sentences[i]["startMs"] for i in idxs),
            "endMs": max(sentences[i]["endMs"] for i in idxs),
            "confidence": round(float(np.mean(confs)), 3),
            "revisited": page_backtrack[p],
            "sentenceIds": [sentences[i]["id"] for i in idxs],
        })

    extensions = []
    for k, run in enumerate(gap_runs, 1):
        extensions.append({
            "id": f"ext_{k}",
            "startMs": sentences[run[0]]["startMs"],
            "endMs": sentences[run[-1]]["endMs"],
            "kind": "other",  # 正式版由生成阶段启发式标注 board/digression
            "sentenceIds": [sentences[i]["id"] for i in run],
        })

    return {
        "lessonId": lesson_id,
        "method": "tfidf-charbigram-dp-v0",
        "params": params,
        "sentencePages": sentence_pages,
        "sentenceStates": sentence_states,
        "boundaries": boundaries,
        "pages": pages_out,
        "extensions": extensions,
    }


def align_lesson(lesson_id, pages_meta, sentences, params: AlignParams | None = None):
    """完整对齐入口：相似度 → 线索词/热词 boost → DP → 结果。

    pages_meta: [{pageNo,title,text}]；sentences: [{id,text,startMs,endMs,...}]。
    无课件（pages_meta 为空）时所有句子归 gap（仅转写与分段笔记）。
    """
    params = params or AlignParams()
    sentences = sorted(sentences, key=lambda s: s["startMs"])
    pages_meta = sorted(pages_meta, key=lambda p: p["pageNo"])
    if not sentences:
        # 空转写（如静音音频）：无页锚、无边界、无拓展段
        return build_result(lesson_id, pages_meta, [],
                            np.zeros((len(pages_meta), 0)), [], params.to_dict())
    if not pages_meta:
        states = [0] * len(sentences)  # P=0 → GAP=0
        S = np.zeros((0, len(sentences)))
        return build_result(lesson_id, pages_meta, sentences, S, states,
                            params.to_dict())
    S = similarity_matrix([p.get("text", "") for p in pages_meta],
                          [s["text"] for s in sentences])
    cue_hits = boost_backtrack_cues(S, sentences, params.cue_boost)
    hotword_hits = boost_hotwords(S, pages_meta, sentences,
                                  params.hotwords, params.hotword_boost)
    states = dp_align(S, gap_threshold=params.gap_threshold,
                      allow_backtrack=params.allow_backtrack,
                      back_penalty=params.back_penalty, max_back=params.max_back,
                      jump_penalty=params.jump_penalty,
                      gap_entry=params.gap_entry, gap_exit=params.gap_exit)
    pd = params.to_dict()
    pd["cueHits"] = cue_hits
    pd["hotwordHits"] = hotword_hits
    return build_result(lesson_id, pages_meta, sentences, S, states, pd)


def main():
    ap = argparse.ArgumentParser(description="课镜页级对齐（TF-IDF + DP，含消融开关）")
    ap.add_argument("--slides", required=True, help="课件页文本 JSON：[{pageNo,title,text}]")
    ap.add_argument("--transcript", required=True,
                    help="转写 JSON：{lessonId,sentences:[{id,text,startMs,endMs}]}")
    ap.add_argument("--out", required=True, help="输出 pred.json")
    ap.add_argument("--gap-threshold", type=float, default=LEXICAL_GAP_DEFAULT,
                    help="词面尺度 gap 阈值（spike 默认 0.22；契约 0.35 为句向量尺度）")
    ap.add_argument("--back-penalty", type=float, default=0.05)
    ap.add_argument("--max-back", type=int, default=2)
    ap.add_argument("--jump-penalty", type=float, default=0.2)
    ap.add_argument("--no-backtrack", action="store_true", help="关闭回翻边（对照实验用）")
    ap.add_argument("--hotwords", default="", help="逗号分隔热词，如：洛必达,偏导数")
    ap.add_argument("--ablation", default="full", choices=sorted(ABLATION_PRESETS),
                    help="消融预设：full/no_backtrack/no_gap/no_cue/no_hotwords/all_off")
    args = ap.parse_args()

    with open(args.slides, encoding="utf-8") as f:
        pages_meta = json.load(f)
    with open(args.transcript, encoding="utf-8") as f:
        tr = json.load(f)

    params = AlignParams(
        gap_threshold=args.gap_threshold,
        allow_backtrack=not args.no_backtrack,
        back_penalty=args.back_penalty,
        max_back=args.max_back,
        jump_penalty=args.jump_penalty,
        hotwords=tuple(w.strip() for w in args.hotwords.split(",") if w.strip()),
    )
    params = apply_ablation(params, args.ablation)
    result = align_lesson(tr.get("lessonId", "les_unknown"), pages_meta,
                          tr["sentences"], params)
    result["ablation"] = args.ablation

    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    n_gap = sum(1 for v in result["sentenceStates"].values() if v == "gap")
    n_back = sum(1 for v in result["sentenceStates"].values() if v == "backtrack")
    print(f"[align] ablation={args.ablation} {len(tr['sentences'])} 句 → "
          f"{len(result['pages'])} 页, {len(result['boundaries'])} 个边界, "
          f"{n_gap} 句 gap, {n_back} 句回翻")
    print(f"[align] 输出: {args.out}")


if __name__ == "__main__":
    main()
