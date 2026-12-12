"""五维分面标签：A 领域(两层) / B 形态 / C 平台 / D 技术栈 / E AI相关度。

规则来源优先级：GitHub topics 映射 > 名称+描述关键词 > 主语言(D) > 本地模型兜底(A/B)。
标签名在各维度内唯一，A 只写子领域名，自动挂到所属大领域。
"""
import re

A_TREE = {
    "传统文化与命理": ["八字", "紫微斗数", "周易/六爻", "奇门遁甲", "梅花易数", "风水", "择日", "相术", "历法/农历干支",
                 "综合命理", "国学/古籍", "中医"],
    "人工智能": ["大模型应用", "AI Agent", "AI编程", "RAG/知识库", "提示词/技能", "模型推理部署", "模型训练/深度学习",
             "计算机视觉", "语音识别/合成", "AI绘画/视频", "机器学习", "自然语言处理"],
    "软件开发": ["前端/UI", "后端/Web框架", "移动开发", "桌面开发", "编程语言/编译器", "编辑器/IDE", "Git/代码托管",
             "测试", "网络库/API", "游戏开发", "算法/数据结构", "开发辅助工具"],
    "数据": ["数据库", "数据分析", "数据可视化", "大数据/消息队列", "爬虫/抓取", "搜索引擎"],
    "运维与基础设施": ["容器/K8s", "云原生/Serverless", "监控/日志", "CI/CD", "自托管服务", "Web服务器/网关"],
    "网络": ["代理/翻墙", "VPN/组网", "内网穿透/P2P", "DNS/HTTP"],
    "安全": ["渗透测试", "OSINT情报", "逆向工程", "加密/隐私", "安全防护"],
    "系统与终端": ["操作系统/内核", "终端/Shell", "系统工具/优化", "虚拟化/模拟器", "包管理", "桌面美化/主题"],
    "多媒体": ["视频播放/直播", "视频下载", "音视频处理", "音乐/音频", "图像处理", "3D/图形渲染", "字体/图标"],
    "办公效率": ["笔记/知识管理", "文档/PDF", "自动化/工作流", "Markdown/写作", "日历/时间", "浏览器",
             "通讯/社交", "翻译", "阅读/RSS", "邮件", "演示/幻灯片"],
    "学习资源": ["教程/课程", "面试", "书籍", "资源清单", "系统设计/架构", "速查表"],
    "硬件与物联网": ["嵌入式/单片机", "智能家居", "树莓派"],
    "金融与区块链": ["区块链/加密货币", "量化/金融"],
    "游戏娱乐": ["游戏", "游戏模拟器"],
}
A_PARENT = {sub: top for top, subs in A_TREE.items() for sub in subs}
B_TAGS = ["完整应用", "命令行工具", "库/SDK/引擎", "框架", "API/后端服务", "插件/扩展/技能", "数据集/基准",
          "教程/书籍", "资源清单", "模板/配置/脚本", "模型/权重"]
C_TAGS = ["Windows", "macOS", "Linux", "安卓", "iOS", "网页", "浏览器扩展", "命令行", "自托管/Docker", "跨平台", "嵌入式设备"]
E_TAGS = {2: "大模型核心", 1: "带AI功能/传统AI", 0: "与AI无关"}

# E 维度：这些 A 子领域本身就是 AI
AI_CORE_SUBS = {"大模型应用", "AI Agent", "AI编程", "RAG/知识库", "提示词/技能", "模型推理部署", "AI绘画/视频"}
AI_ANY_SUBS = AI_CORE_SUBS | {"模型训练/深度学习", "计算机视觉", "语音识别/合成", "机器学习", "自然语言处理"}

# topic -> 标签（| 分隔；AI2 = 大模型信号）。语言类 topic 不映射，D 维度取主语言。
TOPIC_RULES = """
ai: AI2
llm llms large-language-models language-model gpt gpt-4 chatgpt openai anthropic claude gemini gemeni grok qwen deepseek llama ollama genai generative-ai: 大模型应用 | AI2
chatbot chat: 大模型应用 | AI2
ai-agents ai-agent agent agents agentic-ai multi-agent autonomous-agents computer-use harness deepseek-harness hermes openclaw context-engineering: AI Agent | AI2
claude-code codex cursor copilot github-copilot microsoft-copilot opencode coding-agents coding-agent ai-coding vibe-coding: AI编程 | AI2
claude-code-plugin: AI编程 | 插件/扩展/技能 | AI2
agent-skills agent-skill skills skill claude-skills claude-skill prompts prompt prompt-engineering: 提示词/技能 | 插件/扩展/技能 | AI2
mcp mcp-server model-context-protocol: AI Agent | 插件/扩展/技能 | AI2
rag retrieval-augmented-generation vector-database knowledge-graph: RAG/知识库 | AI2
inference onnx vllm llmops mlops cuda: 模型推理部署 | AI2
function-calling ai-sdk ai-tools: 大模型应用 | 库/SDK/引擎 | AI2
multimodal: 大模型应用 | AI2
langchain: AI Agent | 框架 | AI2
transformer transformers: 模型训练/深度学习 | AI2
image-generation video-generation ai-video: AI绘画/视频 | AI2
machine-learning ml scikit-learn reinforcement-learning: 机器学习
deep-learning deeplearning pytorch tensorflow neural-network neural-networks deep-neural-networks: 模型训练/深度学习
computer-vision object-detection image-classification ocr: 计算机视觉
nlp natural-language-processing: 自然语言处理
tts text-to-speech speech-to-text speech-recognition: 语音识别/合成
artificial-intelligence: AI2
bazi four-pillars: 八字
ziwei ziwei-doushu: 紫微斗数
iching i-ching yijing liuyao: 周易/六爻
fengshui: 风水
lunar-calendar lunar chinese-calendar: 历法/农历干支
calendar: 日历/时间
divination fortune-telling astrology chinese-astrology chinese-metaphysics: 综合命理
react reactjs vue vuejs vue3 svelte solidjs angular frontend front-end css html html5 tailwindcss ui ui-components components design-system design-systems material-design bootstrap shadcn-ui animation redux webpack vite ssr pwa accessibility nextjs: 前端/UI
backend web-framework spring spring-boot spring-cloud django fastapi laravel microservices microservice graphql rest rest-api grpc orm: 后端/Web框架
android ios mobile react-native flutter swiftui jetpack-compose kotlin swift: 移动开发
desktop desktop-app electron tauri qt gui windows-app: 桌面开发 | 完整应用
compiler programming-language language wasm webassembly: 编程语言/编译器
editor ide vim neovim vscode: 编辑器/IDE
git github: Git/代码托管
testing playwright static-analysis linter: 测试
http http-client websocket websockets websockets webrtc api sdk: 网络库/API
gamedev game-development game-engine: 游戏开发
algorithms algorithm data-structures leetcode: 算法/数据结构
developer-tools devtools: 开发辅助工具
database sql postgresql postgres mysql sqlite redis mongodb nosql elasticsearch distributed-database cache: 数据库
data-science data-analysis pandas numpy analytics jupyter-notebook: 数据分析
data-visualization visualization charts chart dashboard: 数据可视化
big-data kafka: 大数据/消息队列
crawler web-scraping: 爬虫/抓取
search search-engine: 搜索引擎
docker containers kubernetes k8s docker-compose: 容器/K8s
cloud-native cncf serverless cloud aws azure: 云原生/Serverless
monitoring observability metrics logging prometheus: 监控/日志
devops: CI/CD
self-hosted: 自托管服务 | 自托管/Docker
nginx reverse-proxy: Web服务器/网关
proxy shadowsocks v2ray trojan clash vmess vless gfw: 代理/翻墙
vpn: VPN/组网
p2p: 内网穿透/P2P
dns tls: DNS/HTTP
pentesting penetration-testing hacking security-tools: 渗透测试
osint: OSINT情报
reverse-engineering: 逆向工程
privacy encryption cryptography: 加密/隐私
security cybersecurity: 安全防护
operating-system: 操作系统/内核
terminal shell bash zsh fish powershell tui: 终端/Shell
debloat windows-10 windows-11 utility system: 系统工具/优化
emulator emulation virtualization: 虚拟化/模拟器
package-manager homebrew: 包管理
theme: 桌面美化/主题
video iptv ip-tv iptv-player iptv-channels iptv-m3u8 m3u android-tv plex: 视频播放/直播
downloader youtube: 视频下载
ffmpeg video-editing gif: 音视频处理
audio music music-player: 音乐/音频
image image-processing: 图像处理
3d graphics webgl opengl vulkan metal threejs blender canvas webgpu: 3D/图形渲染
font icons svg: 字体/图标
markdown: Markdown/写作
obsidian knowledge-base wiki: 笔记/知识管理
pdf documentation: 文档/PDF
automation workflow workflows workflow-automation low-code no-code: 自动化/工作流
browser chromium: 浏览器
chrome-extension browser-extension: 浏览器 | 插件/扩展/技能 | 浏览器扩展
wechat messaging bot email: 通讯/社交
translation: 翻译
rss: 阅读/RSS
presentation slides: 演示/幻灯片
productivity: 自动化/工作流
tutorial learning education guide programming computer-science roadmap: 教程/课程
interview interview-questions interview-preparation: 面试
book: 书籍
awesome awesome-list awesome-lists list resources: 资源清单
system-design architecture distributed-systems design-patterns best-practices: 系统设计/架构
cheatsheet: 速查表
embedded esp32 iot: 嵌入式/单片机
raspberry-pi: 树莓派
blockchain ethereum crypto: 区块链/加密货币
finance quant quantitative-finance: 量化/金融
game: 游戏
cli command-line command-line-tool: 命令行工具 | 命令行
library: 库/SDK/引擎
framework: 框架
dataset: 数据集/基准
scripts: 模板/配置/脚本
windows windows-10 windows-11: Windows
macos mac apple-silicon xcode: macOS
linux: Linux
cross-platform: 跨平台
web: 网页
"""

# 名称+描述关键词 -> 标签（topic 不足时补充）。大小写不敏感。
KEYWORD_RULES = [
    (r"八字|四柱|bazi|four pillars", "八字"),
    (r"紫微|ziwei|zi wei", "紫微斗数"),
    (r"六爻|周易|易经|i[- ]?ching|yijing|liuyao|卦", "周易/六爻"),
    (r"奇门|qimen", "奇门遁甲"),
    (r"梅花易数|meihua", "梅花易数"),
    (r"风水|feng ?shui", "风水"),
    (r"择日|黄历|黄道吉日", "择日"),
    (r"面相|手相|相术|physiognomy|palmistry", "相术"),
    (r"农历|阴历|干支|节气|lunar|chinese calendar", "历法/农历干支"),
    (r"命理|算命|占卜|占星|塔罗|divination|fortune|astrolog|tarot|horoscope", "综合命理"),
    (r"古籍|诗词|国学|古诗|唐诗|宋词", "国学/古籍"),
    (r"中医|针灸|本草", "中医"),
    (r"\bLLMs?\b|\bGPT|ChatGPT|large language|大模型|Claude|Gemini|DeepSeek|Ollama|Qwen|给\s?AI|AI\s?(助手|对话|问答|解读|教练)", "大模型应用|AI2"),
    (r"\bagents?\b.*\b(AI|LLM)|\b(AI|LLM)\b.*\bagents?\b|智能体|agentic", "AI Agent|AI2"),
    (r"coding (agent|assistant)|AI cod|Claude Code|Copilot|Codex|Cursor", "AI编程|AI2"),
    (r"\bskills?\b.*(Claude|agent)|CLAUDE\.md|AGENTS\.md|prompts?\b|提示词|技能包", "提示词/技能|插件/扩展/技能|AI2"),
    (r"\bMCP\b|model context protocol", "AI Agent|插件/扩展/技能|AI2"),
    (r"\bRAG\b|retrieval.augmented|knowledge base|知识库", "RAG/知识库"),
    (r"text.to.speech|\bTTS\b|speech.to.text|\bASR\b|whisper|voice clon|语音", "语音识别/合成"),
    (r"stable diffusion|text.to.image|image generation|video generation|文生图|文生视频|AI绘画", "AI绘画/视频|AI2"),
    (r"\bOCR\b|object detection|computer vision|\bYOLO", "计算机视觉"),
    (r"machine learning|机器学习", "机器学习"),
    (r"deep learning|neural network|深度学习|神经网络|\bLSTM\b|\bCNN\b|人工智能", "模型训练/深度学习"),
    (r"youtube-dl|video download|downloader|下载器|下载工具", "视频下载"),
    (r"IPTV|video player|media player|播放器|直播|streaming (app|server|media)", "视频播放/直播"),
    (r"ffmpeg|video edit|transcod|剪辑|字幕|subtitle", "音视频处理"),
    (r"\bmusic\b|audio|音乐|podcast", "音乐/音频"),
    (r"\bimage\b|photo|图片|截图|screenshot", "图像处理"),
    (r"\b3D\b|render|shader|WebGL|OpenGL|Vulkan|graphics", "3D/图形渲染"),
    (r"\bfonts?\b|icons?\b|字体|图标", "字体/图标"),
    (r"\bnotes?\b|note.taking|笔记|knowledge management|second brain|wiki", "笔记/知识管理"),
    (r"\bPDF\b|documentation|docs site|文档", "文档/PDF"),
    (r"workflow|automation|自动化|RPA", "自动化/工作流"),
    (r"markdown|写作|blog", "Markdown/写作"),
    (r"\bbrowser\b|浏览器", "浏览器"),
    (r"chrome extension|browser extension|firefox add-?on|浏览器插件|浏览器扩展", "浏览器|插件/扩展/技能|浏览器扩展"),
    (r"wechat|微信|telegram|discord|slack|\bchat app|messag", "通讯/社交"),
    (r"translat|翻译", "翻译"),
    (r"\bRSS\b|reader|阅读", "阅读/RSS"),
    (r"\bemail|mail client|邮件", "邮件"),
    (r"slides|presentation|幻灯片|PPT", "演示/幻灯片"),
    (r"proxy|shadowsocks|v2ray|xray|clash|trojan|翻墙|科学上网|代理", "代理/翻墙"),
    (r"\bVPN\b|wireguard|tailscale|mesh network|组网", "VPN/组网"),
    (r"tunnel|内网穿透|\bp2p\b|peer.to.peer", "内网穿透/P2P"),
    (r"\bDNS\b|\bHTTPS?\b client|\bTLS\b", "DNS/HTTP"),
    (r"pentest|penetration|exploit|vulnerab|渗透|漏洞|\bCTF\b|red team", "渗透测试"),
    (r"\bOSINT\b|reconnaissance", "OSINT情报"),
    (r"reverse engineer|decompil|disassembl|逆向", "逆向工程"),
    (r"privacy|encrypt|password manager|加密|隐私", "加密/隐私"),
    (r"security|firewall|malware|antivirus|安全", "安全防护"),
    (r"kernel|operating system|\bOS\b|操作系统", "操作系统/内核"),
    (r"terminal|\bshell\b|zsh|\bbash\b|终端|命令行提示", "终端/Shell"),
    (r"debloat|optimi[sz]e windows|system (tool|utility|monitor)|cleaner|系统优化|激活", "系统工具/优化"),
    (r"emulat|virtual machine|\bVM\b|模拟器|虚拟机", "虚拟化/模拟器"),
    (r"package manager|包管理", "包管理"),
    (r"dotfiles|theme|主题|美化|wallpaper|壁纸", "桌面美化/主题"),
    (r"database|\bSQL\b|key.value store|数据库", "数据库"),
    (r"data analys|data science|dataframe|数据分析", "数据分析"),
    # 单个 chart 太宽：命理里的 chart 是命盘
    (r"\bcharts? (library|component|lib)|charting|visuali[sz]|dashboard|可视化|图表", "数据可视化"),
    (r"message queue|stream processing|big data|kafka|大数据", "大数据/消息队列"),
    (r"scrap|crawl|spider|爬虫", "爬虫/抓取"),
    (r"search engine|full.text search|搜索引擎", "搜索引擎"),
    (r"kubernetes|\bk8s\b|docker|container|容器", "容器/K8s"),
    (r"serverless|cloud.native|\bAWS\b|\bGCP\b|azure", "云原生/Serverless"),
    (r"monitor|observability|logging|metrics|tracing|监控|日志", "监控/日志"),
    (r"\bCI\b|CI/CD|continuous (integration|delivery)|deploy", "CI/CD"),
    (r"self.host|自托管|自建|homelab", "自托管服务|自托管/Docker"),
    (r"web server|reverse proxy|API gateway|load balanc|网关", "Web服务器/网关"),
    (r"\bReact\b|\bVue\b|Svelte|Angular|frontend|front-end|\bCSS\b|UI (library|kit|component)|组件库|前端", "前端/UI"),
    (r"backend|web framework|REST API|GraphQL|microservice|后端|ORM\b", "后端/Web框架"),
    (r"\bAndroid\b|\biOS\b|mobile app|Flutter|React Native|移动端|安卓", "移动开发"),
    (r"desktop app|Electron|Tauri|桌面", "桌面开发"),
    (r"compiler|interpreter|programming language|编译器|编程语言", "编程语言/编译器"),
    (r"\beditor\b|\bIDE\b|vim|neovim|vscode|emacs|编辑器", "编辑器/IDE"),
    (r"\bgit\b|github|gitlab", "Git/代码托管"),
    (r"testing|test framework|\blint|测试", "测试"),
    (r"HTTP client|websocket|RPC|networking library", "网络库/API"),
    (r"game engine|gamedev|游戏引擎", "游戏开发"),
    (r"algorithm|data structure|leetcode|算法", "算法/数据结构"),
    (r"tutorial|course|learn|教程|课程|学习", "教程/课程"),
    (r"interview|面试|八股", "面试"),
    (r"\bbooks?\b|ebook|书籍|电子书", "书籍"),
    (r"awesome|curated list|collection of|资源|合集|大全", "资源清单"),
    (r"system design|architecture|design pattern|架构", "系统设计/架构"),
    (r"cheat ?sheet|速查", "速查表"),
    (r"embedded|microcontroller|ESP32|Arduino|firmware|STM32|嵌入式|单片机", "嵌入式/单片机"),
    (r"home assistant|smart home|智能家居", "智能家居"),
    (r"raspberry", "树莓派"),
    (r"blockchain|ethereum|bitcoin|crypto(currency)?|web3|solidity|区块链", "区块链/加密货币"),
    (r"trading|quant|stock|量化|股票|finance", "量化/金融"),
    (r"\bgames?\b|游戏", "游戏"),
    (r"\bCLI\b|command.line|命令行", "命令行工具|命令行"),
    (r"\blibrary\b|\bSDK\b|\bengine\b|库", "库/SDK/引擎"),
    (r"\bframework\b|框架", "框架"),
    (r"\bAPI\b (server|service)|backend service|\bserver\b", "API/后端服务"),
    (r"\bplugin\b|extension|add-?on|插件|扩展", "插件/扩展/技能"),
    (r"dataset|benchmark|数据集|评测", "数据集/基准"),
    (r"template|boilerplate|starter|dotfiles|config|模板|脚本", "模板/配置/脚本"),
    (r"model weights|pretrained model|checkpoint|模型权重", "模型/权重"),
    (r"\bapp\b|application|应用|客户端|client", "完整应用"),
    (r"\bWindows\b", "Windows"),
    (r"macOS|\bmac\b|Apple Silicon", "macOS"),
    (r"\bLinux\b", "Linux"),
    (r"\bAndroid\b|安卓", "安卓"),
    (r"\biOS\b|iPhone|iPad", "iOS"),
    (r"web app|web-based|in (your|the) browser|website|网页|在线", "网页"),
    (r"cross.platform|跨平台", "跨平台"),
]

LANG_MAP = {"JavaScript": "JS/TS", "TypeScript": "JS/TS", "Vue": "JS/TS", "Svelte": "JS/TS",
            "C": "C/C++", "C++": "C/C++", "Objective-C": "Swift/ObjC", "Swift": "Swift/ObjC",
            "Jupyter Notebook": "Python", "Shell": "Shell", "PowerShell": "Shell", "HTML": "HTML/CSS", "CSS": "HTML/CSS",
            "SCSS": "HTML/CSS", "MDX": "文档(无代码)", "TeX": "文档(无代码)", "Dockerfile": "Shell", "Makefile": "Shell",
            "Batchfile": "Shell", "Vim Script": "Vim/Lua", "Lua": "Vim/Lua", "Emacs Lisp": "Lisp"}


def _parse_topic_rules():
    out = {}
    for line in TOPIC_RULES.strip().splitlines():
        keys, _, tags = line.partition(":")
        tags = [t.strip() for t in tags.split("|") if t.strip()]
        for k in keys.split():
            out.setdefault(k, [])
            out[k] += [t for t in tags if t not in out[k]]
    return out


TOPIC_MAP = _parse_topic_rules()
KEYWORD_RE = [(re.compile(p, re.I), [t.strip() for t in tags.split("|")]) for p, tags in KEYWORD_RULES]


def classify(tag):
    if tag == "AI2":
        return "E", None
    if tag in A_PARENT:
        return "A", A_PARENT[tag]
    if tag in B_TAGS:
        return "B", None
    if tag in C_TAGS:
        return "C", None
    raise ValueError(f"未知标签 {tag!r}")


def head_text(name, desc):
    """项目名 + 描述第一句：这里命中的领域才算主业。
    截断按字数算会坑英文(50字符只有七八个词)，所以中文 60 字、英文 160 字符。"""
    lead = re.split(r"[。！？!?]|\s[—–-]\s|\.\s", desc or "", maxsplit=1)[0]
    lead = lead[:60] if re.search(r"[\u4e00-\u9fff]", lead) else lead[:160]
    return f"{name.split('/')[-1].replace('-', ' ').replace('_', ' ')} {lead}".lower()


def main_a_tags(name, desc, a_tags):
    """在项目名或描述第一句里命中的 A 标签 = 主领域；只在 topics 或描述后半段出现的 = 次要。
    一个都没命中时全部算主领域（没有更好的依据）。"""
    head = head_text(name, desc)
    strong = set()
    for t in a_tags:
        if any(t in tags and rx.search(head) for rx, tags in KEYWORD_RE):
            strong.add(t)
        elif any(t in tags and k.replace("-", " ") in head for k, tags in TOPIC_MAP.items() if len(k) >= 4):
            strong.add(t)
    return strong or set(a_tags)


def tag_repo(name, desc, topics, language):
    """返回 ({(facet, tag): src}, 次要A标签集合)；E 维度最后按 A 结果推导。"""
    got = {}
    llm_hits = other_hits = 0

    def add(tags, src):
        nonlocal llm_hits, other_hits
        if "AI2" in tags:
            llm_hits += 1
        elif any(A_PARENT.get(t) not in (None, "人工智能") for t in tags):
            other_hits += 1
        for t in tags:
            facet, _ = classify(t)
            if facet != "E":
                got.setdefault((facet, t), src)

    for t in topics:
        add(TOPIC_MAP.get(t, []), "topic")
    text = f"{name.split('/')[-1].replace('-', ' ')} {desc or ''}"
    have = {f for f, _ in got}
    for rx, tags in KEYWORD_RE:
        if rx.search(text):
            # 已有 topic 给出的 A/B 时，关键词只补平台和命理等强信号，避免描述里随口一提就乱打
            strong = any(A_PARENT.get(t) == "传统文化与命理" or t in C_TAGS or t == "AI2" for t in tags)
            if strong or not ({"A", "B"} & have):
                add(tags, "kw")
    if language:
        got[("D", LANG_MAP.get(language, language))] = "lang"
    subs = {t for f, t in got if f == "A"}
    main = main_a_tags(name, desc, subs)
    if not any(f == "B" for f, _ in got):
        # 由领域推形态
        if "资源清单" in main:
            got[("B", "资源清单")] = "derive"
        elif main & {"教程/课程", "面试", "书籍", "速查表", "系统设计/架构"}:
            got[("B", "教程/书籍")] = "derive"
        elif "提示词/技能" in main:
            got[("B", "插件/扩展/技能")] = "derive"
        elif not language or language in ("Markdown", "MDX", "TeX"):
            got[("B", "资源清单" if re.search(r"awesome|list|合集|大全", text, re.I) else "教程/书籍")] = "derive"
    if llm_hits:
        # 大模型信号多于其他领域信号 = 核心就是大模型；否则是主业别的、附带 AI
        e = 2 if llm_hits >= other_hits else 1
    elif subs & AI_ANY_SUBS:
        e = 1  # 传统机器学习/视觉/语音，不算大模型
    else:
        e = 0
    got[("E", E_TAGS[e])] = "rule"
    return got, subs - main
