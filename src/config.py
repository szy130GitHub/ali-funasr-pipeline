import os
from dotenv import load_dotenv

# 加载 .env 文件
load_dotenv()

class Config:
    API_KEY = os.getenv("DASHSCOPE_API_KEY")
    
    # 模型名称
    MODEL_NAME = "fun-asr"

    # FTP 配置
    FTP_HOST = os.getenv("FTP_HOST", "124.223.26.219")
    FTP_PORT = int(os.getenv("FTP_PORT", 21))
    FTP_USER = os.getenv("FTP_USER", "root")
    FTP_PASS = os.getenv("FTP_PASS", "")
    FTP_BASE_URL = os.getenv("FTP_BASE_URL", "http://124.223.26.219/music/")
    FTP_DIR = os.getenv("FTP_DIR", ".")

    if not API_KEY:
        print("警告: 未找到 DASHSCOPE_API_KEY 环境变量，请在 .env 文件中配置。")
