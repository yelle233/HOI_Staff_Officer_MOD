"""Fixed provider catalogue. Models are editable examples, not guarantees."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Preset:
    label: str
    endpoint: str
    models: tuple[str, ...]
    hint: str
    console_url: str = ""
    guide_steps: str = ""


PRESETS = {
    "deepseek": Preset(
        "DeepSeek",
        "https://api.deepseek.com/v1",
        ("deepseek-flash", "deepseek-v4-pro"),
        "使用开放平台 API 密钥",
        "https://platform.deepseek.com/api_keys",
        "1. 注册并登录 DeepSeek 开放平台，完成实名与少量余额充值（通常几元够用很久）。\n"
        "2. 进入左侧「API keys」→ 点击「创建 API key」→ 立即复制保存 sk- 开头的密钥。\n"
        "3. 粘回随军参谋「API 密钥」框，先点「测试连接」，再点「保存并启用」。",
    ),
    "qwen": Preset(
        "通义千问",
        "https://dashscope.aliyuncs.com/compatible-mode/v1",
        ("qwen-plus", "qwen3.6-flash"),
        "百炼北京地域，其他地域请修改地址",
        "https://bailian.console.aliyun.com/?apiKey=1",
        "1. 打开阿里云百炼控制台并登录，新用户通常有免费额度。\n"
        "2. 点击「API-KEY 管理」→「创建我的 API-KEY」并复制。\n"
        "3. 默认地址对应北京地域；若开通其他地域，在高级选项修改服务地址。",
    ),
    "kimi": Preset(
        "Kimi",
        "https://api.moonshot.cn/v1",
        ("kimi-k3.1-pro", "kimi-k3"),
        "使用 Kimi 开放平台密钥",
        "https://platform.moonshot.cn/console/api-keys",
        "1. 登录 Moonshot/Kimi 开放平台（不是网页版聊天会员）。\n"
        "2. 在「API Key 管理」新建密钥并复制，密钥只显示一次。\n"
        "3. 确认账户有可用额度后，粘贴测试并保存。",
    ),
    "ark": Preset(
        "火山方舟 · 豆包",
        "https://ark.cn-beijing.volces.com/api/v3",
        ("doubao-seed-2-2-turbo-261215",),
        "输入已开通的模型 ID 或 ep- 接入点 ID",
        "https://console.volcengine.com/ark/region:ark+cn-beijing/apiKey",
        "1. 登录火山方舟控制台，先在「模型广场/开通管理」开通豆包模型。\n"
        "2. 在「API Key 管理」创建并复制密钥。\n"
        "3. 「模型 ID」填控制台已开通的模型 ID 或 ep- 开头的推理接入点 ID。",
    ),
    "glm": Preset(
        "智谱 GLM",
        "https://open.bigmodel.cn/api/paas/v4",
        ("glm-5.3-flash", "glm-5.3-flashx"),
        "使用智谱开放平台通用接口",
        "https://open.bigmodel.cn/usercenter/apikeys",
        "1. 注册登录智谱开放平台，进入「API 密钥」页面。\n"
        "2. 添加新的 API Key 并复制保存（flash 系列通常有免费/低价额度）。\n"
        "3. 粘回随军参谋并点「测试连接」。",
    ),
    "hunyuan": Preset(
        "腾讯混元 · TokenHub",
        "https://tokenhub.tencentmaas.com/v1",
        ("hy4-flash", "hy4", "hy3"),
        "使用广州地域 TokenHub API 密钥",
        "https://console.cloud.tencent.com/hunyuan/api-key",
        "1. 登录腾讯云混元/TokenHub 控制台并开通对应服务。\n"
        "2. 在「API 密钥管理」新建广州地域 API 密钥。\n"
        "3. 粘贴密钥并测试连接，注意区分腾讯云主账号 SecretKey。",
    ),
    "siliconflow": Preset(
        "硅基流动",
        "https://api.siliconflow.cn/v1",
        ("deepseek-ai/DeepSeek-V4-Flash",),
        "使用模型广场中的完整模型 ID",
        "https://cloud.siliconflow.cn/account/ak",
        "1. 登录硅基流动（SiliconCloud），在左侧「API 密钥」新建并复制密钥。\n"
        "2. 打开「模型广场」复制完整模型 ID（含厂商前缀，如 deepseek-ai/...）。\n"
        "3. 填好模型 ID 与密钥，点「测试连接」确认。",
    ),
    "openai": Preset(
        "OpenAI",
        "https://api.openai.com/v1",
        ("gpt-5.4-mini",),
        "使用 OpenAI API 密钥，不是 ChatGPT 订阅",
        "https://platform.openai.com/api-keys",
        "1. 注意：ChatGPT Plus 订阅不包含 API 额度，需在 OpenAI Platform 单独绑卡充值。\n"
        "2. 进入 API keys → Create new secret key 复制密钥。\n"
        "3. 国内网络若连接超时，请确认代理环境或改用国内预设厂商。",
    ),
    "gemini": Preset(
        "Google Gemini",
        "https://generativelanguage.googleapis.com/v1beta/openai",
        ("gemini-3.6-flash", "gemini-3.5-flash-lite"),
        "使用 Gemini API 密钥",
        "https://aistudio.google.com/app/apikey",
        "1. 打开 Google AI Studio，登录 Google 账号。\n"
        "2. 点击「Create API key」生成密钥并复制。\n"
        "3. 注意网络连通性与地区限制，测试通过后保存。",
    ),
    "openrouter": Preset(
        "OpenRouter",
        "https://openrouter.ai/api/v1",
        ("openai/gpt-5.4-mini",),
        "填写厂商/模型 ID，可能由第三方托管",
        "https://openrouter.ai/keys",
        "1. 登录 OpenRouter → Keys → Create Key 创建并复制密钥。\n"
        "2. 模型 ID 必须带厂商前缀（如 openai/gpt-5.4-mini）。\n"
        "3. 部分模型由第三方托管，请留意费用与隐私条款。",
    ),
    "ollama": Preset(
        "Ollama · 本机",
        "http://127.0.0.1:11434/v1",
        (),
        "先启动 Ollama，填写 ollama list 中的名称",
        "https://ollama.com/download",
        "1. 本机免费离线方案，无需 API 密钥（留空即可）。\n"
        "2. 安装并启动 Ollama 后，在终端运行 `ollama pull qwen2.5:7b` 等模型。\n"
        "3. 用 `ollama list` 查看准确模型名填入「模型 ID」。注意地址使用 127.0.0.1 而非 localhost。",
    ),
    "lmstudio": Preset(
        "LM Studio · 本机",
        "http://127.0.0.1:1234/v1",
        (),
        "先开启本地服务器，填写已加载模型的 ID",
        "https://lmstudio.ai/",
        "1. 本机免费离线方案，无需 API 密钥（留空即可）。\n"
        "2. 在 LM Studio 加载模型后，切到「Developer / Local Server」点 Start Server。\n"
        "3. 将界面显示的模型 ID 填入「模型 ID」。地址请保持 http://127.0.0.1:1234/v1。",
    ),
    "custom": Preset(
        "自定义 · OpenAI 兼容",
        "",
        (),
        "填写服务地址和支持 Chat Completions 的模型 ID",
        "",
        "1. 在服务商控制台获取 OpenAI 兼容接口 Base URL（通常以 /v1 结尾）。\n"
        "2. 远端服务必须使用 HTTPS；本机服务仅接受 http://127.0.0.1 或 http://[::1]。\n"
        "3. 填好服务地址、模型 ID 与密钥，先点「测试连接」再点「保存并启用」。",
    ),
}


def guide_text(provider_id: str) -> str:
    """Return a concise, beginner-friendly API key application guide for the provider."""
    preset = PRESETS.get(provider_id) or PRESETS["custom"]
    lines = [f"【{preset.label} · 密钥获取引导】"]
    if preset.guide_steps:
        lines.append(preset.guide_steps)
    if preset.console_url:
        lines.append(f"官方入口：{preset.console_url}")
    lines.append("费用提示：「测试连接」仅发送一条 Reply OK，可能产生极少量费用；不想花钱可直接使用本机离线规则或 Ollama。")
    return "\n".join(lines)


def provider_for(endpoint):
    """Callers pass an already normalized endpoint, so the comparison is exact."""
    return next((name for name, preset in PRESETS.items() if preset.endpoint == endpoint), "custom")
