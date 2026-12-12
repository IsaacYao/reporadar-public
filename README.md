# RepoRadar · GitHub 中文榜单

每天自动抓取 GitHub 热门仓库，用大模型生成**中文简介、分类和五维标签**，过滤掉泛泛的大模型套壳项目，生成一个可筛选、可搜索的本地网页榜单，并导出 Excel 清单。

- **纯 Python 标准库**，不需要安装第三方包
- **收录门槛**：星数 ≥ 1000；近 30 天新建的项目 ≥ 200 星（可在 `config.json` 调整，所有来源一律按门槛，无例外）
- **五维标签**：领域（两层）、形态、平台、技术栈、AI 相关度
- **自建标签**：在网页上输入一个主题，自动用向量检索 + 大模型把相关仓库归进去
- **趋势**：按 1/7/30 天看涨星最快的项目（需要连续多天运行积累数据）

## 准备

1. Python 3.10+
2. [GitHub CLI](https://cli.github.com/) 并登录：`gh auth login`（用来取 API token，提高请求额度）
3. [Ollama](https://ollama.com/)，拉取两个模型：
   ```bash
   ollama pull nomic-embed-text   # 向量（自建标签检索），必需
   ollama pull qwen2.5:14b        # 打标签（默认用本地模型）
   ```

## 运行

```bash
python3 radar.py daily          # 抓取 + 打标签 + 生成网页（首次较久）
python3 server.py --port 8765   # 打开 http://localhost:8765
```

Windows 上可直接双击：`run.bat`（每日更新）、`web.bat`（网页）、`设置自动运行.bat`（每天 09:00 自动更新 + 开机启动网页）。
Mac/Linux 可用 `run.sh` 配合 cron 定时运行。

## 用在线大模型打标签

本地 14B 模型每个仓库约 20 秒，首次几万个仓库会很慢。任何 **OpenAI 兼容接口**都可以替代：把 `config.json` 里 `llm_remote_example` 的内容复制到 `llm`，填好 `base_url` 和 `model`，在同目录新建 `.env` 写入：

```
OPENAI_API_KEY=你的key
```

## 配置（config.json）

| 字段 | 说明 |
|---|---|
| `min_stars` | 收录门槛（默认 1000） |
| `new_days` / `new_min_stars` | "新项目"的天数和星数门槛（默认 30 天、200 星） |
| `watch_topics` / `watch_keywords` | 额外关注的 GitHub topic / 搜索词；同样受 `min_stars` 约束 |
| `llm` | 打标签用的模型（OpenAI 兼容接口） |
| `daily_tag_minutes` | 每天打标签的时间上限（分钟） |

## 文件

| 文件 | 作用 |
|---|---|
| `radar.py` | 主程序：抓取、打标签、生成网页和 Excel |
| `facets.py` | 五维标签规则 |
| `custom.py` | 自建标签的自动归类 |
| `server.py` | 本地网页服务 |
| `template.html` | 网页模板 |

数据都存在本地 `radar.db`（SQLite），不会上传到任何地方。

## 许可证

[MIT](LICENSE)：可自由使用、修改、分发和商用，保留版权声明即可。
