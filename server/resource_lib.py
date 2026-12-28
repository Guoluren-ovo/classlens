# -*- coding: utf-8 -*-
"""资源库 v2：公共资源（种子＋用户投稿）＋我的资料＋AI 分区归类＋文件上传。

- 种子资源在 server/resources_seed.json（72 条，覆盖 4 大分区 / 12 个二级分类 / 35 个三级知识点）。
- 用户资料/SQLite resources 表；单用户演示环境（无账号鉴权），公开资源为服务端共享池。
- 分类字段：domain / category / subcategory / difficulty / audience / tags / summary / aiReason /
  classifiedBy（dashscope=真模型，mock=演示口径，rule=规则回退，manual=用户手动调整，curated=种子预分类）。
- 旧 GET /api/v1/resources 的 keywords/major/grade/limit 语义保持兼容（keywords 匹配 title+tags）。
"""
from __future__ import annotations

import io
import json
import os
import re
import uuid
import zipfile
from collections import Counter
from pathlib import Path
from urllib.parse import urlparse

from . import ai as ai_mod
from . import config, resource_taxonomy as rtax, storage

SEED_PATH = Path(__file__).resolve().parent / "resources_seed.json"
KINDS = ("video", "article", "doc", "tool", "course")


class ResourceError(RuntimeError):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


# ---------- 种子资源 ----------

_SEED_CACHE: list[dict] | None = None


def _enrich_seed(raw: dict, idx: int) -> dict:
    domain = raw.get("domain") or "other"
    d = rtax.domain_info(domain)
    item = dict(raw)
    item.setdefault("tags", [])
    item.setdefault("note", "")
    item.setdefault("summary", raw.get("note") or "")
    item.setdefault("difficulty", "入门")
    item.setdefault("audience", raw.get("grade") or "本科通用")
    item.setdefault("audienceRole", "all")
    dom = domain
    item.setdefault("subject", ("软件测试" if dom == "cs" and item.get("category") == "软件测试"
                               else {"cs": "软件工程", "math": "高等数学", "english": "大学英语",
                                     "general": "通识"}.get(dom, "通识")))
    item.setdefault("course", item.get("category") or "通识")
    item.setdefault("teachStage", "")
    item.setdefault("aiReason", "")
    item.setdefault("origin", "seed")
    item.setdefault("status", "public")
    item.setdefault("contributor", "课镜资源组")
    item.setdefault("classifiedBy", "curated")
    item["id"] = item.get("id") or f"res_seed_{idx + 1:03d}"
    item["domain"] = domain
    item["domainLabel"] = d["label"]
    item["category"] = raw.get("category") or "综合资料"
    item["subcategory"] = raw.get("subcategory") or "其他资料"
    item["fileUrl"] = ""
    item["fileName"] = ""
    item["fileSize"] = 0
    item["mime"] = ""
    item["createdAt"] = ""
    item["publishedAt"] = ""
    return item


def seed_resources() -> list[dict]:
    global _SEED_CACHE
    if _SEED_CACHE is None:
        raw = json.loads(SEED_PATH.read_text(encoding="utf-8"))
        _SEED_CACHE = [_enrich_seed(r, i) for i, r in enumerate(raw)]
    return _SEED_CACHE


# ---------- 行 → Resource ----------

def _file_url(rid: str, row_file_path: str | None) -> str:
    if row_file_path:
        return f"/api/v1/resources/{rid}/file"
    return ""


def row_to_resource(row) -> dict:
    if isinstance(row, dict):
        return row
    rid = row["resource_id"]
    try:
        tags = json.loads(row["tags_json"] or "[]")
    except Exception:  # noqa: BLE001
        tags = []
    d = rtax.domain_info(row["domain"] or "other")
    furl = _file_url(rid, row["file_path"])
    url = row["url"] or furl
    return {
        "id": rid,
        "title": row["title"],
        "kind": row["kind"],
        "url": url,
        "source": row["source"] or ("本机上传" if row["file_path"] else ""),
        "tags": tags,
        "major": row["major"],
        "grade": row["grade"],
        "note": row["note"] or "",
        "summary": row["summary"] or "",
        "domain": row["domain"] or "other",
        "domainLabel": d["label"],
        "category": row["category"] or "综合资料",
        "subcategory": row["subcategory"] or "其他资料",
        "difficulty": row["difficulty"] or "入门",
        "audience": row["audience"] or "",
        "audienceRole": (row["audience_role"] if "audience_role" in row.keys() else "") or "all",
        "subject": (row["subject"] if "subject" in row.keys() else "") or "",
        "course": (row["course"] if "course" in row.keys() else "") or "",
        "teachStage": (row["teach_stage"] if "teach_stage" in row.keys() else "") or "",
        "origin": row["origin"] or "user",
        "status": row["status"] or "private",
        "contributor": row["contributor"] or "本机用户",
        "classifiedBy": row["classified_by"] or "rule",
        "aiReason": row["ai_reason"] or "",
        "fileUrl": furl,
        "fileName": row["file_name"] or "",
        "fileSize": int(row["file_size"] or 0),
        "mime": row["mime"] or "",
        "publishedAt": row["published_at"] or "",
        "createdAt": row["created_at"] or "",
    }


def _user_resources(where: str = "", params: tuple = ()) -> list[dict]:
    sql = "SELECT * FROM resources"
    if where:
        sql += " WHERE " + where
    sql += " ORDER BY created_at DESC, rowid DESC"
    try:
        with storage.db() as conn:
            rows = conn.execute(sql, params).fetchall()
    except Exception:  # noqa: BLE001 —— 未初始化 DB 时（纯种子口径）按空处理
        return []
    return [row_to_resource(r) for r in rows]


def public_user_resources() -> list[dict]:
    return _user_resources("origin='user' AND status='public'")


def mine_resources(user_id: str = storage.DEMO_USER_ID) -> list[dict]:
    """我的资料按账号隔离：仅返回 user_id 归属的本人上传/整理资料。"""
    return _user_resources("origin='user' AND user_id=?", (user_id,))


def all_public_resources() -> list[dict]:
    return seed_resources() + public_user_resources()


def public_pool_size() -> int:
    return len(all_public_resources())


def _get_user_row(rid: str, user_id: str | None = None):
    try:
        with storage.db() as conn:
            sql = "SELECT * FROM resources WHERE resource_id=? AND origin='user'"
            params: list = [rid]
            if user_id is not None:
                sql += " AND user_id=?"
                params.append(user_id)
            return conn.execute(sql, params).fetchone()
    except Exception:  # noqa: BLE001
        return None


def get_resource_any(rid: str, user_id: str = storage.DEMO_USER_ID) -> dict | None:
    """公共资源（种子＋已发布投稿）任何人可见；私有资料仅归属用户可见。"""
    for r in seed_resources():
        if r["id"] == rid:
            return r
    row = _get_user_row(rid)
    if row is None:
        return None
    owner = row["user_id"] if "user_id" in row.keys() and row["user_id"] else storage.DEMO_USER_ID
    if row["status"] != "public" and owner != user_id:
        return None
    return row_to_resource(row)


def get_user_file(rid: str, user_id: str = storage.DEMO_USER_ID) -> tuple[Path, str, str] | None:
    row = _get_user_row(rid)
    if row is None or not row["file_path"]:
        return None
    owner = row["user_id"] if "user_id" in row.keys() and row["user_id"] else storage.DEMO_USER_ID
    if row["status"] != "public" and owner != user_id:
        return None
    p = Path(row["file_path"])
    if not p.is_file():
        return None
    return p, row["file_name"] or p.name, row["mime"] or "application/octet-stream"


# ---------- 检索 / 筛选 / 分区聚合 ----------

def _split_keywords(keywords) -> list[str]:
    if not keywords:
        return []
    if isinstance(keywords, (list, tuple)):
        parts = []
        for k in keywords:
            parts.extend(re.split(r"[,，、\s]+", str(k)))
    else:
        parts = re.split(r"[,，、\s]+", str(keywords))
    return [p.strip() for p in parts if p and p.strip()]


def _hay(res: dict) -> str:
    return (str(res.get("title") or "") + " " + " ".join(str(t) for t in (res.get("tags") or []))).lower()


def filter_resources(resources: list[dict], *, keywords=None, major=None, grade=None,
                     domain=None, category=None, subcategory=None, kind=None,
                     difficulty=None, audienceRole=None, subject=None, course=None,
                     teachStage=None, limit: int = 60) -> tuple[list[dict], int]:
    kws = [k.lower() for k in _split_keywords(keywords)]
    scored = []
    for idx, res in enumerate(resources):
        if major and res.get("major") != major:
            continue
        if grade and res.get("grade") != grade:
            continue
        if domain and res.get("domain") != domain:
            continue
        if category and res.get("category") != category:
            continue
        if subcategory and res.get("subcategory") != subcategory:
            continue
        if kind and res.get("kind") != kind:
            continue
        if difficulty and res.get("difficulty") != difficulty:
            continue
        if audienceRole and res.get("audienceRole") != audienceRole:
            continue
        if subject and res.get("subject") != subject:
            continue
        if course and res.get("course") != course:
            continue
        if teachStage and res.get("teachStage") != teachStage:
            continue
        score = 0
        if kws:
            hay = _hay(res)
            score = sum(1 for k in kws if k in hay)
            if score == 0:
                continue
        scored.append((-score, idx, res))
    scored.sort(key=lambda t: (t[0], t[1]))
    total = len(scored)
    return [t[2] for t in scored[:max(1, limit)]], total


def build_facets(resources: list[dict]) -> dict:
    domain_count = Counter(r.get("domain") or "other" for r in resources)
    cat_count = Counter((r.get("domain") or "other", r.get("category") or "综合资料") for r in resources)
    sub_count = Counter(
        (r.get("domain") or "other", r.get("category") or "综合资料", r.get("subcategory") or "其他资料")
        for r in resources)
    domains = []
    for d in rtax.ALL_DOMAINS:
        cnt = domain_count.get(d["key"], 0)
        if cnt <= 0:
            continue
        cats = []
        for c in d["categories"]:
            ccount = cat_count.get((d["key"], c["name"]), 0)
            if ccount <= 0:
                continue
            subs = []
            for s in c["subcategories"]:
                sc = sub_count.get((d["key"], c["name"], s), 0)
                if sc > 0:
                    subs.append({"name": s, "count": sc})
            cats.append({"name": c["name"], "count": ccount, "subcategories": subs})
        domains.append({
            "key": d["key"], "label": d["label"], "icon": d["icon"], "desc": d.get("desc", ""),
            "count": cnt, "categories": cats,
        })
    kind_count = Counter(r.get("kind") for r in resources)
    kinds = [{"key": k, "count": kind_count.get(k, 0)} for k in KINDS if kind_count.get(k)]
    diff_count = Counter(r.get("difficulty") or "入门" for r in resources)
    diffs = [{"key": k, "count": diff_count.get(k, 0)} for k in rtax.VALID_DIFFICULTIES if diff_count.get(k)]
    return {"domains": domains, "kinds": kinds, "difficulties": diffs}


def stats(user_id: str = storage.DEMO_USER_ID) -> dict:
    pub = all_public_resources()
    mine = mine_resources(user_id)
    return {
        "public": len(pub),
        "mine": len(mine),
        "published": sum(1 for r in mine if r.get("status") == "public"),
        "domains": len({r.get("domain") for r in pub if r.get("domain")}),
    }


def list_resources(*, scope: str = "public", keywords=None, major=None, grade=None,
                   domain=None, category=None, subcategory=None, kind=None,
                   difficulty=None, audienceRole=None, subject=None, course=None,
                   teachStage=None, limit: int = 60,
                   user_id: str = storage.DEMO_USER_ID) -> dict:
    if scope not in ("public", "mine"):
        raise ResourceError(422, "INVALID_REQUEST", "scope 只能是 public 或 mine")
    source = all_public_resources() if scope == "public" else mine_resources(user_id)
    items, total = filter_resources(
        source, keywords=keywords, major=major, grade=grade, domain=domain,
        category=category, subcategory=subcategory, kind=kind,
        difficulty=difficulty, audienceRole=audienceRole, subject=subject,
        course=course, teachStage=teachStage, limit=limit)
    facets = build_facets(source)
    return {
        "items": items, "matchedBy": "pool-keyword", "poolSize": len(source),
        "scope": scope, "total": total, "facets": facets,
        "stats": stats(user_id),
    }


def match_public_resources(keywords: list[str], major: str | None = None,
                           grade: str | None = None, limit: int = 8) -> list[dict]:
    """与旧 learning.py _match_resources 完全同序：keywords 命中 title+tags，命中数降序，池序稳定。"""
    items, _ = filter_resources(
        all_public_resources(), keywords=keywords, major=major, grade=grade, limit=limit)
    return items


# ---------- 文本抽取 + AI 分类 ----------

def _extract_text(path: Path, ext: str) -> str:
    ext = ext.lower()
    try:
        if ext in (".md", ".txt"):
            raw = path.read_bytes()[:6000]
            for enc in ("utf-8", "gb18030", "latin-1"):
                try:
                    return raw.decode(enc)[:2500]
                except UnicodeDecodeError:
                    continue
            return ""
        if ext == ".pdf":
            from pypdf import PdfReader
            reader = PdfReader(str(path))
            chunks = []
            for page in reader.pages[:2]:
                try:
                    chunks.append(page.extract_text() or "")
                except Exception:  # noqa: BLE001
                    pass
            return "\n".join(chunks)[:2500]
        if ext == ".pptx":
            from pptx import Presentation
            prs = Presentation(str(path))
            chunks = []
            for slide in prs.slides[:3]:
                for shape in slide.shapes:
                    if getattr(shape, "has_text_frame", False):
                        chunks.append(shape.text)
            return "\n".join(chunks)[:2500]
        if ext == ".docx":
            with zipfile.ZipFile(path) as zf:
                xml = zf.read("word/document.xml").decode("utf-8", "ignore")
            text = re.sub(r"<w:p[ >]", "\n<w:p ", xml)
            text = re.sub(r"<[^>]+>", "", text)
            return re.sub(r"\s+", " ", text)[:2500]
    except Exception:  # noqa: BLE001 —— 抽取失败不阻塞上传，用标题/备注分类
        return ""
    return ""


def _clean_filename(name: str) -> str:
    base = os.path.basename(name or "").replace("\\", "/").split("/")[-1].strip()
    return base or "resource.bin"


def _safe_name(name: str) -> str:
    base = _clean_filename(name)
    stem, ext = os.path.splitext(base)
    stem = re.sub(r"[^\w\u4e00-\u9fff.-]+", "_", stem).strip("._") or "file"
    ext = re.sub(r"[^A-Za-z0-9.]+", "", ext.lower())[:10]
    return (stem[:60] + ext) or "file"


def classify_info(info: dict) -> tuple[dict, str]:
    """调用 AI_PROVIDER 归类；失败/离线回退确定性规则，返回 (classification, classifiedBy)。"""
    try:
        ai = ai_mod.get_ai()
        raw = ai.classify_resource(info or {})
        norm = rtax.normalize_classification(raw or {})
        if norm is None:
            raise ai_mod.AIError("归类结果不在标准分区树内")
        if not norm.get("summary"):
            norm["summary"] = (str(info.get("note") or "") or
                               f"{info.get('title') or '学习资料'}：{norm['subcategory']}学习资料")[:120]
        if not norm.get("aiReason"):
            norm["aiReason"] = f"按内容主题归入{norm['domainLabel']} › {norm['category']} › {norm['subcategory']}。"
        by = "dashscope" if getattr(ai, "name", "") == "dashscope" else "mock"
        return norm, by
    except Exception:  # noqa: BLE001 —— AI 配置缺失/调用失败一律回退规则，不阻断上传
        return rtax.rule_classify(info or {}), "rule"


def major_for_domain(domain: str) -> str:
    return {"cs": "软件工程", "math": "数学", "english": "大学英语", "general": "通识"}.get(domain, "通识")


def grade_for_audience(audience: str, domain: str) -> str:
    for g in ("大一", "大二", "大三", "大四"):
        if g in (audience or ""):
            return g
    return {"cs": "大二", "math": "大一", "english": "大一", "general": "大二"}.get(domain, "大二")


def _host(url: str) -> str:
    try:
        return urlparse(url).hostname or "外部链接"
    except Exception:  # noqa: BLE001
        return "外部链接"


def _validate_url(url: str) -> str:
    u = (url or "").strip()
    if not u:
        raise ResourceError(422, "RESOURCE_URL_REQUIRED", "请填写资料链接")
    if len(u) > 2000:
        raise ResourceError(422, "INVALID_REQUEST", "链接过长（最多 2000 字符）")
    p = urlparse(u)
    if p.scheme not in ("http", "https") or not p.netloc:
        raise ResourceError(422, "RESOURCE_BAD_URL", "链接必须以 http:// 或 https:// 开头")
    return u


def _insert_row(conn, rid: str, fields: dict) -> None:
    now = storage.now_iso()
    conn.execute(
        """INSERT INTO resources (
            resource_id, title, kind, url, source, tags_json, major, grade, note, summary,
            domain, category, subcategory, difficulty, audience, origin, status,
            file_path, file_name, file_size, mime, contributor, classified_by, ai_reason,
            user_id, audience_role, subject, course, teach_stage,
            created_at, updated_at, published_at
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            rid, fields["title"], fields["kind"], fields.get("url", ""), fields.get("source", ""),
            json.dumps(fields.get("tags") or [], ensure_ascii=False),
            fields.get("major"), fields.get("grade"), fields.get("note", ""), fields.get("summary", ""),
            fields["domain"], fields["category"], fields["subcategory"],
            fields.get("difficulty", "入门"), fields.get("audience", ""),
            "user", "private",
            fields.get("file_path"), fields.get("file_name"), fields.get("file_size"), fields.get("mime"),
            fields.get("contributor", "本机用户"), fields.get("classified_by", "rule"),
            fields.get("ai_reason", ""), fields.get("user_id") or storage.DEMO_USER_ID,
            fields.get("audience_role", "all"), fields.get("subject", ""),
            fields.get("course", ""), fields.get("teach_stage", ""),
            now, now, None,
        ),
    )


def _apply_classification(fields: dict, cls: dict, by: str) -> None:
    fields["domain"] = cls["domain"]
    fields["category"] = cls["category"]
    fields["subcategory"] = cls["subcategory"]
    fields["tags"] = cls.get("tags") or [cls["subcategory"]]
    fields["difficulty"] = cls.get("difficulty") or "入门"
    fields["audience"] = cls.get("audience") or "本科通用"
    fields["summary"] = cls.get("summary") or ""
    fields["ai_reason"] = cls.get("aiReason") or ""
    fields["classified_by"] = by
    fields["major"] = major_for_domain(cls["domain"])
    fields["grade"] = grade_for_audience(fields["audience"], cls["domain"])
    subject = ("软件测试" if cls["domain"] == "cs" and cls["category"] == "软件测试"
               else {"cs": "软件工程", "math": "高等数学", "english": "大学英语",
                     "general": "通识"}.get(cls["domain"], "通识"))
    fields["subject"] = subject
    fields["course"] = cls["category"]
    fields["audience_role"] = "all"
    fields["teach_stage"] = ""


def create_from_file(filename: str, data: bytes, mime: str = "",
                     title: str | None = None, note: str | None = None,
                     user_id: str = storage.DEMO_USER_ID) -> dict:
    safe = _safe_name(filename)
    ext = os.path.splitext(safe)[1].lower()
    if ext not in config.RESOURCE_ALLOWED_EXTS:
        raise ResourceError(
            422, "RESOURCE_BAD_FILE_TYPE",
            f"不支持的文件类型 {ext or '（无扩展名）'}，支持：PDF/PPT/PPTX/DOC/DOCX/MD/TXT/图片")
    if not data:
        raise ResourceError(422, "RESOURCE_EMPTY", "上传文件为空")
    if len(data) > config.RESOURCE_MAX_UPLOAD_BYTES:
        mb = config.RESOURCE_MAX_UPLOAD_BYTES // (1024 * 1024)
        raise ResourceError(413, "RESOURCE_TOO_LARGE", f"文件超过上限 {mb}MB")

    config.ensure_dirs()
    rid = storage.new_id("res_u")
    dest = config.RESOURCE_DIR / f"{rid}__{safe}"
    dest.write_bytes(data)
    stem = os.path.splitext(_clean_filename(filename))[0].replace("_", " ").strip()
    clean_title = (title or "").strip()[:120] or stem[:80] or "我的资料"
    clean_note = (note or "").strip()[:300] or f"用户上传资料：{_clean_filename(filename)}"
    kind = "article" if ext in (".png", ".jpg", ".jpeg", ".webp") else "doc"
    excerpt = _extract_text(dest, ext)
    info = {
        "title": clean_title, "kind": kind, "source": "本机上传", "note": clean_note,
        "textExcerpt": excerpt,
    }
    cls, by = classify_info(info)
    fields = {
        "title": clean_title, "kind": kind, "url": "", "source": "本机上传",
        "note": clean_note, "file_path": str(dest), "file_name": _clean_filename(filename),
        "file_size": len(data), "mime": mime or "", "user_id": user_id,
    }
    _apply_classification(fields, cls, by)
    with storage.db() as conn:
        _insert_row(conn, rid, fields)
    row = _get_user_row(rid)
    return row_to_resource(row)


def create_from_link(url: str, title: str | None = None, note: str | None = None,
                     kind: str | None = None, user_id: str = storage.DEMO_USER_ID) -> dict:
    u = _validate_url(url)
    k = (kind or "article").strip()
    if k not in KINDS:
        raise ResourceError(422, "INVALID_REQUEST", f"kind 只能是 {'|'.join(KINDS)}")
    host = _host(u)
    clean_title = (title or "").strip()[:120] or f"{host} 学习资料"
    clean_note = (note or "").strip()[:300] or f"用户分享链接：{u[:120]}"
    info = {"title": clean_title, "kind": k, "source": host, "note": clean_note, "textExcerpt": ""}
    cls, by = classify_info(info)
    fields = {"title": clean_title, "kind": k, "url": u, "source": host, "note": clean_note,
              "user_id": user_id}
    _apply_classification(fields, cls, by)
    rid = storage.new_id("res_u")
    with storage.db() as conn:
        _insert_row(conn, rid, fields)
    return row_to_resource(_get_user_row(rid))


def _require_user_row(rid: str, user_id: str = storage.DEMO_USER_ID):
    row = _get_user_row(rid)
    if row is None:
        if any(r["id"] == rid for r in seed_resources()):
            raise ResourceError(403, "RESOURCE_NOT_EDITABLE", "内置公共资源不可修改或删除")
        raise ResourceError(404, "RESOURCE_NOT_FOUND", f"资料 {rid} 不存在")
    owner = row["user_id"] if "user_id" in row.keys() and row["user_id"] else storage.DEMO_USER_ID
    if owner != user_id:
        raise ResourceError(403, "RESOURCE_FORBIDDEN", "无权操作其他账号的资料")
    return row


def update_resource(rid: str, patch: dict, user_id: str = storage.DEMO_USER_ID) -> dict:
    row = _require_user_row(rid, user_id)
    sets, params = [], []
    patch = patch or {}

    def put(col: str, val):
        sets.append(f"{col}=?")
        params.append(val)

    if "title" in patch:
        t = str(patch.get("title") or "").strip()
        if not t:
            raise ResourceError(422, "INVALID_REQUEST", "标题不能为空")
        put("title", t[:120])
    if "kind" in patch:
        k = str(patch.get("kind") or "").strip()
        if k not in KINDS:
            raise ResourceError(422, "INVALID_REQUEST", f"kind 只能是 {'|'.join(KINDS)}")
        put("kind", k)
    if "url" in patch:
        if row["file_path"]:
            raise ResourceError(422, "RESOURCE_FILE_URL_FIXED", "本机上传文件不支持修改链接")
        put("url", _validate_url(str(patch.get("url") or "")))
    if "note" in patch:
        put("note", str(patch.get("note") or "").strip()[:300])
    if "summary" in patch:
        put("summary", str(patch.get("summary") or "").strip()[:160])

    cls_changed = False
    domain = patch.get("domain", row["domain"])
    category = patch.get("category", row["category"])
    subcategory = patch.get("subcategory", row["subcategory"])
    if any(k in patch and patch[k] is not None for k in ("domain", "category", "subcategory")):
        found = rtax.find_subcategory(str(subcategory))
        if not found or found[0]["key"] != domain or found[1]["name"] != category:
            raise ResourceError(422, "RESOURCE_BAD_CLASSIFICATION",
                                "分类必须属于标准知识分区树：domain › category › subcategory")
        if (domain, category, subcategory) != (row["domain"], row["category"], row["subcategory"]):
            cls_changed = True
        put("domain", domain)
        put("category", category)
        put("subcategory", subcategory)
        put("major", major_for_domain(found[0]["key"]))
    if "tags" in patch and patch.get("tags") is not None:
        tags = patch["tags"]
        if isinstance(tags, str):
            tags = [t.strip() for t in re.split(r"[,，、]+", tags) if t.strip()]
        if not isinstance(tags, list):
            raise ResourceError(422, "INVALID_REQUEST", "tags 必须是字符串数组")
        clean = []
        for t in tags:
            t = str(t).strip()[:18]
            if t and t not in clean:
                clean.append(t)
        if not clean:
            raise ResourceError(422, "INVALID_REQUEST", "至少保留 1 个标签")
        put("tags_json", json.dumps(clean[:8], ensure_ascii=False))
    if "difficulty" in patch and patch.get("difficulty"):
        diff = str(patch["difficulty"]).strip()
        if diff not in rtax.VALID_DIFFICULTIES:
            raise ResourceError(422, "INVALID_REQUEST", "difficulty 只能是 入门|进阶|高级")
        put("difficulty", diff)
        cls_changed = True
    if "audience" in patch and patch.get("audience") is not None:
        put("audience", str(patch["audience"]).strip()[:24])
        cls_changed = True
    if "aiReason" in patch and patch.get("aiReason") is not None:
        put("ai_reason", str(patch["aiReason"]).strip()[:120])
    if cls_changed:
        put("classified_by", "manual")
    if not sets:
        return row_to_resource(row)
    put("updated_at", storage.now_iso())
    params.extend([rid, user_id])
    with storage.db() as conn:
        conn.execute(
            f"UPDATE resources SET {', '.join(sets)} "
            "WHERE resource_id=? AND origin='user' AND user_id=?", params)
    return row_to_resource(_get_user_row(rid, user_id))


def publish_resource(rid: str, user_id: str = storage.DEMO_USER_ID) -> dict:
    row = _require_user_row(rid, user_id)
    if not (row["title"] or "").strip():
        raise ResourceError(422, "RESOURCE_INCOMPLETE", "资料缺少标题，无法发布")
    if not row["file_path"] and not row["url"]:
        raise ResourceError(422, "RESOURCE_INCOMPLETE", "资料缺少文件或链接，无法发布")
    if row["status"] != "public":
        now = storage.now_iso()
        with storage.db() as conn:
            conn.execute(
                "UPDATE resources SET status='public', published_at=?, updated_at=? "
                "WHERE resource_id=? AND origin='user' AND user_id=?", (now, now, rid, user_id))
    return row_to_resource(_get_user_row(rid, user_id))


def withdraw_resource(rid: str, user_id: str = storage.DEMO_USER_ID) -> dict:
    row = _require_user_row(rid, user_id)
    if row["status"] == "public":
        with storage.db() as conn:
            conn.execute(
                "UPDATE resources SET status='private', published_at=NULL, updated_at=? "
                "WHERE resource_id=? AND origin='user' AND user_id=?", (storage.now_iso(), rid, user_id))
    return row_to_resource(_get_user_row(rid, user_id))


def delete_resource(rid: str, user_id: str = storage.DEMO_USER_ID) -> None:
    row = _require_user_row(rid, user_id)
    fp = row["file_path"]
    with storage.db() as conn:
        conn.execute("DELETE FROM resources WHERE resource_id=? AND origin='user' AND user_id=?",
                     (rid, user_id))
    if fp:
        try:
            Path(fp).unlink(missing_ok=True)
        except Exception:  # noqa: BLE001
            pass


def reclassify_seed_all() -> dict:
    """开发期工具：用当前 AI_PROVIDER 重新归类种子资源并写回 resources_seed.json。"""
    raw = json.loads(SEED_PATH.read_text(encoding="utf-8"))
    out, stats_by = [], Counter()
    for r in raw:
        info = {"title": r["title"], "kind": r["kind"], "source": r.get("source"),
                "note": r.get("note"), "tags": r.get("tags") or [],
                "grade": r.get("grade"), "major": r.get("major")}
        cls, by = classify_info(info)
        nr = dict(r)
        nr.update({
            "domain": cls["domain"], "category": cls["category"], "subcategory": cls["subcategory"],
            "tags": cls.get("tags") or r.get("tags") or [], "difficulty": cls["difficulty"],
            "audience": cls["audience"], "summary": cls["summary"], "aiReason": cls["aiReason"],
            "classifiedBy": by,
        })
        out.append(nr)
        stats_by[by] += 1
    SEED_PATH.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    global _SEED_CACHE
    _SEED_CACHE = None
    return {"total": len(out), "by": dict(stats_by)}