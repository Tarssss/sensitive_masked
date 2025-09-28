# 使用 Python 3.8 的輕量級映像檔作為基礎
FROM python:3.8-slim

#更新 apt-get 并安装 lxml 所需的系统依赖
RUN apt-get update && apt-get install -y \
    libxml2-dev \
    libxslt-dev \
    zlib1g-dev \
    gcc \
    && rm -rf /var/lib/apt/lists/*

# 將容器內的工作目錄設定為 /app
WORKDIR /app

# 將 requirements.txt 複製到容器中
COPY requirements.txt .

# 在容器中安裝所有需要的 Python 程式庫
RUN pip install --no-cache-dir -r requirements.txt

# 將你整個專案資料夾的所有內容複製到容器的 /app 目錄
COPY . .

# 設定容器啟動時的預設命令
CMD ["uvicorn", "api:app", "--host", "0.0.0.0", "--port", "8000"]
