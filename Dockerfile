# 质量智能体 · 演示站镜像
# 纯标准库，不需要 pip install，镜像很小（约 60MB）
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

# 只有 Excel(.xlsx) 导入需要它；CSV 不用。装了让线上和本地行为一致。
RUN pip install --no-cache-dir -i https://pypi.tuna.tsinghua.edu.cn/simple openpyxl \
 || pip install --no-cache-dir openpyxl

COPY app/ ./app/
COPY web/ ./web/
COPY run.py ./

# 云端默认行为：
#   QA_HOST=0.0.0.0  让容器外能访问
#   QA_DEMO=1        启动时预置「基线 + 数据更新后」两次评估，审计页一打开就有对比
#   QA_RESET=1       每次启动重建干净样例，保证访客看到的画面一致
#   QA_KB_SEED=1     知识库为空时自动装入「脱敏样例」，不含任何真实客户/人员信息
# 口令请在你的平台上用环境变量 QA_PASSWORD 设置，不要写死在这里。
ENV QA_HOST=0.0.0.0 \
    QA_DEMO=1 \
    QA_RESET=1 \
    QA_KB_SEED=1

EXPOSE 8765

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import os,urllib.request;urllib.request.urlopen('http://127.0.0.1:%s/api/health'%os.environ.get('PORT','8765'),timeout=4)"

CMD ["python", "run.py"]
