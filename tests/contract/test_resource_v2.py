# -*- coding: utf-8 -*-
"""资源库 v2 契约测试（2026-12-22；openapi v0.5.0-draft）。

覆盖：
  · 公共资源库默认 72 条种子：4 大分区 / 12 二级分类 / 35 三级知识点均有资源（facets 不出现空白分组）；
  · 旧参数 keywords/major/grade 兼容 + 新参数 scope/domain/category/subcategory/kind/difficulty；
  · 我的资料：上传文件（txt）→ AI/规则自动归类（诚实 label）→ 文件预览 → 编辑（手动分类 manual）→
    发布公共（公共池 +1）→ 撤回（公共池恢复）→ 删除（文件/记录均不可再访问）；
  · 链接资料创建与 URL/空上传/不支持类型校验；种子资源不可修改/删除；
  · 分类失败回退规则并标 classifiedBy=rule，不冒充真模型。
"""
from __future__ import annotations

import pytest

import test_contract as base
from test_contract import assert_error, assert_schema, client, resp_schema  # noqa: F401

from server import ai as ai_mod  # noqa: E402
from server import resource_lib, resource_taxonomy  # noqa: E402

API = "/api/v1"
RES = f"{API}/resources"


def _schema(path: str, method: str, status: str):
    return resp_schema(path, method, status)


def test_public_pool_facets_no_empty_groups(client):
    r = client.get(RES, params={"limit": 100})
    assert r.status_code == 200, r.text
    body = r.json()
    assert_schema(body, _schema(RES, "get", "200"))
    assert body["scope"] == "public" and body["matchedBy"] == "pool-keyword"
    # v0.7.0：公共池扩充到 142 条（72 基础 + 30 学生 + 40 教师）；单页上限 100，首屏 100 条、total=142
    assert body["poolSize"] == 142 and len(body["items"]) == 100
    assert body["total"] == 142
    assert body["stats"]["public"] >= 142 and body["stats"]["domains"] == 4
    facets = body["facets"]
    assert [d["key"] for d in facets["domains"]] == ["cs", "math", "english", "general"]
    seen_subs = set()
    for d in facets["domains"]:
        assert d["count"] > 0 and d["categories"], f"分区 {d['key']} 不得为空"
        assert sum(c["count"] for c in d["categories"]) == d["count"]
        for c in d["categories"]:
            assert c["count"] > 0 and c["subcategories"], f"{d['label']}/{c['name']} 不得为空"
            assert sum(s["count"] for s in c["subcategories"]) == c["count"]
            for s in c["subcategories"]:
                assert s["count"] >= 2, f"三级知识点 {s['name']} 至少 2 条资源"
                seen_subs.add((d["key"], c["name"], s["name"]))
    expected = {(d["key"], c["name"], sub) for d in resource_taxonomy.TAXONOMY
                for c in d["categories"] for sub in c["subcategories"]}
    assert seen_subs == expected, "公共资源池必须覆盖全部标准三级知识点"
    assert sum(k["count"] for k in facets["kinds"]) == 142 and len(facets["kinds"]) >= 4
    assert sum(x["count"] for x in facets["difficulties"]) == 142


def test_filters_and_detail(client):
    r = client.get(RES, params={"domain": "cs", "category": "软件测试", "limit": 100})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total"] >= 12 and len(body["items"]) == body["total"]
    assert all(it["domain"] == "cs" and it["category"] == "软件测试" for it in body["items"])
    assert all(it["domainLabel"] == "计算机与软件" for it in body["items"])
    r = client.get(RES, params={"domain": "cs", "subcategory": "白盒测试", "limit": 100})
    items = r.json()["items"]
    assert len(items) >= 2 and all(it["subcategory"] == "白盒测试" for it in items)
    r = client.get(RES, params={"kind": "video", "limit": 100})
    assert all(it["kind"] == "video" for it in r.json()["items"])
    r = client.get(RES, params={"difficulty": "高级", "limit": 100})
    assert r.json()["items"] and all(it["difficulty"] == "高级" for it in r.json()["items"])
    # 兼容旧 keywords：title/tags 命中
    r = client.get(RES, params={"keywords": "白盒", "limit": 100})
    for it in r.json()["items"]:
        assert "白盒" in (it["title"] + " " + " ".join(it["tags"]))
    # 详情 + 404
    rid = body["items"][0]["id"]
    d = client.get(f"{RES}/{rid}")
    assert d.status_code == 200 and d.json()["id"] == rid
    assert_schema(d.json(), _schema("/api/v1/resources/{resourceId}", "get", "200"))
    assert_error(client.get(f"{RES}/res_不存在"), 404)
    # facets 端点
    f = client.get(f"{RES}/facets")
    assert f.status_code == 200, f.text
    assert f.json()["poolSize"] == 142
    assert len(f.json()["facets"]["domains"]) == 4


def test_mine_upload_edit_publish_withdraw_delete_lifecycle(client):
    pub_before = client.get(RES, params={"limit": 1}).json()["poolSize"]
    mine_before = client.get(RES, params={"scope": "mine", "limit": 100}).json()["total"]

    content = ("白盒测试学习笔记：语句覆盖、判定覆盖、条件覆盖与路径覆盖的区别；"
               "逻辑覆盖强度从弱到强整理，附带等价类划分复习。").encode("utf-8")
    r = client.post(f"{RES}/upload",
                    files={"file": ("白盒测试笔记.txt", content, "text/plain")},
                    data={"title": "我的白盒测试笔记", "note": "期末复习整理"})
    assert r.status_code == 201, r.text
    item = r.json()
    assert_schema(item, _schema(f"{RES}/upload", "post", "201"))
    rid = item["id"]
    try:
        assert item["origin"] == "user" and item["status"] == "private"
        assert item["domain"] == "cs" and item["category"] == "软件测试"
        assert item["subcategory"] == "白盒测试"
        assert item["classifiedBy"] in ("mock", "rule")  # 契约测试默认 AI_PROVIDER=mock
        assert item["summary"] and item["aiReason"] and item["tags"]
        assert item["fileName"] == "白盒测试笔记.txt" and item["fileSize"] == len(content)
        assert item["fileUrl"] == f"{RES}/{rid}/file"

        # 文件可下载且字节一致
        fr = client.get(item["fileUrl"])
        assert fr.status_code == 200 and fr.content == content

        # 上传后：只进「我的资料」，不进公共池
        mine = client.get(RES, params={"scope": "mine", "limit": 100}).json()
        assert mine["total"] == mine_before + 1 and any(x["id"] == rid for x in mine["items"])
        assert client.get(RES, params={"limit": 1}).json()["poolSize"] == pub_before
        # 我的资料也带 facets（mine）
        assert mine["facets"]["domains"]

        # 手动编辑分类 → classifiedBy=manual；非法分类 422
        er = client.patch(f"{RES}/{rid}", json={
            "title": "我的白盒测试笔记（修订）",
            "domain": "math", "category": "高等数学", "subcategory": "洛必达法则",
            "difficulty": "进阶", "tags": ["洛必达法则", "极限", "复习"],
            "summary": "手动归类为高等数学极限复习。",
        })
        assert er.status_code == 200, er.text
        ed = er.json()
        assert ed["classifiedBy"] == "manual" and ed["domain"] == "math"
        assert ed["subcategory"] == "洛必达法则" and ed["difficulty"] == "进阶"
        assert ed["major"] == "数学" and "洛必达法则" in ed["tags"]
        bad = client.patch(f"{RES}/{rid}", json={"domain": "math", "category": "软件测试", "subcategory": "白盒测试"})
        assert_error(bad, 422)
        assert bad.json()["code"] == "RESOURCE_BAD_CLASSIFICATION"
        # 文件资料禁止改 url
        assert_error(client.patch(f"{RES}/{rid}", json={"url": "https://example.com/x"}), 422)
        # 空标题 / 非法 kind
        assert_error(client.patch(f"{RES}/{rid}", json={"title": "   "}), 422)
        assert_error(client.patch(f"{RES}/{rid}", json={"kind": "podcast"}), 422)

        # 发布公共资源：公共池 +1，我的资料状态 public，带 publishedAt
        pr = client.post(f"{RES}/{rid}/publish")
        assert pr.status_code == 200, pr.text
        pub_item = pr.json()
        assert pub_item["status"] == "public" and pub_item["publishedAt"]
        assert_schema(pub_item, _schema("/api/v1/resources/{resourceId}/publish", "post", "200"))
        assert client.get(RES, params={"limit": 1}).json()["poolSize"] == pub_before + 1
        pub_list = client.get(RES, params={"domain": "math", "keywords": "洛必达", "limit": 100}).json()
        assert any(x["id"] == rid for x in pub_list["items"])
        assert pub_list["stats"]["published"] >= 1

        # 撤回：公共池恢复，我的资料仍保留
        wr = client.post(f"{RES}/{rid}/withdraw")
        assert wr.status_code == 200 and wr.json()["status"] == "private"
        assert not wr.json()["publishedAt"]
        assert client.get(RES, params={"limit": 1}).json()["poolSize"] == pub_before
        assert client.get(RES, params={"scope": "mine", "limit": 100}).json()["total"] == mine_before + 1
    finally:
        dr = client.delete(f"{RES}/{rid}")
        assert dr.status_code == 204

    # 删除后：记录与文件都不可访问
    assert_error(client.get(f"{RES}/{rid}"), 404)
    assert_error(client.get(f"{RES}/{rid}/file"), 404)
    assert client.get(RES, params={"scope": "mine", "limit": 100}).json()["total"] == mine_before
    assert client.get(RES, params={"limit": 1}).json()["poolSize"] == pub_before


def test_link_resource_and_upload_validation(client):
    # 链接资料 → 私有 → 发布 → 撤回 → 删除
    r = client.post(f"{RES}/upload", data={
        "url": "https://developer.mozilla.org/zh-CN/docs/Web/HTML",
        "title": "MDN HTML 基础链接", "note": "前端 HTML 语义化标签与表单",
        "kind": "article",
    })
    assert r.status_code == 201, r.text
    item = r.json()
    rid = item["id"]
    assert item["origin"] == "user" and item["status"] == "private"
    assert item["domain"] == "cs" and item["category"] == "前端开发"
    assert item["subcategory"] == "Web基础" and item["url"].startswith("https://")
    assert item["fileName"] == "" and item["fileUrl"] == ""
    assert item["classifiedBy"] in ("mock", "rule")
    try:
        assert client.post(f"{RES}/{rid}/publish").json()["status"] == "public"
        assert client.post(f"{RES}/{rid}/withdraw").json()["status"] == "private"
    finally:
        assert client.delete(f"{RES}/{rid}").status_code == 204

    # 校验路径
    assert_error(client.post(f"{RES}/upload", data={"title": "空"}), 422)
    bad_url = client.post(f"{RES}/upload", data={"url": "ftp://example.com/a"})
    assert_error(bad_url, 422)
    assert bad_url.json()["code"] == "RESOURCE_BAD_URL"
    bad_ext = client.post(f"{RES}/upload",
                          files={"file": ("virus.exe", b"MZ123", "application/octet-stream")})
    assert_error(bad_ext, 422)
    assert bad_ext.json()["code"] == "RESOURCE_BAD_FILE_TYPE"
    both = client.post(f"{RES}/upload",
                       files={"file": ("a.txt", b"hello", "text/plain")},
                       data={"url": "https://example.com"})
    assert_error(both, 422)
    # JSON 创建链接资料
    jr = client.post(RES, json={"url": "https://www.python.org/", "title": "Python 官网链接"})
    assert jr.status_code == 201, jr.text
    jid = jr.json()["id"]
    try:
        assert jr.json()["origin"] == "user"
    finally:
        assert client.delete(f"{RES}/{jid}").status_code == 204
    assert_error(client.post(RES, json={"url": "not-a-url"}), 422)

    # 种子资源不可编辑/发布/删除
    assert_error(client.patch(f"{RES}/res_wiki_whitebox", json={"title": "篡改"}), 403)
    assert_error(client.post(f"{RES}/res_wiki_whitebox/publish"), 403)
    assert_error(client.delete(f"{RES}/res_wiki_whitebox"), 403)


def test_classification_failure_falls_back_to_rule(monkeypatch):
    class BoomAI:
        name = "dashscope"

        def classify_resource(self, info):
            raise ai_mod.AIError("模拟云端超时")

    monkeypatch.setattr(ai_mod, "get_ai", lambda provider=None: BoomAI())
    cls, by = resource_lib.classify_info({
        "title": "白盒测试逻辑覆盖笔记", "note": "语句覆盖/判定覆盖/路径覆盖",
        "textExcerpt": "白盒测试", "kind": "doc", "source": "本机上传",
    })
    assert by == "rule", "云端失败必须诚实回退并标注 classifiedBy=rule"
    assert cls["domain"] == "cs" and cls["category"] == "软件测试"
    assert cls["subcategory"] == "白盒测试" and cls["summary"] and cls["aiReason"]