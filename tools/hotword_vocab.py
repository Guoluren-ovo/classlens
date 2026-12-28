# -*- coding: utf-8 -*-
"""百炼热词表管理（paraformer-v2 课程词表）——补齐 ASR_HOTWORD_VOCAB_ID 缺件。

用法（classlens 根目录）：
  python tools/hotword_vocab.py create          # 创建课程词表，打印 vocabulary_id
  python tools/hotword_vocab.py get <id>        # 查询词表内容
  python tools/hotword_vocab.py list            # 列出本 prefix 词表
  python tools/hotword_vocab.py delete <id>     # 删除词表

密钥从 classlens.env 读 ASR_API_KEY（进程内使用，绝不打印）。
API：POST https://dashscope.aliyuncs.com/api/v1/services/audio/asr/customization
     body＝{"model":"speech-biasing","input":{"action":…}}（旧 /api/v1/vocabularies 已 404）。
约束：prefix ≤10 字符小写字母数字；weight 1–5（建议 4）；每表 ≤500 词；
     target_model 须与转写模型一致（paraformer-v2）。
"""
import json
import os
import re
import sys
import urllib.request

BASE = "https://dashscope.aliyuncs.com/api/v1/services/audio/asr/customization"
PREFIX = "classlens"
TARGET_MODEL = "paraformer-v2"

# 课程词表（高数演示课＋横测热词对；weight=4 为官方建议常用值）
WORDS = [
    ("洛必达", 4), ("去心邻域", 4), ("等价无穷小", 4), ("泰勒展开", 4),
    ("夹逼准则", 4), ("无穷小", 3), ("邻域", 3), ("导数", 3),
    ("微积分", 3), ("极限", 3),
]


def load_key() -> str:
    env = os.path.join(os.path.dirname(__file__), "..", "classlens.env")
    with open(env, encoding="utf-8") as f:
        for line in f:
            m = re.match(r"^ASR_API_KEY=\s*(\S+)", line)
            if m:
                return m.group(1)
    raise SystemExit("ASR_API_KEY not found in classlens.env")


def call(method: str, url: str, key: str, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": "Bearer " + key,
        "Content-Type": "application/json",
    })
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode() or "{}")


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "create"
    key = load_key()
    base = os.environ.get("DASHSCOPE_BASE", BASE)

    def post(action: str, **extra):
        body = {"model": "speech-biasing",
                "input": dict(action=action, **extra)}
        status, resp = call("POST", base, key, body)
        print("status:", status)
        print(json.dumps(resp, ensure_ascii=False, indent=2))
        return status, resp

    if cmd == "create":
        status, resp = post("create_vocabulary", target_model=TARGET_MODEL, prefix=PREFIX,
                            vocabulary=[{"text": t, "weight": w, "lang": "zh"} for t, w in WORDS])
        if status == 200:
            print("VOCAB_ID=" + str(resp.get("output", {}).get("vocabulary_id")))
    elif cmd == "get":
        post("query_vocabulary", vocabulary_id=sys.argv[2])
    elif cmd == "list":
        post("list_vocabulary", prefix=PREFIX, page_index=0, page_size=20)
    elif cmd == "delete":
        post("delete_vocabulary", vocabulary_id=sys.argv[2])
    else:
        raise SystemExit("unknown cmd: " + cmd)


if __name__ == "__main__":
    main()