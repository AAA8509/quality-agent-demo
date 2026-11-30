# -*- coding: utf-8 -*-
"""样例数据生成器：智能卡个人化产线。

刻意埋入了几类典型风险信号，让风险引擎有东西可挖：
  1. CHIP_PERSO 在 PERSO-02 上近 30 天芯片认证失败激增，早于控制计划改版（变更风险 + 设备聚集）
  2. DATA_PREP「卡号与制卡文件一致性」是历史串卡根因，但控制计划里根本没有这一项（覆盖缺口）
  3. PRINT「卡号OCR一致性」为 CC 特性却只用首件检验（探测能力不足）
  4. MS_ENCODE 磁条信号幅度 CPK 约 1.0（过程能力不足）
  5. PIN_MAILER 一条 D09 问题开放超过 90 天未闭环（状态悬置）
  6. PACK 抽检方式 + 历史漏装，但当前稳定（低风险对照组）

所有卡号为虚构测试号段，不涉及真实账户。
"""
import random
from datetime import date, datetime, timedelta

from .domain import DEFECTS, DEFECT_CHAR, MEASURABLE, PROCESS_STEPS

ANCHOR = date(2026, 11, 25)
RNG = random.Random(20261125)

OPERATORS = ["张伟", "李静", "王强", "刘洋", "陈晨", "赵磊", "黄蕊", "孙浩"]
INSPECTORS = ["周敏", "孙倩", "吴涛", "郑菲", "何鹏"]
OWNERS = ["胡海", "徐明", "马兰", "高翔", "邓成"]

MACHINES = ["PERSO-01", "PERSO-02", "PERSO-03"]
LINES = {"PERSO-01": "L1", "PERSO-02": "L2", "PERSO-03": "L3"}
SHIFTS = ["早班", "中班", "夜班"]

PRODUCTS = [
    ("V-PLAT", "VISA 白金贷记卡", "411111"),
    ("UP-DIA", "银联钻石贷记卡", "621700"),
    ("MC-STD", "Mastercard 标准贷记卡", "555555"),
    ("UP-STD", "银联标准贷记卡", "622848"),
]
CUSTOMERS = ["发卡行·华东", "发卡行·华南", "发卡行·华北", "联名方·零售集团"]

# ---------------------------------------------------------------- 控制计划母版
# (工序, 特性, 规范, 等级, 控制方法, 检验方式, 样本量, 频率, 反应计划, 设备, 版本, 生效日)
CP_MASTER = [
    ("DATA_PREP", "制卡文件字段完整性", "必填字段 100% 非空", "SC",
     "文件解析校验 + 字段规则引擎", "首件", "整批文件", "每工单", "退回发卡行并重新下发文件", "个人化前置服务器", "B-2026.03", "2026-03-01"),
    ("DATA_PREP", "卡号Luhn校验", "校验位通过率 100%", "SC",
     "Luhn 算法自动校验", "首件", "整批文件", "每工单", "拦截文件并通知发卡行", "个人化前置服务器", "B-2026.03", "2026-03-01"),
    ("DATA_PREP", "BIN与卡种一致性", "BIN 段与卡种映射一致", "SC",
     "BIN 映射表比对", "首件", "整批文件", "每工单", "拦截并人工复核 BIN 表", "个人化前置服务器", "B-2026.03", "2026-03-01"),

    ("CARD_FEED", "卡种与工单匹配", "实物卡种 = 工单卡种", "SC",
     "扫码核对卡种", "首件", "5 张", "每批次", "隔离物料并追溯供应商", "上线读卡器", "A-2025.11", "2025-11-10"),
    ("CARD_FEED", "芯片型号核对", "芯片型号与脚本兼容", "SC",
     "型号识别 + 兼容表比对", "首件", "5 张", "每批次", "停线并更换物料", "上线读卡器", "A-2025.11", "2025-11-10"),

    ("PRINT", "卡号OCR一致性", "OCR 识别结果 = 制卡文件卡号", "CC",
     "OCR 视觉比对", "首件", "3 张", "每批次", "停线并复检同批全部卡片", "印刷工位", "C-2026.06", "2026-06-15"),
    ("PRINT", "有效期印刷正确性", "有效期 = 工单参数", "SC",
     "OCR 校验有效期字段", "巡检", "2 张", "每 2 小时", "停线核对印版参数", "印刷工位", "C-2026.06", "2026-06-15"),
    ("PRINT", "持卡人姓名一致性", "姓名 = 制卡文件", "N",
     "OCR 字符比对", "巡检", "2 张", "每 2 小时", "记录并抽检同批", "印刷工位", "C-2026.06", "2026-06-15"),

    ("PRINT", "套印偏移", "-0.15 ~ 0.15 mm", "N",
     "套印标记视觉测量", "抽检", "5 张", "每批次", "调整印版对位并复测", "印刷工位", "C-2026.06", "2026-06-15"),

    ("EMBOSS", "凸字高度", "0.48 ~ 0.56 mm", "N",
     "高度千分尺测量", "巡检", "3 张", "每 2 小时", "调整压力并复测", "凸印工位", "A-2025.11", "2025-11-10"),
    ("EMBOSS", "字符完整性", "无缺笔断划", "N",
     "目视 + 字模磨损台账", "自检", "全数", "连续", "更换字模", "凸印工位", "A-2025.11", "2025-11-10"),

    ("MS_ENCODE", "磁道数据读回一致性", "Track1/2 读回 = 写入数据", "CC",
     "编码后立即读回比对", "在线100%", "全数", "连续", "自动剔除并报警，同批 100% 复测", "编码工位", "B-2026.03", "2026-03-01"),
    ("MS_ENCODE", "磁条信号幅度", "32 ~ 46 mV", "SC",
     "磁通量量测仪", "抽检", "5 张", "每批次", "复测编码电流并调整磁头压力", "编码工位", "B-2026.03", "2026-03-01"),

    ("CHIP_PERSO", "IC数据写入一致性", "写入数据 = 制卡文件", "CC",
     "写入后读回比对", "在线100%", "全数", "连续", "自动剔除并记录 APDU 日志", "个人化设备", "D-2026.10", "2026-10-20"),
    ("CHIP_PERSO", "芯片认证通过率", "一次认证通过率 ≥ 99.5%", "CC",
     "GEN AC 认证 + 脚本校验", "在线100%", "全数", "连续", "停线排查密钥与脚本版本", "个人化设备", "D-2026.10", "2026-10-20"),
    ("CHIP_PERSO", "密钥分散正确性", "分散结果 = 发卡行密钥体系", "CC",
     "密钥分散向量抽验", "抽检", "3 张", "每批次", "复核发卡行密钥索引", "个人化设备", "D-2026.10", "2026-10-20"),

    ("VERIFY", "磁道读回校验", "读回一致且可被终端受理", "CC",
     "读回比对 + 终端模拟", "在线100%", "全数", "连续", "剔除并追溯编码工位", "校验工位", "B-2026.03", "2026-03-01"),
    ("VERIFY", "CVV/iCVV校验", "校验值 = 发卡行期望值", "CC",
     "HSM 校验", "在线100%", "全数", "连续", "拦截并告警发卡行", "校验工位", "B-2026.03", "2026-03-01"),
    ("VERIFY", "芯片非接触读距", "25 ~ 60 mm", "SC",
     "读距测试台", "抽检", "3 张", "每批次", "复测天线耦合参数", "校验工位", "B-2026.03", "2026-03-01"),

    ("PIN_MAILER", "PIN与卡号绑定正确性", "PIN 批号与卡号批号一一对应", "CC",
     "绑定表比对", "抽检", "5 封", "每批次", "拦截整批 PIN 邮件并重做", "PIN 封装机", "C-2026.06", "2026-06-15"),
    ("PIN_MAILER", "PIN信封封口完整性", "封口强度合格无开口", "N",
     "目视 + 拉力抽测", "抽检", "5 封", "每批次", "调整热封温度", "PIN 封装机", "C-2026.06", "2026-06-15"),

    ("PACK", "卡号与信封匹配", "信封窗口卡号 = 卡面卡号", "CC",
     "装封前读卡比对", "抽检", "10 封", "每批次", "", "装封机", "C-2026.06", "2026-06-15"),
    ("PACK", "装封数量核对", "实物数量 = 工单数量", "N",
     "称重复核 + 人工点数", "巡检", "整批", "每批次", "整批开箱复核", "装封机", "C-2026.06", "2026-06-15"),
]

# 刻意制造的覆盖缺口：以下特性在真实生产中存在、有历史问题，但控制计划未覆盖
CP_GAPS = [
    # (工序, 特性, 为什么缺失)
    ("DATA_PREP", "卡号与制卡文件一致性", "历史串卡根因，但未纳入控制计划"),
    ("CARD_FEED", "卡面外观", "白卡来料外观无控制项"),
    ("PACK", "芯片触点完整性", "触点损伤无过程控制项"),
]


# ---------------------------------------------------------------- 历史质量问题
# (缺陷码, 工序, 距今天数, 影响数量, 状态, 复发, 根因, 围堵, 纠正)
ISSUE_SPECS = [
    # —— CHIP_PERSO 近 30 天激增，集中在 PERSO-02，且发生在控制计划改版之后
    ("D03", "CHIP_PERSO", 6, 142, "验证中", 3, "个人化脚本 v3.2 与卡片应用版本 A0 兼容性不足，GEN AC 阶段返回 6985",
     "PERSO-02 停线，近 3 批整批复测并追溯 APDU 日志", "回退脚本至 v3.1，等待卡片供应商确认应用版本"),
    ("D03", "CHIP_PERSO", 12, 87, "开放", 2, "密钥索引偏移一位，导致分散密钥与发卡行不一致",
     "拦截同批未发卡片，按发卡行重新分散", "修正密钥索引配置并增加比对校验"),
    ("D03", "CHIP_PERSO", 19, 233, "开放", 2, "PERSO-02 触点探针压力衰减，接触不良引起写入超时",
     "更换探针组并复测触点压力", "将探针压力点检纳入日保养"),
    ("D03", "CHIP_PERSO", 27, 61, "已关闭", 1, "个人化脚本参数变更未同步至 PERSO-02",
     "回滚参数并复测", "变更后强制三台设备参数比对"),
    ("D03", "CHIP_PERSO", 74, 45, "已关闭", 1, "卡片应用版本 A0 首次导入，脚本未适配",
     "批次隔离复测", "建立应用版本兼容矩阵"),

    # —— DATA_PREP 串卡（覆盖缺口）
    ("D01", "DATA_PREP", 33, 18, "已关闭", 2, "去重窗口配置为 0，跨工单重复卡号未被拦截",
     "冻结相关批次并逐卡读回比对", "去重窗口恢复为 180 天并加入卡号唯一性强制校验"),
    ("D01", "DATA_PREP", 148, 9, "已关闭", 1, "制卡文件两次下发版本混用，旧版本数据被导入",
     "作废该工单并重新下发", "文件版本号与校验和强校验"),

    # —— PRINT 卡号 OCR
    ("D04", "PRINT", 9, 26, "开放", 1, "OCR 工位光源老化，浅色卡面识别率下降",
     "该批补做 OCR 全检", "更换光源并校准识别阈值"),
    ("D04", "PRINT", 51, 12, "已关闭", 1, "印版文件版本与工单卡号段不一致",
     "整批重印", "印版下发增加卡号段自动比对"),
    ("D04", "PRINT", 121, 7, "已关闭", 1, "OCR 识别字库缺少新字体",
     "人工复检", "更新字库并回归测试"),

    # —— MS_ENCODE 磁条
    ("D02", "MS_ENCODE", 22, 34, "已关闭", 1, "磁条编码电流偏高，信号幅度超出上限",
     "复测同批并调整电流", "电流参数纳入首件确认"),
    ("D02", "MS_ENCODE", 96, 15, "已关闭", 1, "HiCo/LoCo 磁条物料混料",
     "隔离物料", "物料上线扫码校验"),

    # —— PIN_MAILER 悬置问题
    ("D09", "PIN_MAILER", 97, 4, "开放", 1, "PIN 生成批次与卡号批次排序错位，导致 4 封 PIN 邮件错配",
     "拦截同批已封 PIN 邮件，逐封开封核对", "装封前增加 PIN 与卡号双向绑定校验"),
    ("D09", "PIN_MAILER", 186, 2, "已关闭", 1, "PIN 信封打印与封装排序逻辑缺陷",
     "拦截并重做", "排序逻辑修复并回归"),

    # —— PACK 装封
    ("D10", "PACK", 63, 11, "已关闭", 1, "装封机读卡器与信封打印时序偏差 120ms",
     "整批开箱复核", "时序补偿参数固化到配方"),
    ("D10", "PACK", 152, 6, "已关闭", 1, "人工补装环节未做数量对账",
     "补做数量对账", "补装须双人复核"),

    # —— CARD_FEED 外观 / 触点
    ("D08", "CARD_FEED", 17, 55, "已关闭", 1, "白卡来料表面有细微划伤，抽检比例不足未拦截",
     "全检剔除", "来料抽检比例由 0.5% 提高至 2%"),
    ("D08", "CARD_FEED", 88, 41, "已关闭", 1, "传送带压轮磨损刮伤卡面",
     "更换压轮", "压轮纳入周保养"),
    ("D08", "PACK", 132, 23, "已关闭", 1, "装封机叠卡机构摩擦卡面", "更换缓冲垫", "机构点检表更新"),
    ("D11", "CARD_FEED", 40, 19, "已关闭", 1, "来料芯片触点氧化，目视难以发现",
     "全检剔除", "增加触点导通抽测"),

    # —— EMBOSS
    ("D07", "EMBOSS", 45, 30, "已关闭", 1, "凸印字模磨损未按 5 万张更换",
     "更换字模并复测", "字模寿命台账强制卡控"),
    ("D07", "EMBOSS", 178, 12, "已关闭", 1, "凸印压力设定偏低", "调整压力", "压力参数纳入首件确认"),

    # —— VERIFY
    ("D12", "VERIFY", 58, 8, "已关闭", 1, "非接触读距处于下限边缘，部分终端无法受理",
     "复测并剔除", "读距测试台增加温度补偿"),
    ("D05", "PRINT", 106, 5, "已关闭", 1, "有效期滚动规则配置错误", "整批重印", "规则配置双人复核"),
    ("D06", "PRINT", 141, 3, "已关闭", 1, "姓名字符集转码错误，生僻字显示为问号",
     "整批重印", "补充生僻字字库"),
]


def _offsets(n, span_days=195):
    """生成 n 个距今天数，近期更密集（模拟产线爬坡）。"""
    out = []
    for i in range(n):
        x = (n - 1 - i) / (n - 1)
        out.append(round(span_days * (x ** 1.35)))
    return out


def generate(anchor=ANCHOR, n_batches=64):
    rng = RNG
    batches = []
    day_offsets = _offsets(n_batches)
    seq_by_month = {}

    for i, off in enumerate(day_offsets):
        d = anchor - timedelta(days=off)
        key = d.strftime("%y%m")
        seq_by_month[key] = seq_by_month.get(key, 0) + 1
        batch_id = f"B{key}-{seq_by_month[key]:03d}"
        # 设备选择：近期刻意让 PERSO-02 占比偏高，承接芯片认证失败的聚集信号
        if off <= 30:
            machine = rng.choices(MACHINES, weights=[2, 5, 3])[0]
        else:
            machine = rng.choices(MACHINES, weights=[4, 3, 3])[0]
        prod = rng.choice(PRODUCTS)
        shift = rng.choice(SHIFTS)
        start = datetime(d.year, d.month, d.day, rng.choice([7, 15, 23]), rng.choice([0, 10, 20, 30]))
        qty = rng.choice([3000, 5000, 8000, 10000, 12000, 15000, 20000, 30000])
        duration_h = max(1.5, qty / 6000)
        end = start + timedelta(hours=round(duration_h, 1))
        batches.append({
            "batch_id": batch_id,
            "work_order": f"WO-{d.strftime('%y%m%d')}-{seq_by_month[key]:02d}",
            "card_product": prod[1],
            "card_type": "贷记卡",
            "quantity": qty,
            "line": LINES[machine],
            "machine": machine,
            "shift": shift,
            "operator": rng.choice(OPERATORS),
            "customer": rng.choice(CUSTOMERS),
            "bin_prefix": prod[2],
            "start_time": start.strftime("%Y-%m-%d %H:%M"),
            "end_time": end.strftime("%Y-%m-%d %H:%M"),
            "status": "已完工" if off > 2 else rng.choice(["已完工", "生产中"]),
        })
    batches.sort(key=lambda b: b["start_time"])

    # ---------------- 控制计划
    control_plan = []
    for idx, row in enumerate(CP_MASTER, start=1):
        step, char, spec, cls, method, insp, size, freq, react, equip, rev, eff = row
        control_plan.append({
            "cp_id": f"CP-{idx:03d}", "process_step": step, "characteristic": char,
            "spec": spec, "classify": cls, "control_method": method,
            "inspection_type": insp, "sample_size": size, "frequency": freq,
            "reaction_plan": react, "equipment": equip,
            "owner": OWNERS[idx % len(OWNERS)], "revision": rev, "effective_date": eff,
        })

    # ---------------- 历史质量问题
    def batch_near(days_ago, prefer_machine=None):
        target = anchor - timedelta(days=days_ago)
        pool = [b for b in batches
                if abs((datetime.strptime(b["start_time"], "%Y-%m-%d %H:%M").date() - target).days) <= 10]
        if prefer_machine:
            pool = [b for b in pool if b["machine"] == prefer_machine] or pool
        if not pool:
            pool = batches
        pool.sort(key=lambda b: abs((datetime.strptime(b["start_time"], "%Y-%m-%d %H:%M").date() - target).days))
        return pool[0]["batch_id"]

    issues = []
    for i, (code, step, days_ago, qty, status, rec, root, contain, action) in enumerate(ISSUE_SPECS, start=1):
        d = anchor - timedelta(days=days_ago)
        prefer = "PERSO-02" if (code == "D03" and days_ago <= 30) else None
        sev = DEFECTS[code]["severity"]
        issues.append({
            "issue_id": f"QI-{d.strftime('%y%m')}-{i:03d}",
            "found_date": d.strftime("%Y-%m-%d"),
            "batch_id": batch_near(days_ago, prefer),
            "process_step": step,
            "defect_code": code,
            "defect_desc": DEFECTS[code]["name"],
            "severity": sev,
            "qty_affected": qty,
            "root_cause": root,
            "containment": contain,
            "corrective_action": action,
            "status": status,
            "recurrence": rec,
            "cost_cny": round(qty * rng.uniform(18, 65) + rng.uniform(500, 6000), 2),
            "owner": rng.choice(OWNERS),
        })
    issues.sort(key=lambda x: x["found_date"])

    # ---------------- 检测记录
    records = []
    rid = 0
    # 每工单的工序抽样：CC 工序必检，其余按概率
    step_prob = {
        "DATA_PREP": 0.45, "CARD_FEED": 0.6, "PRINT": 0.9, "EMBOSS": 0.55,
        "MS_ENCODE": 0.85, "CHIP_PERSO": 0.95, "VERIFY": 0.9,
        "PIN_MAILER": 0.6, "PACK": 0.75,
    }
    # 缺陷率基线（近 30 天会按信号调整）
    for b in batches:
        bdate = datetime.strptime(b["start_time"], "%Y-%m-%d %H:%M")
        days_ago = (anchor - bdate.date()).days
        recent = days_ago <= 30
        for step, *_ in PROCESS_STEPS:
            if rng.random() > step_prob[step]:
                continue
            chars = [c for s, c, *_ in CP_MASTER if s == step]
            # PACK 额外覆盖未在控制计划中的特性
            if step == "PACK":
                chars = chars + ["装封数量核对"]
            if step == "CARD_FEED":
                chars = chars + ["卡面外观"]
            for char in chars:
                cp = next((c for c in control_plan if c["process_step"] == step and c["characteristic"] == char), None)
                insp = cp["inspection_type"] if cp else "抽检"
                n = 1
                measurable = char in MEASURABLE
                if measurable:
                    unit, lsl, usl = MEASURABLE[char]
                    n = rng.randint(2, 5)
                else:
                    lsl = usl = None
                    n = 1

                for _ in range(n):
                    rid += 1
                    if measurable:
                        mu, sd = _meas_params(char)
                        if char == "磁条信号幅度" and recent:
                            sd *= 1.0
                        val = round(rng.gauss(mu, sd), 4 if "mm" == unit else 2)
                        ok = lsl <= val <= usl
                        records.append({
                            "record_id": f"INS-{rid:05d}", "batch_id": b["batch_id"],
                            "process_step": step, "characteristic": char,
                            "inspection_type": insp, "sample_size": 1, "defect_qty": 0 if ok else 1,
                            "measured_value": val, "lsl": lsl, "usl": usl,
                            "result": "OK" if ok else "NG",
                            "inspector": rng.choice(INSPECTORS),
                            "inspect_time": (bdate + timedelta(minutes=rng.randint(5, 600))).strftime("%Y-%m-%d %H:%M"),
                        })
                    else:
                        # 属性型：按样本量抽
                        size = _sample_size(insp, b["quantity"])
                        rate = _attr_rate(step, char, b["machine"], recent, rng)
                        ng = _binom(rate, size, rng)
                        records.append({
                            "record_id": f"INS-{rid:05d}", "batch_id": b["batch_id"],
                            "process_step": step, "characteristic": char,
                            "inspection_type": insp, "sample_size": size, "defect_qty": ng,
                            "measured_value": None, "lsl": None, "usl": None,
                            "result": "OK" if ng == 0 else "NG",
                            "inspector": rng.choice(INSPECTORS),
                            "inspect_time": (bdate + timedelta(minutes=rng.randint(5, 600))).strftime("%Y-%m-%d %H:%M"),
                        })

    return {
        "batches": batches,
        "control_plan": control_plan,
        "quality_issues": issues,
        "inspection_records": records,
    }


def _meas_params(char):
    if char == "凸字高度":
        return 0.520, 0.0075
    if char == "磁条信号幅度":
        return 39.4, 2.05       # CPK 约 1.05，刚好卡在 1.33 门槛下方
    if char == "套印偏移":
        return 0.004, 0.034
    if char == "芯片非接触读距":
        return 43.0, 4.2
    return 10.0, 1.0


def _sample_size(insp, qty):
    if insp == "在线100%":
        return qty
    if insp == "首件+终检":
        return 6
    if insp == "首件":
        return 3
    if insp == "巡检":
        return 5
    if insp == "抽检":
        return max(8, min(50, qty // 400))
    return 3


def _attr_rate(step, char, machine, recent, rng):
    """属性型特性的不合格率。近期信号集中在这里。"""
    base = 0.0008
    if step == "CHIP_PERSO" and char == "芯片认证通过率":
        base = 0.0165 if (recent and machine == "PERSO-02") else (0.004 if recent else 0.0018)
    elif step == "PRINT" and char == "卡号OCR一致性":
        base = 0.0042 if recent else 0.0016
    elif step == "MS_ENCODE" and char == "磁条信号幅度":
        base = 0.006
    elif step == "PIN_MAILER" and char == "PIN与卡号绑定正确性":
        base = 0.0025
    elif step == "PACK" and char == "卡号与信封匹配":
        base = 0.0012
    elif char in ("卡面外观", "芯片触点完整性"):
        base = 0.0035
    elif step == "EMBOSS" and char == "字符完整性":
        base = 0.0012
    return max(0.0, rng.gauss(base, base * 0.25))


def _binom(p, n, rng):
    """小 p 大 n 的二项抽样（正态近似 + 泊松修正）。"""
    p = max(0.0, min(1.0, p))
    if p == 0:
        return 0
    mu = p * n
    if mu < 8:
        # 泊松抽样
        L = 2.718281828459045 ** (-mu)
        k, prod = 0, 1.0
        while True:
            prod *= rng.random()
            if prod <= L:
                return k
            k += 1
    return max(0, int(round(rng.gauss(mu, (mu * (1 - p)) ** 0.5))))
