FROM python:3.11-slim

WORKDIR /app

# 必要なライブラリをインストール
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# コード類をコピー
COPY . .

# アプリケーションを起動
CMD ["python3", "app.py"]