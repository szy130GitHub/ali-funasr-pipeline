import os
import requests
import subprocess
import uuid
import ftplib
import re
from bs4 import BeautifulSoup
from .config import Config

class AudioProcessor:
    @staticmethod
    def get_xiaoyuzhou_info(url):
        """爬取小宇宙博客信息：标题和 m4a 地址"""
        try:
            headers = {
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'
            }
            proxies = {"http": None, "https": None}
            response = requests.get(url, headers=headers, proxies=proxies, timeout=15)
            response.raise_for_status()
            
            soup = BeautifulSoup(response.text, 'html.parser')
            
            # 1. 爬取标题 (<h1> 标签)
            title_tag = soup.find('h1')
            title = title_tag.get_text(strip=True) if title_tag else "未知标题"
            
            # 2. 爬取 m4a 地址
            # 小宇宙通常在 <script id="__NEXT_DATA__"> 中包含 media 链接
            m4a_url = None
            script_tag = soup.find('script', id='__NEXT_DATA__')
            if script_tag:
                import json
                try:
                    data = json.loads(script_tag.string)
                    # 尝试在 props 中查找
                    episode_data = data.get('props', {}).get('pageProps', {}).get('episode', {})
                    m4a_url = episode_data.get('mediaUrl')
                except:
                    pass
            
            # 如果没找到，尝试正则搜索
            if not m4a_url:
                match = re.search(r'https?://[^\s"\'<>]*\.m4a[^\s"\'<>]*', response.text)
                if match:
                    m4a_url = match.group(0)
            
            if not m4a_url:
                raise Exception("未能从小宇宙链接中提取到 .m4a 音频地址")
                
            return {
                "title": title,
                "m4a_url": m4a_url
            }
        except Exception as e:
            raise Exception(f"爬取小宇宙失败: {str(e)}")

    @staticmethod
    def list_ftp_files():
        """列出 FTP 服务器上的音频文件"""
        try:
            ftp = ftplib.FTP()
            ftp.connect(Config.FTP_HOST, Config.FTP_PORT, timeout=30)
            ftp.login(Config.FTP_USER, Config.FTP_PASS)
            ftp.set_pasv(False)
            
            if Config.FTP_DIR and Config.FTP_DIR != ".":
                try:
                    ftp.cwd(Config.FTP_DIR)
                except:
                    pass
            
            files = []
            ftp.retrlines('LIST', lambda line: files.append(line))
            ftp.quit()
            
            # 解析 LIST 输出 (简单解析文件名)
            parsed_files = []
            for line in files:
                parts = line.split()
                if len(parts) >= 9:
                    filename = " ".join(parts[8:])
                    if filename.lower().endswith(('.mp3', '.m4a', '.wav')):
                        parsed_files.append({
                            "name": filename,
                            "url": f"{Config.FTP_BASE_URL}{filename}"
                        })
            return parsed_files
        except Exception as e:
            raise Exception(f"获取 FTP 文件列表失败: {str(e)}")

    @staticmethod
    def download_file(url, target_path):
        """下载远程文件"""
        proxies = {"http": None, "https": None}
        response = requests.get(url, stream=True, proxies=proxies, timeout=30)
        response.raise_for_status()
        with open(target_path, 'wb') as f:
            for chunk in response.iter_content(chunk_size=8192):
                f.write(chunk)
        return target_path

    @staticmethod
    def convert_to_mp3(input_path, output_path):
        """使用 ffmpeg 转换为 mp3"""
        command = [
            'ffmpeg', '-y', 
            '-i', input_path,
            '-ar', '16000',
            '-ac', '1',
            '-b:a', '128k',
            output_path
        ]
        result = subprocess.run(command, capture_output=True, text=True)
        if result.returncode != 0:
            raise Exception(f"ffmpeg 转换失败: {result.stderr}")
        return output_path

    @staticmethod
    def upload_to_ftp(local_path, remote_filename):
        """上传文件到 FTP"""
        from ftplib import FTP
        try:
            ftp = FTP()
            ftp.connect(Config.FTP_HOST, Config.FTP_PORT, timeout=60)
            ftp.login(Config.FTP_USER, Config.FTP_PASS)
            
            # 使用主动模式 (Active Mode)，解决某些防火墙下的被动模式连接超时问题
            ftp.set_pasv(False)
            
            # 切换到二进制模式
            ftp.voidcmd('TYPE I')
            
            # 进入目标目录
            if Config.FTP_DIR and Config.FTP_DIR != ".":
                try:
                    ftp.cwd(Config.FTP_DIR)
                except:
                    pass
            
            with open(local_path, 'rb') as f:
                ftp.storbinary(f'STOR {remote_filename}', f, blocksize=8192)
            
            ftp.quit()
            return f"{Config.FTP_BASE_URL}{remote_filename}"
        except Exception as e:
            raise Exception(f"FTP 上传失败: {str(e)}")

    @classmethod
    def process_remote_m4a(cls, m4a_url, custom_title=None):
        """全流程：下载 -> 转码 -> 上传"""
        temp_dir = "temp_processing"
        os.makedirs(temp_dir, exist_ok=True)
        
        file_uuid = str(uuid.uuid4())
        # 如果有标题，尝试使用标题作为文件名，否则用 uuid
        clean_title = re.sub(r'[\\/*?:"<>|]', '_', custom_title) if custom_title else file_uuid
        
        m4a_path = os.path.join(temp_dir, f"{file_uuid}.m4a")
        mp3_filename = f"{clean_title}.mp3"
        mp3_path = os.path.join(temp_dir, mp3_filename)
        
        try:
            # 1. 下载
            cls.download_file(m4a_url, m4a_path)
            
            # 2. 转码
            cls.convert_to_mp3(m4a_path, mp3_path)
            
            # 3. 上传
            public_url = cls.upload_to_ftp(mp3_path, mp3_filename)
            
            return public_url, mp3_filename
        finally:
            # 清理临时文件
            if os.path.exists(m4a_path): os.remove(m4a_path)
            if os.path.exists(mp3_path): os.remove(mp3_path)
