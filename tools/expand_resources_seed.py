# -*- coding: utf-8 -*-
"""资源库 v3 种子扩充脚本（可重复执行，幂等）。

- 为已有 72 条种子补齐 audienceRole / subject / course / teachStage 元数据；
- 新增大四/研究生学生资源 30 条 + 教师备课/讲授/测评/复习资源 40 条，总计 142 条；
- 所有条目保持原分类树 domain › category › subcategory 合法，原始 72 条 id 与内容不变。
运行：python tools/expand_resources_seed.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from server import resource_taxonomy as rtax  # noqa: E402

SEED = ROOT / "server" / "resources_seed.json"

SUBJECT_BY_DOMAIN = {"cs": "软件工程", "math": "高等数学", "english": "大学英语", "general": "通识"}
MAJOR_BY_DOMAIN = {"cs": "软件工程", "math": "数学", "english": "大学英语", "general": "通识"}

STUDENT_EXTRA = [
    # ---- 计算机 / 软件 大四 8 ----
    ("s4_cs_01", "软件测试综合实战：从需求到测试报告", "course", "https://www.icourse163.org/course/SJU-1206620812", "中国大学MOOC", ["软件测试", "测试流程", "测试报告"], "cs", "软件测试", "测试基础", "进阶", "大四", "软件测试", "软件测试", "系统梳理需求分析、测试计划、用例执行与测试报告全流程。"),
    ("s4_cs_02", "ISTQB 软件测试认证知识体系导读", "article", "https://www.istqb.org/", "ISTQB", ["软件测试", "测试基础", "认证"], "cs", "软件测试", "测试基础", "进阶", "大四", "软件测试", "软件测试", "对照 ISTQB 大纲梳理测试原则、测试级别与测试过程。"),
    ("s4_cs_03", "企业级接口自动化测试体系（Postman + pytest）", "doc", "https://www.postman.com/", "Postman", ["接口测试", "自动化测试", "pytest"], "cs", "软件测试", "自动化测试", "进阶", "大四", "软件测试", "软件测试", "从接口用例设计到持续集成，构建可复用的接口自动化测试体系。"),
    ("s4_cs_04", "JMeter 性能测试实战：脚本、压测与报告解读", "doc", "https://jmeter.apache.org/usermanual/index.html", "Apache JMeter", ["性能测试", "JMeter", "压测"], "cs", "软件测试", "性能测试", "进阶", "大四", "软件测试", "软件测试", "掌握线程组、断言、监听器与压测报告的关键指标解读。"),
    ("s4_cs_05", "软件架构与重构：大型项目交付要点", "article", "https://martinfowler.com/books/refactoring.html", "Martin Fowler", ["软件工程", "重构", "架构"], "cs", "软件测试", "测试基础", "进阶", "大四", "软件工程", "软件工程", "围绕可维护性与交付质量，理解重构手法与架构演进策略。"),
    ("s4_cs_06", "毕业设计软件项目立项与需求分析清单", "article", "https://www.atlassian.com/agile", "Atlassian Agile", ["需求分析", "软件工程", "毕业设计"], "cs", "软件测试", "测试基础", "进阶", "大四", "软件工程", "软件工程", "用清单方式完成选题、干系人、需求优先级与验收标准梳理。"),
    ("s4_cs_07", "大模型应用开发：RAG 与智能体项目实战", "article", "https://python.langchain.com/docs/", "LangChain Docs", ["大模型应用", "RAG", "智能体"], "cs", "人工智能", "大模型应用", "进阶", "大四", "软件工程", "人工智能", "从检索增强生成到工具调用智能体，完成一个可演示的 LLM 应用。"),
    ("s4_cs_08", "前端工程化与部署上线清单", "doc", "https://vitejs.dev/guide/", "Vite 官方指南", ["前端框架", "前端工程化", "部署"], "cs", "前端开发", "前端框架", "进阶", "大四", "软件工程", "前端开发", "覆盖构建、环境变量、性能优化与静态部署的工程化实践。"),
    # ---- 计算机 / 软件 研究生 5 ----
    ("grad_cs_01", "软件测试研究前沿：变异测试与测试预言", "article", "https://ieeexplore.ieee.org/", "IEEE Xplore", ["变异测试", "软件测试", "研究前沿"], "cs", "软件测试", "白盒测试", "高级", "研究生", "软件测试", "软件测试研究", "了解变异测试、测试预言与测试充分性度量的研究脉络。"),
    ("grad_cs_02", "软件度量与经验软件工程研究方法", "article", "https://www.sei.cmu.edu/", "SEI Carnegie Mellon", ["软件度量", "经验研究", "软件工程"], "cs", "软件测试", "测试基础", "高级", "研究生", "软件工程", "软件工程研究", "介绍软件度量指标、实证研究设计与效度威胁分析。"),
    ("grad_cs_03", "机器学习实验设计与可复现研究", "article", "https://scikit-learn.org/stable/", "scikit-learn", ["机器学习", "实验设计", "可复现"], "cs", "人工智能", "机器学习", "高级", "研究生", "软件工程", "机器学习", "以 scikit-learn 为例规范数据集划分、交叉验证与实验记录。"),
    ("grad_cs_04", "分布式数据库与事务一致性专题", "article", "https://www.postgresql.org/docs/", "PostgreSQL Docs", ["数据库", "事务", "分布式"], "cs", "后端与数据库", "数据库", "高级", "研究生", "软件工程", "数据库系统", "梳理 ACID、隔离级别、两阶段提交与分布式一致性取舍。"),
    ("grad_cs_05", "大语言模型评测方法与安全对齐", "article", "https://arxiv.org/", "arXiv", ["大模型应用", "评测", "安全对齐"], "cs", "人工智能", "大模型应用", "高级", "研究生", "软件工程", "大模型应用", "从基准评测、人工评估到对齐方法，建立大模型研究的评价视角。"),
    # ---- 数学 大四 4 + 研究生 4 ----
    ("s4_math_01", "微分中值定理与泰勒公式综合题精讲", "article", "https://tutorial.math.lamar.edu/", "Paul's Online Math Notes", ["微分中值定理", "泰勒公式", "高等数学"], "math", "高等数学", "微分中值定理", "进阶", "大四", "高等数学", "高等数学", "用典型综合题串起罗尔、拉格朗日、柯西中值定理与泰勒展开。"),
    ("s4_math_02", "矩阵特征值与二次型复习", "course", "https://ocw.mit.edu/courses/18-06-linear-algebra-spring-2010/", "MIT OpenCourseWare", ["矩阵与行列式", "特征值", "线性代数"], "math", "线性代数", "矩阵与行列式", "进阶", "大四", "高等数学", "线性代数", "围绕特征值、特征向量、正交对角化与二次型标准化复习。"),
    ("s4_math_03", "参数估计与假设检验真题精讲", "video", "https://www.khanacademy.org/math/statistics-probability", "Khan Academy", ["数理统计", "假设检验", "参数估计"], "math", "概率统计", "数理统计", "进阶", "大四", "高等数学", "概率论与数理统计", "从置信区间到双样本检验，配合真题梳理解题步骤。"),
    ("s4_math_04", "多元函数积分与场论入门", "course", "https://ocw.mit.edu/courses/18-02sc-multivariable-calculus-fall-2010/", "MIT OpenCourseWare", ["积分", "多元微积分", "场论"], "math", "高等数学", "积分", "进阶", "大四", "高等数学", "高等数学", "覆盖重积分、曲线曲面积分与格林、高斯、斯托克斯公式。"),
    ("grad_math_01", "实分析视角下的极限与连续", "course", "https://ocw.mit.edu/courses/18-100a-real-analysis-fall-2020/", "MIT OpenCourseWare", ["极限", "实分析", "连续"], "math", "高等数学", "极限", "高级", "研究生", "高等数学", "数学分析", "用 ε-δ 语言与完备性公理重新理解极限与连续。"),
    ("grad_math_02", "矩阵分析与应用", "course", "https://ocw.mit.edu/courses/18-065-matrix-methods-in-data-analysis-signal-processing-and-machine-learning-spring-2018/", "MIT OpenCourseWare", ["矩阵与行列式", "矩阵分析", "特征值"], "math", "线性代数", "矩阵与行列式", "高级", "研究生", "高等数学", "矩阵分析", "面向数据分析与机器学习的矩阵分解、子空间与扰动理论。"),
    ("grad_math_03", "概率论与随机过程导论", "article", "https://www.probabilitycourse.com/", "ProbabilityCourse", ["概率基础", "随机过程", "概率"], "math", "概率统计", "概率基础", "高级", "研究生", "高等数学", "概率论", "系统回顾概率空间、随机变量、条件期望与随机过程基础。"),
    ("grad_math_04", "统计学习与回归建模", "article", "https://www.statlearning.com/", "An Introduction to Statistical Learning", ["数理统计", "回归分析", "统计学习"], "math", "概率统计", "数理统计", "高级", "研究生", "高等数学", "统计学习", "用回归、重抽样与模型选择把数理统计方法落到数据建模。"),
    # ---- 大学英语 大四 3 + 研究生 2 ----
    ("s4_eng_01", "六级听力精听与同义替换", "video", "https://www.bbc.co.uk/learningenglish/", "BBC Learning English", ["听力", "四六级", "同义替换"], "english", "大学英语", "听力", "进阶", "大四", "大学英语", "大学英语", "通过精听训练捕捉连读弱读，并整理听力中的同义替换。"),
    ("s4_eng_02", "学术英语写作与毕业摘要", "article", "https://owl.purdue.edu/owl/purdue_owl.html", "Purdue OWL", ["语法", "学术写作", "摘要"], "english", "大学英语", "语法", "进阶", "大四", "大学英语", "学术英语", "掌握摘要结构、时态选择与学术句型，提升毕业摘要表达。"),
    ("s4_eng_03", "考研英语阅读长难句拆解", "article", "https://learnenglish.britishcouncil.org/", "British Council", ["语法", "长难句", "阅读"], "english", "大学英语", "语法", "进阶", "大四", "大学英语", "考研英语", "从主干识别到从句嵌套，形成长难句拆解步骤。"),
    ("grad_eng_01", "国际期刊论文阅读与摘要写作", "video", "https://www.ted.com/talks", "TED", ["听力", "学术英语", "论文阅读"], "english", "大学英语", "听力", "高级", "研究生", "大学英语", "学术英语", "通过学术演讲与论文摘要，训练专业英语阅读与概括能力。"),
    ("grad_eng_02", "学术口语报告与会议表达", "course", "https://learnenglish.britishcouncil.org/", "British Council", ["听力", "学术口语", "会议表达"], "english", "大学英语", "听力", "高级", "研究生", "大学英语", "学术交流英语", "覆盖学术报告结构、提问应答与国际会议常用表达。"),
    # ---- 通识 大四 2 + 研究生 2 ----
    ("s4_gen_01", "毕业设计文献综述与引用规范", "article", "https://owl.purdue.edu/owl/research_and_citation/apa_style/apa_formatting_and_style_guide/general_format.html", "Purdue OWL", ["学术写作", "文献综述", "引用规范"], "general", "竞赛与写作", "学术写作", "进阶", "大四", "通识", "学术写作", "明确文献综述的组织方式，并规范 APA 等常用引用格式。"),
    ("s4_gen_02", "求职与升学：简历、作品集与面试表达", "course", "https://www.coursera.org/learn/learning-how-to-learn", "Coursera", ["笔记与效率", "求职", "作品集"], "general", "学习工具", "笔记与效率", "进阶", "大四", "通识", "职业发展", "梳理简历结构、项目作品集呈现与结构化面试表达。"),
    ("grad_gen_01", "研究生文献管理与 Zotero 工作流", "tool", "https://www.zotero.org/", "Zotero", ["文献检索", "Zotero", "文献管理"], "general", "学习工具", "文献检索", "高级", "研究生", "通识", "科研工具", "建立文献采集、分类、批注与引用的 Zotero 全流程。"),
    ("grad_gen_02", "学术论文写作与 LaTeX 排版", "tool", "https://www.overleaf.com/learn", "Overleaf", ["学术写作", "LaTeX", "论文排版"], "general", "竞赛与写作", "学术写作", "高级", "研究生", "通识", "学术写作", "使用 LaTeX 与 Overleaf 完成论文结构、公式、图表与参考文献排版。"),
]

TEACHER_TEACH_STAGE = {
    "备课": ("doc", "系统梳理教学目标、重难点与课时安排，可直接作为备课底稿。"),
    "课堂讲授": ("article", "提供课堂演示脚本、案例与互动设计，帮助教师组织讲授。"),
    "作业与测评": ("doc", "包含作业/测验题目与评分标准，便于布置、批改与反馈。"),
    "复习": ("article", "汇总核心考点与易错点，适合期末串讲与复习课使用。"),
}

TEACHER_SPEC = {
    "软件测试": {
        "domain": "cs", "major": "软件工程",
        "items": [
            ("备课", "《软件测试》课程教学大纲与学期教案", "测试基础", "软件测试", "https://www.icourse163.org/course/SJU-1206620812", "中国大学MOOC", ["软件测试", "教学大纲", "教案"]),
            ("备课", "黑盒测试（等价类/边界值）备课讲义", "黑盒测试", "软件测试", "https://www.guru99.com/software-testing.html", "Guru99", ["黑盒测试", "等价类", "边界值", "备课"]),
            ("备课", "白盒测试逻辑覆盖备课案例", "白盒测试", "软件测试", "https://martinfowler.com/testing/", "Martin Fowler", ["白盒测试", "逻辑覆盖", "备课"]),
            ("课堂讲授", "单元测试与 JUnit 课堂演示", "单元测试", "软件测试", "https://docs.pytest.org/en/stable/", "pytest Docs", ["单元测试", "JUnit", "课堂演示"]),
            ("课堂讲授", "接口自动化测试（Postman/pytest）课堂案例", "自动化测试", "软件测试", "https://www.postman.com/", "Postman", ["自动化测试", "接口测试", "课堂案例"]),
            ("作业与测评", "软件测试章节测验与标准答案", "测试基础", "软件测试", "https://www.istqb.org/", "ISTQB", ["软件测试", "章节测验", "标准答案"]),
            ("作业与测评", "测试用例设计作业与评分量规", "黑盒测试", "软件测试", "https://www.ministryoftesting.com/", "Ministry of Testing", ["测试用例", "作业", "评分量规"]),
            ("复习", "软件测试期末复习提纲与模拟卷", "测试基础", "软件测试", "https://jmeter.apache.org/usermanual/index.html", "Apache JMeter", ["软件测试", "期末复习", "模拟卷"]),
        ],
    },
    "软件工程": {
        "domain": "cs", "major": "软件工程",
        "items": [
            ("备课", "《软件工程》课程教学大纲与 48 学时教案框架", "测试基础", "软件工程", "https://www.icourse163.org/", "中国大学MOOC", ["软件工程", "教学大纲", "教案"]),
            ("备课", "软件生命周期与敏捷开发备课讲义", "测试基础", "软件工程", "https://www.atlassian.com/agile", "Atlassian Agile", ["软件工程", "敏捷开发", "备课"]),
            ("备课", "UML 建模与需求分析课堂案例库", "测试基础", "软件工程", "https://www.uml-diagrams.org/", "UML Diagrams", ["软件工程", "UML", "需求分析"]),
            ("课堂讲授", "Git 协作与代码评审课堂演示脚本", "Git与版本控制", "软件工程", "https://docs.github.com/en", "GitHub Docs", ["Git", "代码评审", "课堂演示"]),
            ("课堂讲授", "前后端分离项目架构课堂案例", "Web后端", "软件工程", "https://fastapi.tiangolo.com/", "FastAPI Docs", ["Web后端", "架构", "课堂案例"]),
            ("作业与测评", "软件工程期末试卷与评分标准（含答案）", "测试基础", "软件工程", "https://www.sei.cmu.edu/", "SEI Carnegie Mellon", ["软件工程", "期末试卷", "评分标准"]),
            ("作业与测评", "软件工程课程设计任务书与评分量规", "测试基础", "软件工程", "https://www.atlassian.com/software/jira", "Atlassian Jira", ["软件工程", "课程设计", "评分量规"]),
            ("复习", "软件工程核心考点串讲与思维导图", "测试基础", "软件工程", "https://martinfowler.com/books/refactoring.html", "Martin Fowler", ["软件工程", "核心考点", "思维导图"]),
        ],
    },
    "高等数学": {
        "domain": "math", "major": "数学",
        "items": [
            ("备课", "高等数学（上）教学大纲与课时安排", "极限", "高等数学", "https://ocw.mit.edu/courses/18-01sc-single-variable-calculus-fall-2010/", "MIT OpenCourseWare", ["高等数学", "教学大纲", "课时安排"]),
            ("备课", "极限与连续备课讲义（含板书设计）", "极限", "高等数学", "https://tutorial.math.lamar.edu/", "Paul's Online Math Notes", ["极限", "连续", "备课讲义"]),
            ("备课", "导数与微分典型例题备课包", "导数与微分", "高等数学", "https://www.khanacademy.org/math/calculus-1", "Khan Academy", ["导数", "微分", "例题"]),
            ("课堂讲授", "洛必达法则课堂演示与易错点", "洛必达法则", "高等数学", "https://www.wolframalpha.com/", "WolframAlpha", ["洛必达法则", "课堂演示", "易错点"]),
            ("课堂讲授", "定积分换元法与分部积分课堂案例", "积分", "高等数学", "https://www.desmos.com/calculator", "Desmos", ["积分", "换元积分", "分部积分"]),
            ("作业与测评", "高等数学章节测验题库（极限/导数/积分）", "积分", "高等数学", "https://tutorial.math.lamar.edu/", "Paul's Online Math Notes", ["高等数学", "章节测验", "题库"]),
            ("作业与测评", "线性代数矩阵与行列式作业批改参考", "矩阵与行列式", "线性代数", "https://ocw.mit.edu/courses/18-06-linear-algebra-spring-2010/", "MIT OpenCourseWare", ["线性代数", "矩阵", "行列式"]),
            ("复习", "高等数学期末复习提纲与模拟卷", "微分中值定理", "高等数学", "https://www.khanacademy.org/math/calculus-1", "Khan Academy", ["高等数学", "期末复习", "模拟卷"]),
        ],
    },
    "大学英语": {
        "domain": "english", "major": "大学英语",
        "items": [
            ("备课", "《大学英语》课程大纲与单元教学设计", "四六级", "大学英语", "https://learnenglish.britishcouncil.org/", "British Council", ["大学英语", "课程大纲", "教学设计"]),
            ("备课", "四级听力课堂教案与音频脚本", "听力", "大学英语", "https://www.bbc.co.uk/learningenglish/", "BBC Learning English", ["四级", "听力", "教案"]),
            ("备课", "英语语法（从句与时态）备课讲义", "语法", "大学英语", "https://owl.purdue.edu/owl/purdue_owl.html", "Purdue OWL", ["英语语法", "从句", "时态"]),
            ("课堂讲授", "六级词汇构词法课堂活动设计", "词汇", "大学英语", "https://dictionary.cambridge.org/", "Cambridge Dictionary", ["六级", "词汇", "课堂活动"]),
            ("课堂讲授", "学术英语阅读课堂讨论案例", "四六级", "大学英语", "https://www.ted.com/talks", "TED", ["学术英语", "阅读", "课堂讨论"]),
            ("作业与测评", "四级模拟卷与讲评要点", "四六级", "大学英语", "https://learnenglish.britishcouncil.org/", "British Council", ["四级", "模拟卷", "讲评"]),
            ("作业与测评", "英语写作与翻译作业评分标准", "语法", "大学英语", "https://owl.purdue.edu/owl/purdue_owl.html", "Purdue OWL", ["英语写作", "翻译", "评分标准"]),
            ("复习", "四六级考前冲刺复习清单", "词汇", "大学英语", "https://www.bbc.co.uk/learningenglish/", "BBC Learning English", ["四六级", "考前冲刺", "复习清单"]),
        ],
    },
    "通识": {
        "domain": "general", "major": "通识",
        "items": [
            ("备课", "通识课程《学习科学与效率》教学设计", "笔记与效率", "通识", "https://www.coursera.org/learn/learning-how-to-learn", "Coursera", ["通识", "学习科学", "教学设计"]),
            ("备课", "文献检索与图书馆资源利用教案", "文献检索", "通识", "https://scholar.google.com/", "Google Scholar", ["文献检索", "教案", "图书馆资源"]),
            ("备课", "学科竞赛指导课：从选题到路演", "学科竞赛", "通识", "https://www.zotero.org/", "Zotero", ["学科竞赛", "选题", "路演"]),
            ("课堂讲授", "学术写作与引用规范课堂案例", "学术写作", "通识", "https://owl.purdue.edu/owl/research_and_citation/apa_style/apa_formatting_and_style_guide/general_format.html", "Purdue OWL", ["学术写作", "引用规范", "课堂案例"]),
            ("课堂讲授", "时间管理与康奈尔笔记法课堂活动", "笔记与效率", "通识", "https://www.notion.so/", "Notion", ["时间管理", "康奈尔笔记", "课堂活动"]),
            ("作业与测评", "文献综述作业评分量规", "学术写作", "通识", "https://www.overleaf.com/learn", "Overleaf", ["文献综述", "作业", "评分量规"]),
            ("作业与测评", "学科竞赛项目中期检查表", "学科竞赛", "通识", "https://www.kaggle.com/", "Kaggle", ["学科竞赛", "中期检查", "项目"]),
            ("复习", "通识期末论文写作复习指南", "学术写作", "通识", "https://owl.purdue.edu/owl/purdue_owl.html", "Purdue OWL", ["通识", "论文写作", "复习指南"]),
        ],
    },
}


def main() -> dict:
    data = json.loads(SEED.read_text(encoding="utf-8"))
    by_id = {r["id"]: r for r in data}
    # 1) 补齐旧种子元数据
    for r in data:
        dom = r.get("domain") or "other"
        r.setdefault("audienceRole", "all")
        if r.get("audienceRole") == "all":
            r["subject"] = ("软件测试" if dom == "cs" and r.get("category") == "软件测试"
                            else SUBJECT_BY_DOMAIN.get(dom, "通识"))
        r.setdefault("subject", SUBJECT_BY_DOMAIN.get(dom, "通识"))
        r.setdefault("course", r.get("category") or "通识")
        r.setdefault("teachStage", "")

    def add(rid, title, kind, url, source, tags, domain, category, subcategory,
            difficulty, grade, major, subject, course, summary, audience_role,
            teach_stage="", audience="", teach_grade=""):
        if rid in by_id:
            return
        tags = list(dict.fromkeys(list(tags) + [subcategory, category]))
        note = summary
        item = {
            "id": rid, "title": title, "kind": kind, "url": url, "source": source,
            "tags": tags, "major": major, "grade": grade, "note": note, "domain": domain,
            "category": category, "subcategory": subcategory, "difficulty": difficulty,
            "audience": audience or ("教师" if audience_role == "teacher" else grade),
            "audienceRole": audience_role, "subject": subject, "course": course,
            "teachStage": teach_stage, "teachGrade": teach_grade,
            "summary": summary, "aiReason": f"按标题与知识点归入{rtax.domain_info(domain)['label']} › {category} › {subcategory}，适合{audience or grade}。",
            "origin": "seed", "classifiedBy": "curated", "status": "public",
        }
        data.append(item)
        by_id[rid] = item

    # 2) 大四 / 研究生学生资源
    for row in STUDENT_EXTRA:
        rid, title, kind, url, source, tags, domain, category, subcategory, difficulty, grade, subject, course, summary = row
        major = MAJOR_BY_DOMAIN.get(domain, "通识")
        add(rid, title, kind, url, source, tags, domain, category, subcategory, difficulty,
            grade, major, subject, course, summary, "student")

    # 3) 教师资源
    prefixes = {"软件测试": "st", "软件工程": "se", "高等数学": "math", "大学英语": "eng", "通识": "gen"}
    for subject, spec in TEACHER_SPEC.items():
        prefix = prefixes[subject]
        for i, (stage, title, sub, course, url, source, tags) in enumerate(spec["items"], 1):
            rid = f"tch_{prefix}_{i:02d}"
            found = rtax.find_subcategory(sub)
            assert found and found[0]["key"] == spec["domain"], (subject, sub)
            category = found[1]["name"]
            kind, why = TEACHER_TEACH_STAGE[stage]
            add(rid, title, kind, url, source, list(tags), spec["domain"], category, sub,
                "进阶", "", spec["major"], subject, course,
                f"教师{stage}资源：{title}。{why}", "teacher", teach_stage=stage,
                audience="教师", teach_grade="本科")

    SEED.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    from collections import Counter
    print(json.dumps({
        "total": len(data),
        "audienceRole": dict(Counter(x["audienceRole"] for x in data)),
        "grade": dict(Counter(x["grade"] for x in data)),
        "subject": dict(Counter(x["subject"] for x in data)),
        "teachStage": dict(Counter(x["teachStage"] for x in data)),
    }, ensure_ascii=False))
    return {"total": len(data)}


if __name__ == "__main__":
    main()