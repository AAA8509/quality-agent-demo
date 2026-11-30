# -*- coding: utf-8 -*-
"""领域模型常量：智能卡个人化（贷记卡）工序、控制特性、缺陷目录。

这个文件是整个 Demo 的"业务词典"，所有风险规则、样例数据、前端标签都从这里取，
保证口径一致。真实项目里这些应该来自 MES/QMS 的主数据。
"""

# ---------------------------------------------------------------- 工序
# code, 中文名, 说明, 在工艺流程中的顺序
PROCESS_STEPS = [
    ("DATA_PREP",   "数据准备",   "制卡文件生成、字段校验、BIN/卡种匹配、去重"),
    ("CARD_FEED",   "白卡上线",   "基材领用、卡种匹配、芯片型号核对"),
    ("PRINT",       "卡面印刷",   "卡号 / 姓名 / 有效期平印与 OCR 校验"),
    ("EMBOSS",      "凸字",       "凸印高度、字间距、字符完整性"),
    ("MS_ENCODE",   "磁条编码",   "Track1/Track2 写入与读回、矫顽力"),
    ("CHIP_PERSO",  "芯片个人化", "IC 数据写入、密钥分散、应用安装、认证"),
    ("VERIFY",      "个人化校验", "磁道读回、芯片认证、CVV/iCVV 校验"),
    ("PIN_MAILER",  "PIN 制作",   "PIN 生成与卡号绑定、PIN 信封封口"),
    ("PACK",        "分拣装封",   "卡号与信封匹配、数量核对、邮寄地址"),
]
STEP_ORDER = {c: i for i, (c, *_ ) in enumerate(PROCESS_STEPS)}
STEP_LABEL = {c: n for c, n, *_ in PROCESS_STEPS}
STEP_DESC = {c: d for c, n, d in PROCESS_STEPS}

# ---------------------------------------------------------------- 控制等级
# 汽车行业用 CC/SC，卡片行业同样有"关键/重要/一般"分级，这里沿用可读性更好的叫法
CLASSIFY = {
    "CC": {"label": "关键特性", "short": "CC",
           "desc": "涉及账户资金或卡片可复制性，失效必须 100% 拦截", "severity_floor": 9,
           "color": "#f0432f"},
    "SC": {"label": "重要特性", "short": "SC",
           "desc": "影响客户体验或发卡行诉求，需过程能力保证", "severity_floor": 7,
           "color": "#f09a2f"},
    "N":  {"label": "一般特性", "short": "N",
           "desc": "常规过程控制即可", "severity_floor": 4,
           "color": "#7d8894"},
}

# ---------------------------------------------------------------- 检测方式强度
# 越靠前探测能力越强（D 值越低）
INSPECTION_STRENGTH = {
    "在线100%": {"rank": 0, "detect": 2, "desc": "设备逐卡全检并自动剔除"},
    "首件+终检": {"rank": 1, "detect": 4, "desc": "批次首末件检验"},
    "首件":     {"rank": 2, "detect": 6, "desc": "仅批次首件放行"},
    "巡检":     {"rank": 3, "detect": 6, "desc": "按频率抽样巡检"},
    "抽检":     {"rank": 4, "detect": 8, "desc": "AQL 抽样，存在漏检"},
    "自检":     {"rank": 5, "detect": 9, "desc": "操作员目视，无客观量具"},
}

# ---------------------------------------------------------------- 缺陷目录
# severity: 1-10 业务严重度；security: 是否涉及资金/数据安全类
DEFECTS = {
    "D01": {"name": "数据错写 / 串卡", "severity": 10, "security": True,
            "char": "卡号与制卡文件一致性", "steps": ["DATA_PREP", "PRINT", "VERIFY", "PACK"],
            "actions": ["隔离该批次并 100% 读回比对制卡文件",
                        "核查数据准备环节的去重与 BIN 校验逻辑",
                        "确认上游发卡行文件的交付版本与校验和"]},
    "D02": {"name": "磁条不可读 / Track 数据错误", "severity": 9, "security": True,
            "char": "磁道数据读回一致性", "steps": ["MS_ENCODE", "VERIFY"],
            "actions": ["复测磁条读写头与编码电流参数",
                        "抽测磁条矫顽力（LoCo/HiCo）是否与卡种匹配",
                        "核对 Track1/Track2 的字段格式与填充位"]},
    "D03": {"name": "芯片认证失败 / IC 写入失败", "severity": 9, "security": True,
            "char": "芯片认证通过率", "steps": ["CHIP_PERSO", "VERIFY"],
            "actions": ["复核密钥分散参数与发卡行索引",
                        "检查个人化脚本版本与卡片应用版本是否匹配",
                        "对失败卡片做 APDU 日志回溯，确认失败在 SELECT 还是 GEN AC"]},
    "D04": {"name": "卡号印刷错误 / OCR 不一致", "severity": 8, "security": True,
            "char": "卡号OCR一致性", "steps": ["PRINT"],
            "actions": ["校准 OCR 工位光源与对焦，复测误识率",
                        "确认印版文件版本与工单卡号段一致",
                        "对同批其余卡片补做 OCR 全检"]},
    "D05": {"name": "有效期印刷错误", "severity": 7, "security": False,
            "char": "有效期印刷正确性", "steps": ["PRINT"],
            "actions": ["核对有效期计算公式与工单参数",
                        "检查印版有效期字段的滚动规则"]},
    "D06": {"name": "持卡人姓名错误", "severity": 6, "security": False,
            "char": "持卡人姓名一致性", "steps": ["PRINT", "EMBOSS"],
            "actions": ["核对姓名字符集与生僻字转码规则",
                        "确认制卡文件姓名长度截断逻辑"]},
    "D07": {"name": "凸字高度超差", "severity": 5, "security": False,
            "char": "凸字高度", "steps": ["EMBOSS"],
            "actions": ["调整凸印压力与字模磨损补偿",
                        "按批次抽样测量凸字高度并做 CPK 复核"]},
    "D08": {"name": "卡面划伤 / 污损", "severity": 4, "security": False,
            "char": "卡面外观", "steps": ["CARD_FEED", "PACK"],
            "actions": ["检查传送带与叠卡机构的接触面",
                        "确认白卡来料外观抽检比例"]},
    "D09": {"name": "PIN 与卡号不匹配", "severity": 9, "security": True,
            "char": "PIN与卡号绑定正确性", "steps": ["PIN_MAILER"],
            "actions": ["核对 PIN 生成批次与卡号批次的绑定表",
                        "确认 PIN 信封打印与封装的排序逻辑",
                        "立即停止发卡，对已封装的 PIN 邮件做拦截"]},
    "D10": {"name": "信封卡号不匹配 / 漏装多装", "severity": 8, "security": True,
            "char": "卡号与信封匹配", "steps": ["PACK"],
            "actions": ["校验装封机读卡器与信封打印机的时序",
                        "对同批次已封邮件做抽检开封信封核对",
                        "复核装封数量对账表"]},
    "D11": {"name": "芯片触点损伤", "severity": 7, "security": False,
            "char": "芯片触点完整性", "steps": ["CARD_FEED", "CHIP_PERSO"],
            "actions": ["检查个人化设备触点探针的压力与清洁度",
                        "增加来料触点外观抽检"]},
    "D12": {"name": "非接触读距不足", "severity": 6, "security": False,
            "char": "芯片非接触读距", "steps": ["CHIP_PERSO", "VERIFY"],
            "actions": ["复测非接触天线耦合参数",
                        "检查卡片绕线品质与层压翘曲"]},
}

# 缺陷 -> 主要控制特性
DEFECT_CHAR = {k: v["char"] for k, v in DEFECTS.items()}


def steps_for_defect(code):
    return DEFECTS.get(code, {}).get("steps", [])


def severity_of(code, default=5):
    return DEFECTS.get(code, {}).get("severity", default)


def is_security(code):
    return bool(DEFECTS.get(code, {}).get("security"))


def actions_for(code):
    return DEFECTS.get(code, {}).get("actions", ["复核该工序控制方法并补充检验"])


# ---------------------------------------------------------------- 数据集
# kind, 中文名, 主键字段, 列定义（列名, 中文标签, 类型）
DATASETS = {
    "batches": {
        "label": "生产批次",
        "pk": "batch_id",
        "desc": "工单级的生产事实，是风险分析的最小聚合单元",
        "columns": [
            ("batch_id", "批次号", "text"), ("work_order", "工单号", "text"),
            ("card_product", "卡产品", "text"), ("card_type", "卡种", "text"),
            ("quantity", "计划数量", "int"), ("line", "产线", "text"),
            ("machine", "个人化设备", "text"), ("shift", "班次", "text"),
            ("operator", "操作员", "text"), ("customer", "发卡行", "text"),
            ("bin_prefix", "BIN 段", "text"), ("start_time", "开工时间", "datetime"),
            ("end_time", "完工时间", "datetime"), ("status", "状态", "text"),
        ],
    },
    "control_plan": {
        "label": "控制计划",
        "pk": "cp_id",
        "desc": "工序 × 控制特性的控制方法与反应计划，是「应做」的基准",
        "columns": [
            ("cp_id", "控制项编号", "text"), ("process_step", "工序", "text"),
            ("characteristic", "控制特性", "text"), ("spec", "规范/公差", "text"),
            ("classify", "特性等级", "text"), ("control_method", "控制方法", "text"),
            ("inspection_type", "检验方式", "text"), ("sample_size", "样本量", "text"),
            ("frequency", "频率", "text"), ("reaction_plan", "反应计划", "text"),
            ("equipment", "适用设备", "text"), ("owner", "责任人", "text"),
            ("revision", "版本", "text"), ("effective_date", "生效日期", "date"),
        ],
    },
    "quality_issues": {
        "label": "历史质量问题",
        "pk": "issue_id",
        "desc": "已发生的缺陷 / 客诉事件及其根因与措施，是「发生过」的证据",
        "columns": [
            ("issue_id", "问题编号", "text"), ("found_date", "发现日期", "date"),
            ("batch_id", "关联批次", "text"), ("process_step", "工序", "text"),
            ("defect_code", "缺陷代码", "text"), ("defect_desc", "缺陷描述", "text"),
            ("severity", "严重度", "int"), ("qty_affected", "影响数量", "int"),
            ("root_cause", "根因", "text"), ("containment", "围堵措施", "text"),
            ("corrective_action", "纠正措施", "text"), ("status", "状态", "text"),
            ("recurrence", "复发次数", "int"), ("cost_cny", "质量成本", "float"),
            ("owner", "责任人", "text"),
        ],
    },
    "inspection_records": {
        "label": "检测记录",
        "pk": "record_id",
        "desc": "过程检验的实测结果，提供能力与趋势的时间序列",
        "columns": [
            ("record_id", "记录编号", "text"), ("batch_id", "批次号", "text"),
            ("process_step", "工序", "text"), ("characteristic", "控制特性", "text"),
            ("inspection_type", "检验方式", "text"), ("sample_size", "样本量", "int"),
            ("defect_qty", "不合格数", "int"), ("measured_value", "实测值", "float"),
            ("lsl", "下规范限", "float"), ("usl", "上规范限", "float"),
            ("result", "判定", "text"), ("inspector", "检验员", "text"),
            ("inspect_time", "检验时间", "datetime"),
        ],
    },
}

DATASET_ORDER = ["batches", "control_plan", "quality_issues", "inspection_records"]

# 可测量的特性（有 lsl/usl，可算 CPK）
MEASURABLE = {
    "凸字高度": ("mm", 0.48, 0.56),
    "磁条信号幅度": ("mV", 32.0, 46.0),
    "套印偏移": ("mm", -0.15, 0.15),
    "芯片非接触读距": ("mm", 25.0, 60.0),
}
