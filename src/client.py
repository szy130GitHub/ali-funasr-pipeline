import time
import os
import dashscope
from dashscope.audio.asr import Transcription
from .config import Config

class AliASRClient:
    def __init__(self):
        self.api_key = Config.API_KEY
        dashscope.api_key = self.api_key

    def _safe_get(self, obj, attr, default=None):
        """
        极其安全地获取 dashscope 响应对象中的属性
        """
        if obj is None:
            return default
        try:
            # 优先尝试字典方式访问
            if isinstance(obj, dict):
                return obj.get(attr, default)
            # 其次尝试直接属性访问
            if hasattr(obj, attr):
                return getattr(obj, attr, default)
            # 最后尝试通过 SDK 的 __getitem__ 机制 (可能抛出 KeyError)
            return obj[attr]
        except (KeyError, AttributeError, TypeError):
            return default

    def submit_task(self, file_path_or_url, language_hints=None, diarization_enabled=True, speaker_count=None):
        """
        提交语音识别任务
        """
        # 强制清理环境中的代理设置
        os.environ.pop('HTTP_PROXY', None)
        os.environ.pop('HTTPS_PROXY', None)
        os.environ.pop('http_proxy', None)
        os.environ.pop('https_proxy', None)
        
        # 如果是本地文件，使用 SDK 的内部上传逻辑
        final_url = file_path_or_url
        if os.path.exists(file_path_or_url) and not (file_path_or_url.startswith('http://') or file_path_or_url.startswith('https://')):
            # 转换为绝对路径并加上 file:// 前缀，SDK 内部会自动处理上传
            final_url = 'file://' + os.path.abspath(file_path_or_url).replace('\\', '/')

        params = {}
        if language_hints:
            params["language_hints"] = language_hints
            
        # 设置说话人分离
        if diarization_enabled:
            params["diarization_enabled"] = True
            if speaker_count is not None and str(speaker_count).isdigit():
                params["speaker_count"] = int(speaker_count)

        # 使用 SDK 提交
        task = Transcription.async_call(
            model=Config.MODEL_NAME,
            file_urls=[final_url],
            **params
        )
        
        # 构造可序列化的初始响应
        submit_response = {
            "status_code": self._safe_get(task, 'status_code'),
            "request_id": self._safe_get(task, 'request_id'),
            "code": self._safe_get(task, 'code'),
            "message": self._safe_get(task, 'message'),
            "output": {
                "task_id": self._safe_get(task.output, 'task_id') if hasattr(task, 'output') else None,
                "task_status": self._safe_get(task.output, 'task_status') if hasattr(task, 'output') else None
            }
        }

        if task.status_code == 200:
            return task.output.task_id, submit_response
        else:
            raise Exception(f"提交失败: {submit_response['code']} - {submit_response['message']}")

    def get_task_status(self, task_id):
        """
        查询任务状态
        """
        task = Transcription.fetch(task=task_id)
        
        # 将 SDK 响应对象转换为可 JSON 序列化的字典
        output_obj = getattr(task, 'output', None)
        result = {
            "status_code": self._safe_get(task, 'status_code'),
            "request_id": self._safe_get(task, 'request_id'),
            "code": self._safe_get(task, 'code'),
            "message": self._safe_get(task, 'message'),
            "output": {
                "task_id": self._safe_get(output_obj, 'task_id'),
                "task_status": self._safe_get(output_obj, 'task_status'),
                "code": self._safe_get(output_obj, 'code'),
                "message": self._safe_get(output_obj, 'message')
            }
        }
        
        if hasattr(task, 'output') and hasattr(task.output, 'results'):
            try:
                result["output"]["results"] = [dict(r) for r in task.output.results]
            except:
                pass
        
        if task.status_code == 200:
            return result
        else:
            raise Exception(f"查询失败: {result['code']} - {result['message']}")

    def wait_for_completion(self, task_id, interval=3):
        """
        轮询直到任务完成
        """
        print(f"开始轮询任务状态 (Task ID: {task_id})...")
        while True:
            data = self.get_task_status(task_id)
            status = data["output"]["task_status"]
            
            if status == "SUCCEEDED":
                return data
            elif status == "FAILED":
                raise Exception(f"任务识别失败: {data['output']['code']} - {data['output']['message']}")
            elif status in ["PENDING", "RUNNING"]:
                time.sleep(interval)
            else:
                return data
