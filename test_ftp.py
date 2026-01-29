import ftplib
import sys
import os

# 模拟从 src.config 导入，方便直接运行
FTP_HOST = "124.223.26.219"
FTP_PORT = 21
FTP_USER = "root"
FTP_PASS = "XRXpaETXLnjMzky7"

def test_ftp():
    print(f"尝试连接到 FTP: {FTP_HOST}:{FTP_PORT}...")
    ftp = ftplib.FTP()
    try:
        # 设置调试级别以查看详细交互
        ftp.set_debuglevel(2)
        
        # 1. 连接
        resp = ftp.connect(FTP_HOST, FTP_PORT, timeout=10)
        print(f"连接成功: {resp}")
        
        # 2. 登录
        print(f"尝试登录用户: {FTP_USER}...")
        resp = ftp.login(FTP_USER, FTP_PASS)
        print(f"登录成功: {resp}")

        # 尝试切换被动模式
        print("关闭被动模式 (使用主动模式)...")
        ftp.set_pasv(False)
        
        # 3. 列出目录
        print("尝试列出当前目录内容:")
        files = []
        ftp.dir(files.append)
        for f in files:
            print(f"  {f}")
            
        # 4. 尝试进入 music 目录
        print("尝试进入 music 目录...")
        try:
            ftp.cwd("music")
            print("进入 music 目录成功")
        except Exception as e:
            print(f"进入 music 目录失败 (可能不存在): {e}")
            
        ftp.quit()
        print("\nFTP 测试完成: 成功")
        
    except Exception as e:
        print(f"\nFTP 测试失败: {str(e)}")
        # 如果是 421 错误，特别提示
        if "421" in str(e):
            print("\n提示: 服务器返回 421 错误，这通常意味着服务器端的 pure-ftpd 数据库损坏或需要更新。")
            print("建议在服务器上执行: pure-pw mkdb")

if __name__ == "__main__":
    test_ftp()
