FROM python:3.11-slim

WORKDIR /app

# 必要なライブラリをインストール（版は requirements.lock で固定。更新方法は README）
COPY requirements.lock .
RUN pip install --no-cache-dir -r requirements.lock

# コード類をコピー
COPY . .

# アプリケーションを起動
CMD ["python3", "app.py"]