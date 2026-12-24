"""Fixed provider catalogue. Models are editable examples, not guarantees."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Preset:
    label: str
    endpoint: str
    models: tuple[str, ...]
    hint: str


PRESETS = {
    "deepseek": Preset("DeepSeek", "https://api.deepseek.com/v1", ("deepseek-flash", "deepseek-v4-pro"), "使用开放平台 API 密钥"),
    "qwen": Preset("通义千问", "https://dashscope.aliyuncs.com/compatible-mode/v1", ("qwen-plus", "qwen3.6-flash"), "百炼北京地域，其他地域请修改地址"),
    "kimi": Preset("Kimi", "https://api.moonshot.cn/v1", ("kimi-k3.1-pro", "kimi-k3"), "使用 Kimi 开放平台密钥"),
    "ark": Preset("火山方舟 · 豆包", "https://ark.cn-beijing.volces.com/api/v3", ("doubao-seed-2-2-turbo-261215",), "输入已开通的模型 ID 或 ep- 接入点 ID"),
    "glm": Preset("智谱 GLM", "https://open.bigmodel.cn/api/paas/v4", ("glm-5.3-flash", "glm-5.3-flashx"), "使用智谱开放平台通用接口"),
    "hunyuan": Preset("腾讯混元 · TokenHub", "https://tokenhub.tencentmaas.com/v1", ("hy4-flash", "hy4", "hy3"), "使用广州地域 TokenHub API 密钥"),
    "siliconflow": Preset("硅基流动", "https://api.siliconflow.cn/v1", ("deepseek-ai/DeepSeek-V4-Flash",), "使用模型广场中的完整模型 ID"),
    "openai": Preset("OpenAI", "https://api.openai.com/v1", ("gpt-5.4-mini",), "使用 OpenAI API 密钥，不是 ChatGPT 订阅"),
    "gemini": Preset("Google Gemini", "https://generativelanguage.googleapis.com/v1beta/openai", ("gemini-3.6-flash", "gemini-3.5-flash-lite"), "使用 Gemini API 密钥"),
    "openrouter": Preset("OpenRouter", "https://openrouter.ai/api/v1", ("openai/gpt-5.4-mini",), "填写厂商/模型 ID，可能由第三方托管"),
    "ollama": Preset("Ollama · 本机", "http://127.0.0.1:11434/v1", (), "先启动 Ollama，填写 ollama list 中的名称"),
    "lmstudio": Preset("LM Studio · 本机", "http://127.0.0.1:1234/v1", (), "先开启本地服务器，填写已加载模型的 ID"),
    "custom": Preset("自定义 · OpenAI 兼容", "", (), "填写服务地址和支持 Chat Completions 的模型 ID"),
}


def provider_for(endpoint):
    """Callers pass an already normalized endpoint, so the comparison is exact."""
    return next((name for name, preset in PRESETS.items() if preset.endpoint == endpoint), "custom")
