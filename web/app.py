import os
import sys
import threading
import time
import json
import uuid
import requests
from flask import Flask, render_template, request, jsonify, send_file
from werkzeug.utils import secure_filename

# 添加项目根目录到 path
current_dir = os.path.dirname(os.path.abspath(__file__))
project_root = os.path.dirname(current_dir)
if project_root not in sys.path:
    sys.path.insert(0, project_root)

# 强制清理环境中的代理设置，防止连接失败
os.environ.pop('HTTP_PROXY', None)
os.environ.pop('HTTPS_PROXY', None)
os.environ.pop('http_proxy', None)
os.environ.pop('https_proxy', None)

from src.client import AliASRClient
from src.config import Config
from src.processor import AudioProcessor

app = Flask(__name__, template_folder='templates', static_folder='static')

@app.errorhandler(Exception)
def handle_exception(e):
    """全局异常处理器，确保返回 JSON"""
    print(f"发生未捕获异常: {str(e)}")
    import traceback
    traceback.print_exc()
    return jsonify({"error": str(e)}), 500

# 任务存储 (简单内存存储，实际生产应使用数据库)
tasks = {}
# 任务锁
tasks_lock = threading.Lock()

# 结果汇聚文件
MERGED_RESULT_FILE = os.path.join(project_root, "merged_transcripts.txt")
TRANSCRIPT_FOLDER = os.path.join(project_root, "transcripts")
UPLOAD_FOLDER = os.path.join(project_root, "uploads")
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(TRANSCRIPT_FOLDER, exist_ok=True)

app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER
app.config['TRANSCRIPT_FOLDER'] = TRANSCRIPT_FOLDER
ALLOWED_EXTENSIONS = {'mp3', 'wav', 'm4a', 'aac', 'ogg', 'amr'}

def allowed_file(filename):
    return '.' in filename and \
           filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

def check_url_accessibility(url):
    """
    检查 URL 是否可访问 (HEAD 请求)
    """
    proxies = {"http": None, "https": None}
    try:
        # 使用 verify=False 避免 SSL 证书问题，timeout=5 避免阻塞太久
        # 这里使用 stream=True 避免下载大文件
        resp = requests.head(url, timeout=5, verify=False, allow_redirects=True, proxies=proxies)
        if resp.status_code >= 400:
             # 有些服务器不支持 HEAD，尝试 GET range
             resp = requests.get(url, headers={"Range": "bytes=0-10"}, timeout=5, verify=False, stream=True, proxies=proxies)
             if resp.status_code >= 400:
                 return False, f"HTTP {resp.status_code}"
        return True, "OK"
    except Exception as e:
        return False, str(e)

def process_task(task_uuid, file_path_or_url, diarization_enabled=True, speaker_count=None):
    """
    后台处理单个转录任务
    """
    client = AliASRClient()
    
    with tasks_lock:
        tasks[task_uuid]['status'] = 'running'
        is_local = tasks[task_uuid].get('is_local', False)
        tasks[task_uuid]['log'].append(f"开始处理任务 (本地模式: {'是' if is_local else '否'})")
    
    # 0. 如果是本地文件，先上传到 FTP
    if is_local:
        try:
            filename = os.path.basename(file_path_or_url)
            with tasks_lock:
                tasks[task_uuid]['log'].append(f"正在将本地文件上传至 FTP: {filename}...")
            
            # 执行上传
            ftp_url = AudioProcessor.upload_to_ftp(file_path_or_url, filename)
            
            # 上传成功后，更新路径为 FTP URL，并将模式转为非本地（公网 URL 模式）
            final_url = ftp_url
            with tasks_lock:
                tasks[task_uuid]['url'] = ftp_url # 更新前端显示的 URL
                tasks[task_uuid]['log'].append(f"FTP 上传成功: {ftp_url}")
                # 删除本地临时文件
                if os.path.exists(file_path_or_url):
                    os.remove(file_path_or_url)
                    tasks[task_uuid]['log'].append("已清理本地临时文件")
            
            file_path_or_url = final_url
            is_local = False # 接下来按公网 URL 处理
        except Exception as ftp_err:
            with tasks_lock:
                tasks[task_uuid]['status'] = 'failed'
                tasks[task_uuid]['error'] = f"FTP 上传失败: {str(ftp_err)}"
                tasks[task_uuid]['log'].append(f"❌ FTP 上传失败: {str(ftp_err)}")
            return

    with tasks_lock:
        tasks[task_uuid]['log'].append(f"准备提交转录 (说话人分离: {'开启' if diarization_enabled else '关闭'}, 人数: {speaker_count or '自动'})")
    
    # 1. 预检查 URL 可访问性
    is_accessible, check_msg = check_url_accessibility(file_path_or_url)
    if not is_accessible:
        with tasks_lock:
            tasks[task_uuid]['log'].append(f"⚠️ 警告: 本地预检查 URL 失败 ({check_msg})，尝试强制提交...")
    else:
        with tasks_lock:
            tasks[task_uuid]['log'].append(f"URL 预检查通过")

    try:
        # 1. 提交任务
        ali_task_id, submit_response = client.submit_task(
            file_path_or_url, 
            diarization_enabled=diarization_enabled, 
            speaker_count=speaker_count
        )
        with tasks_lock:
            tasks[task_uuid]['ali_task_id'] = ali_task_id
            tasks[task_uuid]['ali_response'] = submit_response
            tasks[task_uuid]['log'].append(f"任务已提交，阿里云 Task ID: {ali_task_id}")
        
        # 2. 轮询结果
        while True:
            try:
                data = client.get_task_status(ali_task_id)
                output = data.get("output", {})
                status = output.get("task_status")
                
                # 将完整的阿里云响应保存到任务信息中，以便前端显示
                with tasks_lock:
                    tasks[task_uuid]['ali_response'] = data
            except Exception as polling_error:
                print(f"轮询任务 {ali_task_id} 状态时发生错误: {polling_error}")
                # 轮询失败不代表任务失败，继续重试
                time.sleep(5)
                continue
            
            if status == "SUCCEEDED":
                # 解析结果
                text_content = []
                results = output.get("results", [])
                
                if results:
                    for entry in results:
                        # 1. 优先处理 transcription_url (详细 JSON 结果)
                        transcription_url = entry.get("transcription_url")
                        if transcription_url:
                            import requests
                            try:
                                resp = requests.get(transcription_url)
                                if resp.status_code == 200:
                                    detail_data = resp.json()
                                    if "transcripts" in detail_data:
                                        for t in detail_data["transcripts"]:
                                            # 处理详细结果中的 sentences
                                            if "sentences" in t:
                                                last_speaker = None
                                                current_paragraph = ""
                                                
                                                for sent in t["sentences"]:
                                                    speaker_id = sent.get("speaker_id")
                                                    text = sent.get("text", "")
                                                    
                                                    if speaker_id is not None:
                                                        if speaker_id != last_speaker:
                                                            # 换人了，先保存上一段
                                                            if current_paragraph:
                                                                text_content.append(current_paragraph)
                                                            # 开始新一段
                                                            last_speaker = speaker_id
                                                            current_paragraph = f"[说话人 {speaker_id}]: {text}"
                                                        else:
                                                            # 还是同一个人，直接拼接
                                                            current_paragraph += text
                                                    else:
                                                        # 无说话人 ID，直接添加
                                                        text_content.append(text)
                                                
                                                if current_paragraph:
                                                    text_content.append(current_paragraph)
                            except Exception as e:
                                with tasks_lock:
                                    tasks[task_uuid]['log'].append(f"下载详细结果失败: {e}")

                        # 2. 如果没有详细结果链接，尝试直接处理 output 中的 sentences
                        elif "sentences" in entry:
                            last_speaker = None
                            current_paragraph = ""
                            
                            for sent in entry["sentences"]:
                                speaker_id = sent.get("speaker_id")
                                text = sent.get("text", "")
                                
                                if speaker_id is not None:
                                    if speaker_id != last_speaker:
                                        if current_paragraph:
                                            text_content.append(current_paragraph)
                                        last_speaker = speaker_id
                                        current_paragraph = f"[说话人 {speaker_id}]: {text}"
                                    else:
                                        current_paragraph += text
                                else:
                                    text_content.append(text)
                            
                            if current_paragraph:
                                text_content.append(current_paragraph)
                
                # Fallback: 如果以上都没拿到内容，使用基础 text
                if not text_content and "text" in output:
                    text_content.append(output["text"])
                
                final_text = "\n".join(text_content)
                
                # 保存到本地文件
                filename_base = os.path.basename(file_path_or_url).rsplit('.', 1)[0]
                transcript_path = os.path.join(app.config['TRANSCRIPT_FOLDER'], f"{filename_base}_{task_uuid[:8]}.txt")
                try:
                    with open(transcript_path, 'w', encoding='utf-8') as f:
                        f.write(f"Source: {file_path_or_url}\n")
                        f.write(f"Time: {time.ctime()}\n\n")
                        f.write(final_text)
                except Exception as save_err:
                    print(f"保存本地转录文件失败: {save_err}")

                with tasks_lock:
                    tasks[task_uuid]['status'] = 'completed'
                    tasks[task_uuid]['result'] = final_text
                    tasks[task_uuid]['transcript_path'] = transcript_path
                    tasks[task_uuid]['log'].append("转录成功并已存入本地")
                break
                
            elif status == "FAILED":
                code = output.get("code", "Unknown")
                msg = output.get("message", "未知错误")
                print(f"任务 {task_uuid} 失败: {code} - {msg}")
                with tasks_lock:
                    tasks[task_uuid]['status'] = 'failed'
                    tasks[task_uuid]['error'] = f"{code}: {msg}"
                    tasks[task_uuid]['log'].append(f"转录失败: {code} - {msg}")
                break
            
            else:
                # PENDING or RUNNING
                time.sleep(2)
                
    except Exception as e:
        import traceback
        error_detail = traceback.format_exc()
        print(f"!!! 任务 {task_uuid} 处理过程中发生异常 !!!")
        print(error_detail)
        with tasks_lock:
            tasks[task_uuid]['status'] = 'failed'
            # 如果错误信息太简略（如 'code'），则使用更完整的错误描述
            tasks[task_uuid]['error'] = f"程序异常: {str(e)}" if len(str(e)) > 10 else f"系统内部错误: {error_detail.splitlines()[-1]}"
            tasks[task_uuid]['log'].append(f"❌ 发生异常: {str(e)}")
            tasks[task_uuid]['log'].append(f"Traceback: {error_detail}")

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/api/add_tasks', methods=['POST'])
def add_tasks():
    data = request.json
    urls = data.get('urls', [])
    diarization_enabled = data.get('diarization_enabled', True)
    speaker_count = data.get('speaker_count')
    
    if not urls:
        return jsonify({"error": "没有提供 URL"}), 400
    
    new_tasks = []
    
    for url in urls:
        url = url.strip()
        if not url: continue
        
        task_uuid = str(uuid.uuid4())
        task_info = {
            'id': task_uuid,
            'url': url,
            'is_local': False,
            'status': 'pending', # pending, running, completed, failed
            'ali_task_id': None,
            'ali_response': None,
            'result': None,
            'error': None,
            'log': [],
            'created_at': time.time()
        }
        
        with tasks_lock:
            tasks[task_uuid] = task_info
        
        # 启动线程处理
        thread = threading.Thread(target=process_task, args=(task_uuid, url, diarization_enabled, speaker_count))
        thread.daemon = True
        thread.start()
        
        new_tasks.append(task_info)
        
    return jsonify({"message": f"已添加 {len(new_tasks)} 个任务", "tasks": new_tasks})

@app.route('/api/upload', methods=['POST'])
def upload_files():
    if 'files' not in request.files:
        return jsonify({"error": "没有选择文件"}), 400
    
    # 获取表单中的参数
    diarization_enabled = request.form.get('diarization_enabled', 'true').lower() == 'true'
    speaker_count = request.form.get('speaker_count')
    if not speaker_count or speaker_count == '':
        speaker_count = None
    
    files = request.files.getlist('files')
    if not files or files[0].filename == '':
        return jsonify({"error": "没有选择文件"}), 400
    
    new_tasks = []
    for file in files:
        if file and allowed_file(file.filename):
            filename = secure_filename(file.filename)
            # 为了避免重名，加上 uuid
            unique_filename = f"{uuid.uuid4()}_{filename}"
            file_path = os.path.join(app.config['UPLOAD_FOLDER'], unique_filename)
            file.save(file_path)
            
            task_uuid = str(uuid.uuid4())
            task_info = {
                'id': task_uuid,
                'url': filename,  # 界面显示用原名
                'file_path': file_path, # 后端识别用绝对路径
                'is_local': True,
                'status': 'pending',
                'ali_task_id': None,
                'ali_response': None,
                'result': None,
                'error': None,
                'log': [],
                'created_at': time.time()
            }
            
            with tasks_lock:
                tasks[task_uuid] = task_info
            
            # 启动线程处理，注意这里传的是 file_path 而不是 url
            thread = threading.Thread(target=process_task, args=(task_uuid, file_path, diarization_enabled, speaker_count))
            thread.daemon = True
            thread.start()
            
            new_tasks.append(task_info)
            
    return jsonify({"message": f"已上传并添加 {len(new_tasks)} 个任务", "tasks": new_tasks})

@app.route('/api/tasks', methods=['GET'])
def get_tasks():
    with tasks_lock:
        # 按时间倒序返回
        sorted_tasks = sorted(tasks.values(), key=lambda x: x['created_at'], reverse=True)
    return jsonify(sorted_tasks)

@app.route('/api/merge_results', methods=['POST'])
def merge_results():
    """
    将所有完成的任务结果合并到一个文件
    """
    with tasks_lock:
        completed_tasks = [t for t in tasks.values() if t['status'] == 'completed' and t['result']]
    
    if not completed_tasks:
        return jsonify({"error": "没有已完成的任务可合并"}), 400
        
    # 按创建时间正序排列
    completed_tasks.sort(key=lambda x: x['created_at'])
    
    content = f"=== 阿里云语音转录合并结果 (共 {len(completed_tasks)} 条) ===\n\n"
    for i, task in enumerate(completed_tasks, 1):
        content += f"--- 任务 {i} ---\n"
        content += f"源文件: {task['url']}\n"
        content += f"时间: {time.ctime(task['created_at'])}\n"
        content += f"\n{task['result']}\n"
        content += "\n" + "="*50 + "\n\n"
        
    try:
        with open(MERGED_RESULT_FILE, 'w', encoding='utf-8') as f:
            f.write(content)
        return jsonify({"message": "合并成功", "file_path": MERGED_RESULT_FILE, "content_preview": content[:500]})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/api/convert_and_upload', methods=['POST'])
def convert_and_upload():
    """
    接收 m4a URL，转码并上传到 FTP
    """
    data = request.json
    m4a_url = data.get('url')
    custom_title = data.get('title')
    
    if not m4a_url:
        return jsonify({"error": "没有提供 URL"}), 400
    
    try:
        # 这个操作可能比较耗时，但在简单场景下我们先做同步处理
        # 实际生产中建议使用 Celery 或 Redis Queue
        public_url, filename = AudioProcessor.process_remote_m4a(m4a_url, custom_title)
        return jsonify({
            "success": True, 
            "original_url": m4a_url, 
            "converted_url": public_url,
            "filename": filename
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/api/crawl_xiaoyuzhou', methods=['POST'])
def crawl_xiaoyuzhou():
    """爬取小宇宙链接信息"""
    data = request.json
    url = data.get('url')
    if not url:
        return jsonify({"error": "没有提供 URL"}), 400
    try:
        info = AudioProcessor.get_xiaoyuzhou_info(url)
        return jsonify(info)
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/api/ftp_files', methods=['GET'])
def get_ftp_files():
    """获取 FTP 上的文件列表"""
    try:
        files = AudioProcessor.list_ftp_files()
        return jsonify(files)
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/api/local_transcripts', methods=['GET'])
def get_local_transcripts():
    """获取本地存储的转录结果列表"""
    try:
        files = []
        for f in os.listdir(app.config['TRANSCRIPT_FOLDER']):
            if f.endswith('.txt'):
                file_path = os.path.join(app.config['TRANSCRIPT_FOLDER'], f)
                files.append({
                    "name": f,
                    "created_at": os.path.getctime(file_path),
                    "size": os.path.getsize(file_path)
                })
        # 按时间倒序
        files.sort(key=lambda x: x['created_at'], reverse=True)
        return jsonify(files)
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/api/view_transcript/<filename>', methods=['GET'])
def view_transcript(filename):
    """查看本地转录文件内容"""
    try:
        file_path = os.path.join(app.config['TRANSCRIPT_FOLDER'], filename)
        if not os.path.exists(file_path):
            return "文件不存在", 404
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read()
        return content
    except Exception as e:
        return str(e), 500

@app.route('/api/download_merged', methods=['GET'])
def download_merged():
    if os.path.exists(MERGED_RESULT_FILE):
        return send_file(MERGED_RESULT_FILE, as_attachment=True, download_name="merged_transcripts.txt")
    else:
        return "文件不存在，请先执行合并操作", 404

if __name__ == '__main__':
    print(f">>> 阿里云 ASR Web 服务启动中 (已包含转换接口) <<<")
    app.run(debug=True, host='0.0.0.0', port=5000, use_reloader=False)
