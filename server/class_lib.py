# -*- coding: utf-8 -*-
"""班级组织 v1（契约 v0.7.0-draft）。

- 教师创建班级、管理班级；学生（或其他教师）通过邀请码入班；
- 班级公告 / 班级资源（可关联公共资源库）/ 轻量任务与完成情况；
- 权限：owner + member_role=teacher 可管理公告/资源/任务/查看成员与完成情况；owner 可改名/删班/移除成员；
  学生成员可看公告与资源、完成任务、退出班级；非成员访问 403；所有用户仍可访问全部公共资源。
"""
from __future__ import annotations

import re
import secrets
from typing import Any

from . import auth_lib, resource_lib, storage

INVITE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
KINDS = ("link", "doc", "article", "video", "course", "tool")


class ClassError(RuntimeError):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def _now() -> str:
    return storage.now_iso()


def _gen_invite(conn) -> str:
    for _ in range(20):
        code = "CL" + "".join(secrets.choice(INVITE_ALPHABET) for _ in range(6))
        if conn.execute("SELECT 1 FROM classes WHERE invite_code=?", (code,)).fetchone() is None:
            return code
    raise ClassError(500, "CLASS_INVITE_GEN_FAILED", "邀请码生成失败，请重试")


def _text(value, field: str, max_len: int, required: bool = False) -> str:
    s = str(value or "").strip()
    if required and not s:
        raise ClassError(422, "CLASS_BAD_REQUEST", f"{field} 不能为空")
    if len(s) > max_len:
        raise ClassError(422, "CLASS_BAD_REQUEST", f"{field} 最多 {max_len} 字")
    return s


def _profile(conn, user_id: str) -> dict:
    return auth_lib.profile_for_user(conn, user_id)


def _display_name(conn, user_id: str) -> str:
    p = _profile(conn, user_id)
    return p.get("displayName") or "同学"


def _user_role(conn, user_id: str) -> str:
    return _profile(conn, user_id).get("role") or "student"


def _class_row(conn, class_id: str):
    row = conn.execute("SELECT * FROM classes WHERE class_id=?", (class_id,)).fetchone()
    if row is None:
        raise ClassError(404, "CLASS_NOT_FOUND", f"班级 {class_id} 不存在")
    return row


def _membership(conn, class_id: str, user_id: str):
    return conn.execute(
        "SELECT * FROM class_members WHERE class_id=? AND user_id=? AND status='active'",
        (class_id, user_id)).fetchone()


def _require_member(conn, class_row, user_id: str):
    if class_row["owner_id"] == user_id:
        mem = _membership(conn, class_row["class_id"], user_id)
        return mem if mem is not None else {"member_role": "owner"}
    mem = _membership(conn, class_row["class_id"], user_id)
    if mem is None:
        raise ClassError(403, "CLASS_NOT_MEMBER", "你不是该班级成员，请先通过邀请码加入")
    return mem


def _require_manager(conn, class_row, user_id: str):
    mem = _require_member(conn, class_row, user_id)
    role = mem["member_role"] if mem is not None else "student"
    if class_row["owner_id"] != user_id and role not in ("owner", "teacher"):
        raise ClassError(403, "CLASS_FORBIDDEN", "仅班级创建者或教师成员可以执行此操作")
    return mem


def _counts(conn, class_id: str) -> dict:
    mem = conn.execute("SELECT COUNT(*) c FROM class_members WHERE class_id=? AND status='active'",
                       (class_id,)).fetchone()["c"]
    res = conn.execute("SELECT COUNT(*) c FROM class_resources WHERE class_id=?", (class_id,)).fetchone()["c"]
    ann = conn.execute("SELECT COUNT(*) c FROM class_announcements WHERE class_id=?", (class_id,)).fetchone()["c"]
    tasks = conn.execute("SELECT COUNT(*) c FROM class_tasks WHERE class_id=?", (class_id,)).fetchone()["c"]
    return {"memberCount": mem, "resourceCount": res, "announcementCount": ann, "taskCount": tasks}


def _class_view(conn, row, user_id: str) -> dict:
    mem = _membership(conn, row["class_id"], user_id)
    my_role = "owner" if row["owner_id"] == user_id else (mem["member_role"] if mem else "none")
    can_manage = row["owner_id"] == user_id or (mem is not None and mem["member_role"] in ("owner", "teacher"))
    counts = _counts(conn, row["class_id"])
    return {
        "classId": row["class_id"], "name": row["name"], "subject": row["subject"] or "",
        "grade": row["grade"] or "", "term": row["term"] or "", "description": row["description"] or "",
        "ownerId": row["owner_id"], "ownerName": _display_name(conn, row["owner_id"]),
        "inviteCode": row["invite_code"], "createdAt": row["created_at"],
        "myRole": my_role, "canManage": bool(can_manage), **counts,
    }


def _active_member_ids(conn, class_id: str) -> list[str]:
    return [r["user_id"] for r in conn.execute(
        "SELECT user_id FROM class_members WHERE class_id=? AND status='active' ORDER BY joined_at, rowid",
        (class_id,)).fetchall()]


# ---------------- 班级 ----------------

def create_class(conn, user_id: str, body: dict) -> dict:
    profile = _profile(conn, user_id)
    if (profile.get("role") or "student") != "teacher":
        raise ClassError(403, "CLASS_TEACHER_ONLY", "仅教师账号可以创建班级；学生可通过邀请码加入班级")
    name = _text(body.get("name"), "班级名称", 40, required=True)
    subject = _text(body.get("subject") or profile.get("subject") or "通识", "学科", 24)
    grade = _text(body.get("grade") or profile.get("teachGrade") or "", "年级", 16)
    term = _text(body.get("term"), "学期", 24)
    desc = _text(body.get("description"), "班级简介", 300)
    cid = storage.new_id("cls")
    code = _gen_invite(conn)
    now = _now()
    conn.execute(
        "INSERT INTO classes(class_id, name, subject, grade, term, owner_id, invite_code, description, created_at)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        (cid, name, subject, grade, term, user_id, code, desc, now))
    conn.execute(
        "INSERT INTO class_members(class_id, user_id, member_role, status, joined_at) VALUES (?,?,?,?,?)",
        (cid, user_id, "owner", "active", now))
    return _class_view(conn, _class_row(conn, cid), user_id)


def list_classes(conn, user_id: str) -> dict:
    rows = conn.execute(
        "SELECT c.* FROM classes c LEFT JOIN class_members m ON m.class_id=c.class_id AND m.user_id=? "
        "WHERE c.owner_id=? OR (m.user_id=? AND m.status='active') ORDER BY c.created_at DESC, c.rowid DESC",
        (user_id, user_id, user_id)).fetchall()
    return {"items": [_class_view(conn, r, user_id) for r in rows], "total": len(rows)}


def join_class(conn, user_id: str, invite_code: str) -> dict:
    code = str(invite_code or "").strip().upper()
    if not code:
        raise ClassError(422, "CLASS_INVITE_REQUIRED", "请输入班级邀请码")
    row = conn.execute("SELECT * FROM classes WHERE invite_code=?", (code,)).fetchone()
    if row is None:
        raise ClassError(404, "CLASS_INVITE_INVALID", "邀请码无效，请向老师确认班级邀请码")
    exists = _membership(conn, row["class_id"], user_id)
    if exists is not None or row["owner_id"] == user_id:
        raise ClassError(409, "CLASS_ALREADY_JOINED", "你已经加入该班级，无需重复加入")
    role = "teacher" if (_profile(conn, user_id).get("role") or "student") == "teacher" else "student"
    conn.execute(
        "INSERT OR REPLACE INTO class_members(class_id, user_id, member_role, status, joined_at)"
        " VALUES (?,?,?,?,?)", (row["class_id"], user_id, role, "active", _now()))
    return _class_view(conn, row, user_id)


def get_class(conn, user_id: str, class_id: str) -> dict:
    row = _class_row(conn, class_id)
    _require_member(conn, row, user_id)
    return _class_view(conn, row, user_id)


def update_class(conn, user_id: str, class_id: str, patch: dict) -> dict:
    row = _class_row(conn, class_id)
    _require_manager(conn, row, user_id)
    sets, params = [], []
    if "name" in patch and patch["name"] is not None:
        sets.append("name=?")
        params.append(_text(patch["name"], "班级名称", 40, required=True))
    if "subject" in patch and patch["subject"] is not None:
        sets.append("subject=?")
        params.append(_text(patch["subject"], "学科", 24))
    if "grade" in patch and patch["grade"] is not None:
        sets.append("grade=?")
        params.append(_text(patch["grade"], "年级", 16))
    if "term" in patch and patch["term"] is not None:
        sets.append("term=?")
        params.append(_text(patch["term"], "学期", 24))
    if "description" in patch and patch["description"] is not None:
        sets.append("description=?")
        params.append(_text(patch["description"], "班级简介", 300))
    if sets:
        params.append(class_id)
        conn.execute(f"UPDATE classes SET {', '.join(sets)} WHERE class_id=?", params)
    return _class_view(conn, _class_row(conn, class_id), user_id)


def delete_class(conn, user_id: str, class_id: str) -> None:
    row = _class_row(conn, class_id)
    if row["owner_id"] != user_id:
        raise ClassError(403, "CLASS_FORBIDDEN", "仅班级创建者可以删除班级")
    conn.execute("DELETE FROM class_task_submissions WHERE task_id IN (SELECT id FROM class_tasks WHERE class_id=?)",
                 (class_id,))
    conn.execute("DELETE FROM class_tasks WHERE class_id=?", (class_id,))
    conn.execute("DELETE FROM class_announcements WHERE class_id=?", (class_id,))
    conn.execute("DELETE FROM class_resources WHERE class_id=?", (class_id,))
    conn.execute("DELETE FROM class_members WHERE class_id=?", (class_id,))
    conn.execute("DELETE FROM classes WHERE class_id=?", (class_id,))


def leave_class(conn, user_id: str, class_id: str) -> None:
    row = _class_row(conn, class_id)
    if row["owner_id"] == user_id:
        raise ClassError(422, "CLASS_OWNER_CANNOT_LEAVE", "班级创建者不能退出班级，可删除班级或移除成员")
    mem = _membership(conn, class_id, user_id)
    if mem is None:
        raise ClassError(403, "CLASS_NOT_MEMBER", "你不是该班级成员")
    conn.execute("DELETE FROM class_members WHERE class_id=? AND user_id=?", (class_id, user_id))


# ---------------- 成员 ----------------

def list_members(conn, user_id: str, class_id: str) -> dict:
    row = _class_row(conn, class_id)
    _require_member(conn, row, user_id)
    rows = conn.execute(
        "SELECT * FROM class_members WHERE class_id=? AND status='active' ORDER BY "
        "CASE member_role WHEN 'owner' THEN 0 WHEN 'teacher' THEN 1 ELSE 2 END, joined_at, rowid",
        (class_id,)).fetchall()
    items = []
    for m in rows:
        p = _profile(conn, m["user_id"])
        items.append({
            "userId": m["user_id"], "displayName": p.get("displayName") or "同学",
            "role": p.get("role") or "student",
            "roleLabel": auth_lib.ROLE_LABELS.get(p.get("role") or "student", "学生"),
            "memberRole": m["member_role"], "isOwner": m["member_role"] == "owner",
            "grade": p.get("grade") or "", "major": p.get("major") or "",
            "subject": p.get("subject") or "", "teachGrade": p.get("teachGrade") or "",
            "avatarColor": p.get("avatarColor") or "blue", "joinedAt": m["joined_at"],
        })
    return {"classId": class_id, "items": items, "total": len(items)}


def remove_member(conn, user_id: str, class_id: str, target_id: str) -> None:
    row = _class_row(conn, class_id)
    mem = _require_manager(conn, row, user_id)
    if target_id == row["owner_id"]:
        raise ClassError(422, "CLASS_CANNOT_REMOVE_OWNER", "不能移除班级创建者")
    target = _membership(conn, class_id, target_id)
    if target is None:
        raise ClassError(404, "CLASS_MEMBER_NOT_FOUND", "该成员不在班级中")
    if target["member_role"] == "teacher" and user_id != row["owner_id"]:
        raise ClassError(403, "CLASS_FORBIDDEN", "仅班级创建者可以移除教师成员")
    conn.execute("DELETE FROM class_members WHERE class_id=? AND user_id=?", (class_id, target_id))
    conn.execute("DELETE FROM class_task_submissions WHERE user_id=? AND task_id IN "
                 "(SELECT id FROM class_tasks WHERE class_id=?)", (target_id, class_id))


# ---------------- 班级资源 ----------------

def _class_resource_view(conn, r) -> dict:
    return {
        "id": r["id"], "classId": r["class_id"], "resourceId": r["resource_id"],
        "uploaderId": r["uploader_id"], "uploaderName": _display_name(conn, r["uploader_id"]),
        "title": r["title"], "url": r["url"] or "", "kind": r["kind"] or "link",
        "note": r["note"] or "", "createdAt": r["created_at"],
    }


def list_class_resources(conn, user_id: str, class_id: str) -> dict:
    row = _class_row(conn, class_id)
    _require_member(conn, row, user_id)
    rows = conn.execute("SELECT * FROM class_resources WHERE class_id=? ORDER BY created_at DESC, rowid DESC",
                        (class_id,)).fetchall()
    return {"classId": class_id, "items": [_class_resource_view(conn, r) for r in rows], "total": len(rows)}


def _validate_optional_url(url: str) -> str:
    u = str(url or "").strip()
    if not u:
        return ""
    if len(u) > 2000:
        raise ClassError(422, "CLASS_BAD_REQUEST", "链接过长（最多 2000 字符）")
    if not re.match(r"^https?://[^\s]+$", u, re.I):
        raise ClassError(422, "CLASS_BAD_URL", "链接必须以 http:// 或 https:// 开头")
    return u


def add_class_resource(conn, user_id: str, class_id: str, body: dict) -> dict:
    row = _class_row(conn, class_id)
    _require_manager(conn, row, user_id)
    public_id = str(body.get("resourceId") or "").strip() or None
    title = str(body.get("title") or "").strip()
    url = str(body.get("url") or "").strip()
    kind = str(body.get("kind") or "").strip()
    note = _text(body.get("note"), "备注", 300)
    if public_id:
        pool = resource_lib.all_public_resources()
        res = next((r for r in pool if r.get("id") == public_id), None)
        if res is None:
            raise ClassError(404, "RESOURCE_NOT_FOUND", f"公共资源 {public_id} 不存在")
        title = title or str(res.get("title") or "")
        url = url or str(res.get("url") or res.get("fileUrl") or "")
        kind = kind or str(res.get("kind") or "link")
    if not title:
        raise ClassError(422, "CLASS_BAD_REQUEST", "请填写班级资源标题或选择公共资源")
    if len(title) > 120:
        raise ClassError(422, "CLASS_BAD_REQUEST", "资源标题最多 120 字")
    url = _validate_optional_url(url)
    if kind not in KINDS:
        raise ClassError(422, "CLASS_BAD_REQUEST", f"kind 只能是 {'|'.join(KINDS)}")
    rid = storage.new_id("clr")
    conn.execute(
        "INSERT INTO class_resources(id, class_id, resource_id, uploader_id, title, url, kind, note, created_at)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        (rid, class_id, public_id, user_id, title, url, kind, note, _now()))
    r = conn.execute("SELECT * FROM class_resources WHERE id=?", (rid,)).fetchone()
    return _class_resource_view(conn, r)


def delete_class_resource(conn, user_id: str, class_id: str, res_id: str) -> None:
    row = _class_row(conn, class_id)
    _require_manager(conn, row, user_id)
    r = conn.execute("SELECT 1 FROM class_resources WHERE id=? AND class_id=?", (res_id, class_id)).fetchone()
    if r is None:
        raise ClassError(404, "CLASS_RESOURCE_NOT_FOUND", f"班级资源 {res_id} 不存在")
    conn.execute("DELETE FROM class_resources WHERE id=? AND class_id=?", (res_id, class_id))


# ---------------- 公告 ----------------

def _ann_view(conn, r) -> dict:
    p = _profile(conn, r["author_id"])
    return {"id": r["id"], "classId": r["class_id"], "authorId": r["author_id"],
            "authorName": p.get("displayName") or "老师",
            "authorRole": p.get("role") or "teacher", "content": r["content"],
            "createdAt": r["created_at"]}


def list_announcements(conn, user_id: str, class_id: str) -> dict:
    row = _class_row(conn, class_id)
    _require_member(conn, row, user_id)
    rows = conn.execute("SELECT * FROM class_announcements WHERE class_id=? ORDER BY created_at DESC, rowid DESC",
                        (class_id,)).fetchall()
    return {"classId": class_id, "items": [_ann_view(conn, r) for r in rows], "total": len(rows)}


def add_announcement(conn, user_id: str, class_id: str, content: str) -> dict:
    row = _class_row(conn, class_id)
    _require_manager(conn, row, user_id)
    text = _text(content, "公告内容", 1000, required=True)
    aid = storage.new_id("ann")
    conn.execute("INSERT INTO class_announcements(id, class_id, author_id, content, created_at) VALUES (?,?,?,?,?)",
                 (aid, class_id, user_id, text, _now()))
    r = conn.execute("SELECT * FROM class_announcements WHERE id=?", (aid,)).fetchone()
    return _ann_view(conn, r)


def delete_announcement(conn, user_id: str, class_id: str, ann_id: str) -> None:
    row = _class_row(conn, class_id)
    _require_manager(conn, row, user_id)
    r = conn.execute("SELECT 1 FROM class_announcements WHERE id=? AND class_id=?", (ann_id, class_id)).fetchone()
    if r is None:
        raise ClassError(404, "CLASS_ANNOUNCEMENT_NOT_FOUND", f"公告 {ann_id} 不存在")
    conn.execute("DELETE FROM class_announcements WHERE id=? AND class_id=?", (ann_id, class_id))


# ---------------- 任务 ----------------

def _task_view(conn, r, user_id: str, can_manage: bool) -> dict:
    sub = conn.execute("SELECT * FROM class_task_submissions WHERE task_id=? AND user_id=?",
                       (r["id"], user_id)).fetchone()
    status = sub["status"] if sub is not None else "todo"
    completed_at = sub["completed_at"] if sub is not None else None
    members = _active_member_ids(conn, r["class_id"])
    done_ids = {x["user_id"] for x in conn.execute(
        "SELECT user_id FROM class_task_submissions WHERE task_id=? AND status='done'", (r["id"],)).fetchall()}
    done = len([m for m in members if m in done_ids])
    total = len(members)
    view = {
        "id": r["id"], "classId": r["class_id"], "title": r["title"],
        "description": r["description"] or "", "resourceId": r["resource_id"],
        "dueAt": r["due_at"], "createdBy": r["created_by"],
        "createdByName": _display_name(conn, r["created_by"]), "createdAt": r["created_at"],
        "myStatus": "done" if status == "done" else "todo", "completedAt": completed_at,
        "paperId": (r["paper_id"] if "paper_id" in r.keys() else None),
    }
    if can_manage:
        view["completion"] = {"done": done, "total": total,
                              "rate": round(done / total * 100, 1) if total else 0.0}
    return view


def list_tasks(conn, user_id: str, class_id: str) -> dict:
    row = _class_row(conn, class_id)
    mem = _require_member(conn, row, user_id)
    can_manage = row["owner_id"] == user_id or mem["member_role"] in ("owner", "teacher")
    rows = conn.execute("SELECT * FROM class_tasks WHERE class_id=? ORDER BY created_at DESC, rowid DESC",
                        (class_id,)).fetchall()
    return {"classId": class_id, "items": [_task_view(conn, r, user_id, can_manage) for r in rows],
            "total": len(rows)}


def add_task(conn, user_id: str, class_id: str, body: dict) -> dict:
    row = _class_row(conn, class_id)
    _require_manager(conn, row, user_id)
    title = _text(body.get("title"), "任务标题", 120, required=True)
    desc = _text(body.get("description"), "任务说明", 500)
    due = _text(body.get("dueAt"), "截止时间", 40)
    public_id = str(body.get("resourceId") or "").strip() or None
    if public_id:
        pool = resource_lib.all_public_resources()
        if not any(r.get("id") == public_id for r in pool):
            raise ClassError(404, "RESOURCE_NOT_FOUND", f"公共资源 {public_id} 不存在")
    tid = storage.new_id("tsk")
    paper_id = str(body.get("paperId") or "").strip() or None
    cols = {c["name"] for c in conn.execute("PRAGMA table_info(class_tasks)")}
    if paper_id and "paper_id" in cols:
        conn.execute(
            "INSERT INTO class_tasks(id, class_id, title, description, resource_id, due_at, created_by, created_at, paper_id)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (tid, class_id, title, desc, public_id, due or None, user_id, _now(), paper_id))
    else:
        conn.execute(
            "INSERT INTO class_tasks(id, class_id, title, description, resource_id, due_at, created_by, created_at)"
            " VALUES (?,?,?,?,?,?,?,?)", (tid, class_id, title, desc, public_id, due or None, user_id, _now()))
    r = conn.execute("SELECT * FROM class_tasks WHERE id=?", (tid,)).fetchone()
    return _task_view(conn, r, user_id, True)


def complete_task(conn, user_id: str, class_id: str, task_id: str, done: bool = True) -> dict:
    row = _class_row(conn, class_id)
    mem = _require_member(conn, row, user_id)
    can_manage = row["owner_id"] == user_id or mem["member_role"] in ("owner", "teacher")
    t = conn.execute("SELECT * FROM class_tasks WHERE id=? AND class_id=?", (task_id, class_id)).fetchone()
    if t is None:
        raise ClassError(404, "CLASS_TASK_NOT_FOUND", f"任务 {task_id} 不存在")
    if done:
        conn.execute(
            "INSERT INTO class_task_submissions(task_id, user_id, status, completed_at) VALUES (?,?,?,?) "
            "ON CONFLICT(task_id, user_id) DO UPDATE SET status='done', completed_at=excluded.completed_at",
            (task_id, user_id, "done", _now()))
    else:
        conn.execute(
            "INSERT INTO class_task_submissions(task_id, user_id, status, completed_at) VALUES (?,?,?,?) "
            "ON CONFLICT(task_id, user_id) DO UPDATE SET status='todo', completed_at=NULL",
            (task_id, user_id, "todo", None))
    conn.execute("DELETE FROM recommendation_cache WHERE user_id=?", (user_id,))
    return _task_view(conn, t, user_id, can_manage)


def delete_task(conn, user_id: str, class_id: str, task_id: str) -> None:
    row = _class_row(conn, class_id)
    _require_manager(conn, row, user_id)
    t = conn.execute("SELECT 1 FROM class_tasks WHERE id=? AND class_id=?", (task_id, class_id)).fetchone()
    if t is None:
        raise ClassError(404, "CLASS_TASK_NOT_FOUND", f"任务 {task_id} 不存在")
    conn.execute("DELETE FROM class_task_submissions WHERE task_id=?", (task_id,))
    conn.execute("DELETE FROM class_tasks WHERE id=? AND class_id=?", (task_id, class_id))


def task_submissions(conn, user_id: str, class_id: str, task_id: str) -> dict:
    row = _class_row(conn, class_id)
    _require_manager(conn, row, user_id)
    t = conn.execute("SELECT * FROM class_tasks WHERE id=? AND class_id=?", (task_id, class_id)).fetchone()
    if t is None:
        raise ClassError(404, "CLASS_TASK_NOT_FOUND", f"任务 {task_id} 不存在")
    members = _active_member_ids(conn, class_id)
    subs = {r["user_id"]: r for r in conn.execute(
        "SELECT * FROM class_task_submissions WHERE task_id=?", (task_id,)).fetchall()}
    items = []
    for mid in members:
        p = _profile(conn, mid)
        s = subs.get(mid)
        items.append({
            "userId": mid, "displayName": p.get("displayName") or "同学",
            "memberRole": ("owner" if mid == row["owner_id"] else
                           (_membership(conn, class_id, mid)["member_role"] if _membership(conn, class_id, mid) else "student")),
            "status": s["status"] if s is not None else "todo",
            "completedAt": s["completed_at"] if s is not None else None,
        })
    done = sum(1 for x in items if x["status"] == "done")
    total = len(items)
    return {"taskId": task_id, "title": t["title"], "items": items, "done": done, "total": total,
            "rate": round(done / total * 100, 1) if total else 0.0}


# ---------------- 概览 ----------------

def overview(conn, user_id: str, class_id: str) -> dict:
    row = _class_row(conn, class_id)
    mem = _require_member(conn, row, user_id)
    can_manage = row["owner_id"] == user_id or mem["member_role"] in ("owner", "teacher")
    view = _class_view(conn, row, user_id)
    task_rows = conn.execute("SELECT * FROM class_tasks WHERE class_id=? ORDER BY created_at DESC, rowid DESC",
                             (class_id,)).fetchall()
    tasks = [_task_view(conn, t, user_id, can_manage) for t in task_rows]
    pending = [t for t in tasks if t["myStatus"] != "done"][:5]
    ann_rows = conn.execute("SELECT * FROM class_announcements WHERE class_id=? ORDER BY created_at DESC, rowid DESC LIMIT 3",
                            (class_id,)).fetchall()
    res_rows = conn.execute("SELECT * FROM class_resources WHERE class_id=? ORDER BY created_at DESC, rowid DESC LIMIT 4",
                            (class_id,)).fetchall()
    members = _active_member_ids(conn, class_id)
    done_by_user = {m: 0 for m in members}
    for t in task_rows:
        for r in conn.execute("SELECT user_id FROM class_task_submissions WHERE task_id=? AND status='done'",
                              (t["id"],)).fetchall():
            if r["user_id"] in done_by_user:
                done_by_user[r["user_id"]] += 1
    total_assign = len(task_rows) * len(members)
    total_done = sum(done_by_user.values())
    return {
        "class": view, "myRole": view["myRole"], "canManage": bool(can_manage),
        "memberCount": len(members), "resourceCount": view["resourceCount"],
        "announcementCount": view["announcementCount"], "taskCount": len(task_rows),
        "pendingTasks": pending, "tasks": tasks[:10],
        "recentAnnouncements": [_ann_view(conn, a) for a in ann_rows],
        "recentResources": [_class_resource_view(conn, r) for r in res_rows],
        "taskStats": {
            "totalTasks": len(task_rows), "myDone": sum(1 for t in tasks if t["myStatus"] == "done"),
            "myPending": sum(1 for t in tasks if t["myStatus"] != "done"),
            "memberCompletion": [{"userId": m, "displayName": _display_name(conn, m),
                                  "done": done_by_user.get(m, 0)} for m in members] if can_manage else [],
            "assignmentsTotal": total_assign, "assignmentsDone": total_done,
            "completionRate": round(total_done / total_assign * 100, 1) if total_assign else 0.0,
        },
    }