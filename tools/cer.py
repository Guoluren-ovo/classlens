# -*- coding: utf-8 -*-
"""CER（字错误率）与热词召回计算，供 12/21 ASR 双轨横测与纠错统计使用。
用法：python tools/cer.py gold.txt hyp.txt [--hotwords 洛必达,偏导数,拉格朗日中值定理]
口径：去空白与标点后按字符编辑距离；CER = distance / len(gold_chars)。热词召回 = hyp 中出现次数 / gold 中出现次数。"""
import sys, io, re, json, argparse

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
PUNCT = re.compile(r'[\W_]+', re.UNICODE)  # 去空白与标点（含中文标点），保留汉字/字母/数字

def norm(s):
    return PUNCT.sub('', s)

def edit_distance(a, b):
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]

def cer(gold, hyp):
    g, h = norm(gold), norm(hyp)
    if not g:
        return {'goldChars': 0, 'distance': 0, 'cer': None}
    d = edit_distance(g, h)
    return {'goldChars': len(g), 'hypChars': len(h), 'distance': d, 'cer': round(d / len(g), 4)}

def hotword_recall(gold, hyp, words):
    g, h = norm(gold), norm(hyp)
    out = {}
    for w in words:
        w = norm(w)
        if not w:
            continue
        gc, hc = g.count(w), h.count(w)
        out[w] = {'gold': gc, 'hyp': hc, 'recall': round(min(hc, gc) / gc, 4) if gc else None}
    return out

if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('gold'); ap.add_argument('hyp')
    ap.add_argument('--hotwords', default='')
    args = ap.parse_args()
    gold = open(args.gold, encoding='utf-8').read()
    hyp = open(args.hyp, encoding='utf-8').read()
    report = cer(gold, hyp)
    if args.hotwords:
        report['hotwords'] = hotword_recall(gold, hyp, args.hotwords.split(','))
    print(json.dumps(report, ensure_ascii=False, indent=2))