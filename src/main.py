import sys
import os
import json
import requests

# 添加项目根目录到 sys.path，以便能找到 src 模块
current_dir = os.path.dirname(os.path.abspath(__file__))
project_root = os.path.dirname(current_dir)
if project_root not in sys.path:
    sys.path.insert(0, project_root)

from src.client import AliASRClient
from src.config import Config

def save_text_result(data, output_file="result.txt"):
    """
    解析并保存识别结果
    """
    output = data.get("output", {})
    results = output.get("results", [])
    
    text_content = []
    
    # 尝试从 results 结构中提取文本
    if results:
        for entry in results:
            # 有些模型返回 transcription_url
            transcription_url = entry.get("transcription_url")
            if transcription_url:
                print(f"检测到结果 URL，正在下载详细结果: {transcription_url}")
                try:
                    resp = requests.get(transcription_url)
                    resp.raise_for_status()
                    detail_data = resp.json()
                    # 假设 detail_data 包含 transcripts 或 sentences
                    # 这里需要根据实际返回结构调整，暂时先保存整个 JSON
                    with open("result_detail.json", "w", encoding="utf-8") as f:
                        json.dump(detail_data, f, ensure_ascii=False, indent=2)
                    print("详细结果已保存到 result_detail.json")
                    
                    # 尝试简单的文本提取（如果结构是通用的）
                    if "transcripts" in detail_data:
                         for t in detail_data["transcripts"]:
                             text_content.append(t.get("text", ""))
                except Exception as e:
                    print(f"下载结果 URL 失败: {e}")
            
            # 有些模型直接返回 sentences
            if "sentences" in entry:
                for sent in entry["sentences"]:
                    text_content.append(sent.get("text", ""))
    
    # 如果没提取到文本，尝试直接看 output 里有没有 text 字段 (针对一句话识别，虽然这里是长语音)
    if not text_content and "text" in output:
        text_content.append(output["text"])

    # 如果还是空的，保存原始 JSON 以供分析
    if not text_content:
        print("未提取到纯文本内容，将保存原始 JSON 响应。")
        with open("result_raw.json", "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        return

    # 保存文本
    full_text = "\n".join(text_content)
    with open(output_file, "w", encoding="utf-8") as f:
        f.write(full_text)
    print(f"\n识别文本已保存到: {output_file}")
    print("-" * 30)
    print(full_text[:500] + ("..." if len(full_text) > 500 else ""))
    print("-" * 30)

def main():
    print("=== 阿里云 FunAudio-ASR MP3 转文本工具 ===")
    
    if not Config.API_KEY or Config.API_KEY == "your_api_key_here":
        print("错误: 请先在 .env 文件中配置 DASHSCOPE_API_KEY")
        return

    # 获取用户输入
    if len(sys.argv) > 1:
        file_url = sys.argv[1]
    else:
        file_url = input("请输入 MP3 文件的 URL (必须是公网可访问): ").strip()

    if not file_url:
        print("错误: URL 不能为空")
        return

    if not file_url.startswith("http"):
        print("错误: URL 必须以 http 或 https 开头")
        return

    client = AliASRClient()
    
    try:
        print(f"正在提交任务... URL: {file_url}")
        task_id = client.submit_task(file_url)
        print(f"任务提交成功，Task ID: {task_id}")
        
        final_data = client.wait_for_completion(task_id)
        
        save_text_result(final_data)
        
    except Exception as e:
        print(f"\n发生错误: {e}")

if __name__ == "__main__":
    main()
