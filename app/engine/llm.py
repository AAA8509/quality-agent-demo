# -*- coding: utf-8 -*-
"""可插拔大模型适配层。

离线优先：没有任何 API Key 时，规则引擎独立产出完整结果（叙述、建议、证据链都是
本地生成的），Demo 依然可跑通。配置了 OpenAI 兼容接口后，大模型只做"增强"：
  1) 给每条预警补一段根因假设与额外措施；
  2) 给整份清单写一段管理层摘要。
它不会改变风险分数——分数必须可复现、可审计，这是审计场景的硬约束。
"""
import json
import os
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CONFIG_PATH = os.path.join(ROOT, "config.json")

DEFAULT = {
    "base_url": "https://api.deepseek.com/v1",
    "model": "deepseek-chat",
    "api_key": "",
    "enabled": False,
    "timeout": 90,
}


def load_config():
    cfg = dict(DEFAULT)
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                cfg.update(json.load(f) or {})
        except Exception:
            pass
    # 环境变量优先，方便不落盘
    cfg["api_key"] = os.environ.get("QA_LLM_API_KEY") or cfg.get("api_key") or ""
    cfg["base_url"] = os.environ.get("QA_LLM_BASE_URL") or cfg.get("base_url") or DEFAULT["base_url"]
    cfg["model"] = os.environ.get("QA_LLM_MODEL") or cfg.get("model") or DEFAULT["model"]
    return cfg


def public_config():
    """给前端用：不回传明文 Key。"""
    cfg = load_config()
    key = cfg.get("api_key") or ""
    masked = (key[:4] + "•" * 6 + key[-4:]) if len(key) > 10 else ("已配置" if key else "")
    return {
        "base_url": cfg["base_url"], "model": cfg["model"],
        "enabled": bool(cfg.get("enabled")), "has_key": bool(key),
        "key_masked": masked, "ready": bool(key) and bool(cfg.get("enabled")),
    }


def save_config(patch):
    cfg = load_config()
    for k in ("base_url", "model", "enabled"):
        if k in patch:
            cfg[k] = patch[k]
    if "api_key" in patch and patch["api_key"] and "•" not in str(patch["api_key"]):
        cfg["api_key"] = patch["api_key"]
    if patch.get("clear_key"):
        cfg["api_key"] = ""
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    return public_config()


def is_ready():
    cfg = load_config()
    return bool(cfg.get("enabled")) and bool(cfg.get("api_key"))


class LLMError(RuntimeError):
    pass


def chat(messages, json_mode=True, temperature=0.2):
    cfg = load_config()
    if not cfg.get("api_key"):
        raise LLMError("未配置 API Key")
    url = cfg["base_url"].rstrip("/") + "/chat/completions"
    body = {
        "model": cfg["model"],
        "messages": messages,
        "temperature": temperature,
        "stream": False,
    }
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST", headers={
        "Content-Type": "application/json",
        "Authorization": f"Bearer {cfg['api_key']}",
    })
    try:
        with urllib.request.urlopen(req, timeout=int(cfg.get("timeout") or 90)) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "ignore")[:400]
        raise LLMError(f"HTTP {e.code}: {detail}")
    except Exception as e:
        raise LLMError(f"调用失败: {e}")
    try:
        content = payload["choices"][0]["message"]["content"]
    except (KeyError, IndexError):
        raise LLMError("响应格式异常")
    if json_mode:
        try:
            return json.loads(content)
        except json.JSONDecodeError:
            # 模型偶尔会包 ```json
            s = content.find("{")
            e = content.rfind("}")
            if s >= 0 and e > s:
                return json.loads(content[s:e + 1])
            raise LLMError("模型返回非 JSON")
    return content


SYSTEM = """你是智能卡个人化产线的质量工程师，擅长把统计数据翻译成车间能执行的动作。
只依据给定数据推理，不要编造未提供的数字。输出必须是合法 JSON。"""


def enrich(summary, items, top_n=8):
    """给预警清单补充根因假设与措施。失败时抛 LLMError，由调用方降级。"""
    top = sorted(items, key=lambda x: -x["score"])[:top_n]
    compact = []
    for it in top:
        compact.append({
            "key": it["key"],
            "工序": it["step_label"],
            "特性": it["characteristic"],
            "等级": it["level_label"],
            "风险分": it["score"],
            "S": it["S"], "O": it["O"], "D": it["D"],
            "近30天不合格率": None if it["metrics"]["rate30"] is None else round(it["metrics"]["rate30"] * 100, 3),
            "基线": None if it["metrics"]["baseline"] is None else round(it["metrics"]["baseline"] * 100, 3),
            "CPK": it["metrics"]["cpk"],
            "检验方式": it["metrics"]["inspection_type"],
            "集中设备": it["metrics"]["top_machine"],
            "信号": [s["name"] + "：" + s["detail"] for s in it["signals"]],
            "规则建议": it["recommendations"][:3],
        })
    user = f"""产线：智能卡个人化（贷记卡）。数据截止 {summary['anchor']}。
全厂风险指数 {summary['risk_index']}，高风险 {summary['levels']['red']} 项、中风险 {summary['levels']['orange']} 项。

以下是规则引擎给出的高风险项（已脱敏，供你补充判断）：
{json.dumps(compact, ensure_ascii=False, indent=1)}

请输出 JSON：
{{
  "brief": "面向质量经理的 3~4 句摘要，指出最该先处理的一件事及其依据",
  "items": [
    {{"key": "<原样返回 key>",
      "root_cause_hypothesis": "根因假设（1~2 句，必须基于上面的数字）",
      "insight": "为什么这个风险值得现在处理（1~2 句）",
      "extra_actions": ["补充的、规则没提到但现场可执行的动作", "..."]}}
  ]
}}
items 只需覆盖你判断最关键的最多 6 项。"""
    res = chat([{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}])
    if not isinstance(res, dict):
        raise LLMError("返回结构异常")
    return res


def test_connection():
    res = chat([
        {"role": "system", "content": "你是测试助手，只输出 JSON。"},
        {"role": "user", "content": '返回 {"ok": true, "msg": "连接正常"}'},
    ])
    return {"ok": True, "response": res, "model": load_config()["model"]}
