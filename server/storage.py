# -*- coding: utf-8 -*-
"""存储层：sqlite3（标准库，零额外依赖）。

选型理由：单文件、事务安全、并发轮询友好；结果/选项等结构体用 JSON 列存放，
避免为草案期契约频繁改表。数据目录 classlens/server/data/（可用
CLASSLENS_DATA_DIR 覆盖，测试用临时目录）。WAL 模式提升读写并发。

表：
  lessons     课时（首次上传时创建）：课程归属、音频留存策略、音频删除时刻
  assets      上传素材：路径、时长/页数、删除时刻
  jobs        任务：状态机、进度、options/result/error（JSON）
  marks       疑点锚：atMs/note/resolved（映射结果写进 result.doubts）
  corrections 纠错事件：applied 计数（课程统计曲线数据源）
  wordlist    课程词表：纠错沉淀的差异词（同课程后续课时热词来源）
  explanations AI 解释记录（学习闭环；keywords 驱动资源匹配）
  quizzes      测验（practice / plan-test；questions_json 含服务端答案）
  quiz_answers 判分事件（score=total 记一次「测验通过」）
  plans        每课时一份学习计划（重生成保留 planId 与 done 项）
  plan_items   计划项：doubt/weak/resource，pending/done
  profile      单用户演示画像（无鉴权；积分由真实活动推导，不存虚构值）
  courses      课程分区（major/grade 过滤用）
  lessons_meta 课时标题等补充元数据（JobCreateRequest.title 落这里）
  decks        视频→PPT（v0.4.0-draft）：模式/大纲 JSON/pptx 资产/徽章/状态机
  lesson_briefs AI 速览（AI 无处不在 v1，2026-12-22）：每课时一份，任务 done 后自动
               产出并落库；auto_quiz_id 指向自动生成的随堂自测
  users / sessions / user_profiles 账号体系（v0.7.0-draft）：单 SQLite 多用户，user_id 隔离；
               旧单用户数据归属演示账号 u_demo（未登录兼容口径）
  recommendation_cache  AI 个性化推荐缓存（身份变更即失效）
  classes / class_members / class_resources / class_announcements / class_tasks /
  class_task_submissions 班级组织：建班、邀请码入班、公告、班级资源、轻量任务与完成情况
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

from . import config

DEMO_USER_ID = "u_demo"

SCHEMA = """
CREATE TABLE IF NOT EXISTS lessons (
    lesson_id TEXT PRIMARY KEY,
    course_id TEXT,
    retention TEXT NOT NULL DEFAULT 'ephemeral',
    audio_deleted_at TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS assets (
    asset_id TEXT PRIMARY KEY,
    lesson_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    filename TEXT NOT NULL,
    size INTEGER NOT NULL,
    mime TEXT NOT NULL,
    duration_ms INTEGER,
    page_count INTEGER,
    path TEXT NOT NULL,
    deleted_at TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
    job_id TEXT PRIMARY KEY,
    lesson_id TEXT NOT NULL,
    course_id TEXT,
    audio_asset_id TEXT NOT NULL,
    slides_asset_id TEXT,
    status TEXT NOT NULL,
    progress INTEGER NOT NULL DEFAULT 0,
    stage TEXT,
    options_json TEXT NOT NULL DEFAULT '{}',
    result_json TEXT,
    error_json TEXT,
    created_at TEXT NOT NULL,
    finished_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_jobs_lesson ON jobs(lesson_id, created_at);
CREATE TABLE IF NOT EXISTS marks (
    mark_id TEXT NOT NULL,
    lesson_id TEXT NOT NULL,
    at_ms INTEGER NOT NULL,
    note TEXT,
    resolved INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    PRIMARY KEY (lesson_id, mark_id)
);
CREATE TABLE IF NOT EXISTS corrections (
    id TEXT PRIMARY KEY,
    lesson_id TEXT NOT NULL,
    course_id TEXT,
    applied INTEGER NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS wordlist (
    course_id TEXT NOT NULL,
    word TEXT NOT NULL,
    source_lesson TEXT,
    learned_at TEXT NOT NULL,
    PRIMARY KEY (course_id, word)
);
CREATE TABLE IF NOT EXISTS explanations (
    id TEXT PRIMARY KEY,
    lesson_id TEXT NOT NULL,
    sentence_id TEXT,
    doubt_mark_id TEXT,
    question TEXT,
    context_text TEXT NOT NULL,
    text TEXT NOT NULL,
    keywords_json TEXT NOT NULL,
    provider TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_explanations_lesson ON explanations(lesson_id);
CREATE TABLE IF NOT EXISTS quizzes (
    quiz_id TEXT PRIMARY KEY,
    lesson_id TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'practice',
    plan_id TEXT,
    provider TEXT NOT NULL,
    questions_json TEXT NOT NULL,
    meta_json TEXT NOT NULL DEFAULT '{}',
    user_id TEXT NOT NULL DEFAULT 'u_demo',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_quizzes_lesson ON quizzes(lesson_id);
CREATE TABLE IF NOT EXISTS quiz_answers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    quiz_id TEXT NOT NULL,
    score INTEGER NOT NULL,
    total INTEGER NOT NULL,
    answers_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS plans (
    plan_id TEXT PRIMARY KEY,
    lesson_id TEXT NOT NULL UNIQUE,
    test_quiz_id TEXT,
    generated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS plan_items (
    id TEXT NOT NULL,
    plan_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    ref_id TEXT NOT NULL,
    title TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    ord INTEGER NOT NULL,
    PRIMARY KEY (plan_id, id)
);
CREATE TABLE IF NOT EXISTS profile (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    display_name TEXT NOT NULL DEFAULT '同学',
    role TEXT NOT NULL DEFAULT 'student',
    major TEXT NOT NULL DEFAULT '软件工程',
    grade TEXT NOT NULL DEFAULT '大三',
    checkins_n INTEGER NOT NULL DEFAULT 0,
    streak_days INTEGER NOT NULL DEFAULT 0,
    last_checkin_date TEXT
);
CREATE TABLE IF NOT EXISTS courses (
    course_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    major TEXT NOT NULL,
    grade TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS lessons_meta (
    lesson_id TEXT PRIMARY KEY,
    title TEXT
);
CREATE TABLE IF NOT EXISTS decks (
    deck_id TEXT PRIMARY KEY,
    lesson_id TEXT NOT NULL,
    mode TEXT NOT NULL,
    status TEXT NOT NULL,
    provider TEXT NOT NULL,
    outline_json TEXT,
    pptx_asset_id TEXT,
    slide_count INTEGER,
    badges_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    finished_at TEXT,
    error_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_decks_lesson ON decks(lesson_id, created_at);
CREATE TABLE IF NOT EXISTS lesson_briefs (
    lesson_id TEXT PRIMARY KEY,
    provider TEXT NOT NULL,
    brief_json TEXT NOT NULL,
    auto_quiz_id TEXT,
    generated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS lesson_study_notes (
    lesson_id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL,
    provider TEXT NOT NULL,
    notes_json TEXT NOT NULL,
    generated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS resources (
    resource_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    kind TEXT NOT NULL,
    url TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    tags_json TEXT NOT NULL DEFAULT '[]',
    major TEXT,
    grade TEXT,
    note TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    domain TEXT NOT NULL DEFAULT 'other',
    category TEXT NOT NULL DEFAULT '综合资料',
    subcategory TEXT NOT NULL DEFAULT '其他资料',
    difficulty TEXT NOT NULL DEFAULT '入门',
    audience TEXT NOT NULL DEFAULT '',
    origin TEXT NOT NULL DEFAULT 'user',
    status TEXT NOT NULL DEFAULT 'private',
    file_path TEXT,
    file_name TEXT,
    file_size INTEGER,
    mime TEXT,
    contributor TEXT,
    classified_by TEXT NOT NULL DEFAULT 'rule',
    ai_reason TEXT NOT NULL DEFAULT '',
    user_id TEXT NOT NULL DEFAULT 'u_demo',
    audience_role TEXT NOT NULL DEFAULT '',
    subject TEXT NOT NULL DEFAULT '',
    course TEXT NOT NULL DEFAULT '',
    teach_stage TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    published_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_resources_status ON resources(status, created_at);
CREATE TABLE IF NOT EXISTS question_bank (
    question_id TEXT PRIMARY KEY,
    source_name TEXT NOT NULL,
    source_no INTEGER,
    type TEXT NOT NULL,
    stem TEXT NOT NULL,
    options_json TEXT NOT NULL DEFAULT '[]',
    answer_index INTEGER,
    answer_text TEXT,
    analysis TEXT NOT NULL DEFAULT '',
    domain TEXT NOT NULL DEFAULT 'cs',
    category TEXT NOT NULL DEFAULT '软件测试',
    subcategory TEXT NOT NULL DEFAULT '测试基础',
    difficulty TEXT NOT NULL DEFAULT '入门',
    tags_json TEXT NOT NULL DEFAULT '[]',
    verified INTEGER NOT NULL DEFAULT 1,
    verified_by TEXT NOT NULL DEFAULT 'source-answer',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_question_bank_topic ON question_bank(domain, category, subcategory);
CREATE TABLE IF NOT EXISTS wrong_questions (
    wrong_id TEXT PRIMARY KEY,
    dedupe_key TEXT NOT NULL UNIQUE,
    user_id TEXT NOT NULL DEFAULT 'u_demo',
    question_id TEXT,
    qtype TEXT NOT NULL DEFAULT 'single',
    stem TEXT NOT NULL,
    options_json TEXT NOT NULL DEFAULT '[]',
    answer_index INTEGER,
    answer_text TEXT,
    my_choice INTEGER,
    my_answer_text TEXT,
    analysis TEXT NOT NULL DEFAULT '',
    domain TEXT NOT NULL DEFAULT 'cs',
    category TEXT NOT NULL DEFAULT '软件测试',
    subcategory TEXT NOT NULL DEFAULT '测试基础',
    difficulty TEXT NOT NULL DEFAULT '入门',
    tags_json TEXT NOT NULL DEFAULT '[]',
    stars INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'review',
    wrong_count INTEGER NOT NULL DEFAULT 1,
    origin TEXT NOT NULL DEFAULT 'quiz',
    source_name TEXT NOT NULL DEFAULT '',
    source_no INTEGER,
    verified INTEGER NOT NULL DEFAULT 1,
    source_ref TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_wrong_questions_status ON wrong_questions(status, stars, updated_at);
CREATE TABLE IF NOT EXISTS question_explanations (
    question_id TEXT NOT NULL,
    provider TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (question_id, provider)
);
CREATE TABLE IF NOT EXISTS users (
    user_id TEXT PRIMARY KEY,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    password_salt TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL,
    last_login_at TEXT
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
CREATE TABLE IF NOT EXISTS user_profiles (
    user_id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL DEFAULT '同学',
    role TEXT NOT NULL DEFAULT 'student',
    school TEXT NOT NULL DEFAULT '',
    major TEXT NOT NULL DEFAULT '',
    grade TEXT NOT NULL DEFAULT '',
    subject TEXT NOT NULL DEFAULT '',
    teach_grade TEXT NOT NULL DEFAULT '',
    teaching_focus TEXT NOT NULL DEFAULT '',
    learning_goal TEXT NOT NULL DEFAULT '',
    bio TEXT NOT NULL DEFAULT '',
    avatar_color TEXT NOT NULL DEFAULT 'blue',
    onboarding_done INTEGER NOT NULL DEFAULT 0,
    checkins_n INTEGER NOT NULL DEFAULT 0,
    streak_days INTEGER NOT NULL DEFAULT 0,
    last_checkin_date TEXT,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS recommendation_cache (
    user_id TEXT NOT NULL,
    scene TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    provider TEXT NOT NULL DEFAULT 'rule',
    created_at TEXT NOT NULL,
    PRIMARY KEY (user_id, scene)
);
CREATE TABLE IF NOT EXISTS classes (
    class_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    subject TEXT NOT NULL DEFAULT '',
    grade TEXT NOT NULL DEFAULT '',
    term TEXT NOT NULL DEFAULT '',
    owner_id TEXT NOT NULL,
    invite_code TEXT NOT NULL UNIQUE,
    description TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_classes_owner ON classes(owner_id);
CREATE TABLE IF NOT EXISTS class_members (
    class_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    member_role TEXT NOT NULL DEFAULT 'student',
    status TEXT NOT NULL DEFAULT 'active',
    joined_at TEXT NOT NULL,
    PRIMARY KEY (class_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_class_members_user ON class_members(user_id);
CREATE TABLE IF NOT EXISTS class_resources (
    id TEXT PRIMARY KEY,
    class_id TEXT NOT NULL,
    resource_id TEXT,
    uploader_id TEXT NOT NULL,
    title TEXT NOT NULL,
    url TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'link',
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_class_resources_class ON class_resources(class_id, created_at);
CREATE TABLE IF NOT EXISTS class_announcements (
    id TEXT PRIMARY KEY,
    class_id TEXT NOT NULL,
    author_id TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_class_ann_class ON class_announcements(class_id, created_at);
CREATE TABLE IF NOT EXISTS class_tasks (
    id TEXT PRIMARY KEY,
    class_id TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    resource_id TEXT,
    due_at TEXT,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_class_tasks_class ON class_tasks(class_id, created_at);
CREATE TABLE IF NOT EXISTS class_task_submissions (
    task_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'todo',
    completed_at TEXT,
    PRIMARY KEY (task_id, user_id)
);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


@contextmanager
def db():
    config.ensure_dirs()
    conn = sqlite3.connect(config.DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db():
    with db() as conn:
        # WAL 是数据库持久属性：只在初始化时设置一次，避免每次连接执行
        # PRAGMA journal_mode=WAL 在并发/长请求时争抢排他锁造成秒级阻塞。
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(SCHEMA)
        # 旧库迁移：marks 曾是 mark_id 全局主键；mk_01 按课时编号会跨课时冲突，
        # 改为 (lesson_id, mark_id) 复合主键。
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='marks'"
        ).fetchone()
        if row and "mark_id TEXT PRIMARY KEY" in row["sql"]:
            conn.executescript("""
                ALTER TABLE marks RENAME TO marks_old;
                CREATE TABLE marks (
                    mark_id TEXT NOT NULL,
                    lesson_id TEXT NOT NULL,
                    at_ms INTEGER NOT NULL,
                    note TEXT,
                    resolved INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (lesson_id, mark_id)
                );
                INSERT INTO marks SELECT * FROM marks_old;
                DROP TABLE marks_old;
            """)
        # v0.4.0-draft 旧库迁移：jobs 增 type（align|video2lesson）、video_asset_id、
        # consent_cloud（云 OCR/大纲同意留痕，内部审计列，不入契约）。
        job_cols = {r["name"] for r in conn.execute("PRAGMA table_info(jobs)")}
        if "type" not in job_cols:
            conn.execute("ALTER TABLE jobs ADD COLUMN type TEXT NOT NULL DEFAULT 'align'")
        if "video_asset_id" not in job_cols:
            conn.execute("ALTER TABLE jobs ADD COLUMN video_asset_id TEXT")
        if "consent_cloud" not in job_cols:
            conn.execute("ALTER TABLE jobs ADD COLUMN consent_cloud INTEGER NOT NULL DEFAULT 0")
        # v0.7.0-draft 旧库迁移：多用户隔离列 + 资源角色/学科/教学环节列（幂等加列，不丢旧数据）
        migrations = [
            ("quizzes", "meta_json", "TEXT NOT NULL DEFAULT '{}'"),
            ("quizzes", "user_id", "TEXT NOT NULL DEFAULT 'u_demo'"),
            ("wrong_questions", "user_id", "TEXT NOT NULL DEFAULT 'u_demo'"),
            ("resources", "user_id", "TEXT NOT NULL DEFAULT 'u_demo'"),
            ("resources", "audience_role", "TEXT NOT NULL DEFAULT ''"),
            ("resources", "subject", "TEXT NOT NULL DEFAULT ''"),
            ("resources", "course", "TEXT NOT NULL DEFAULT ''"),
            ("resources", "teach_stage", "TEXT NOT NULL DEFAULT ''"),
        ]
        for table, col, ddl in migrations:
            cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
            if col not in cols:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_quizzes_user ON quizzes(user_id, created_at)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_wrong_questions_user "
                     "ON wrong_questions(user_id, status, stars, updated_at)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_resources_user ON resources(user_id, origin, created_at)")


def row_to_dict(row) -> dict | None:
    return dict(row) if row is not None else None


def dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False)


def loads(text, default=None):
    if not text:
        return default
    return json.loads(text)
