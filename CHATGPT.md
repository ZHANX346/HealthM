# 用 ChatGPT 调用本机 HealthM

Mac 运行 `healthm_mcp.py`，通过标准输入输出接收工具请求。OpenAI 的 Secure MCP Tunnel 客户端主动建立出站连接，无需将 SQLite 文件或本地端口公开到互联网。使用时，请求参数和工具结果会经过 OpenAI 并可能出现在对话里。

## 权限边界

仅用于自己独享的个人组织、个人工作区和专用隧道。这个示例依靠隧道和工作区的访问控制，没有额外的应用账号验证。权限不绑定某一条聊天，任何能调用这条隧道的人都可能读写本人记录。请勿发布或共享已连接的私人插件。团队部署需要额外的鉴权和用户隔离。

工具固定操作本人，不能指定其他成员、运行任意 SQL 或选择数据库路径。使用家庭记录功能请走本地命令行。不要把家人的数据发给本人的插件。

## Mac 端准备

在不含空格的项目目录运行下列命令。第一行会初始化本机数据库。只看模拟报告无需执行这一步。

```sh
python3 healthm.py status
python3 -m venv .bridge/venv
.bridge/venv/bin/python -m pip install -r requirements-mcp.txt
.bridge/venv/bin/python -m unittest discover
```

从 [OpenAI 官方发布页](https://github.com/openai/tunnel-client/releases/latest) 选择匹配 Mac 架构的客户端，核对发布校验值后解压，将可执行文件放在 `.bridge/tunnel-client`。在项目根目录执行 `chmod 700 .bridge/tunnel-client "启动 HealthM.command"`。本项目在 Apple Silicon、Python 3.14 和 tunnel-client 0.0.23 上做过测试。

## 首次连接

1. 在 [Platform 隧道管理](https://platform.openai.com/settings/organization/tunnels) 新建专用隧道。关联自己的个人组织及 ChatGPT 个人工作区。创建需要 Tunnels Read 和 Manage。已有隧道可直接复用。
2. 在 [API Keys](https://platform.openai.com/settings/organization/api-keys) 创建只供该连接使用的运行密钥。选择 Restricted，仅允许 Tunnels 下的 Read 和 Use。不要使用管理员密钥。
3. 在访达双击 **启动 HealthM.command**。按提示输入隧道 ID 和运行密钥。可将隧道编号单独保存在 `.bridge/tunnel-id`，每行只放一个编号，文件里只保留一行。启动器优先使用本机进程环境中的 `CONTROL_PLANE_API_KEY`，其次是 `OPENAI_API_KEY`，都没有时会要求隐藏输入。启动器不会把密钥写进文件。不要将密钥粘贴到聊天、命令行参数或 Git 仓库。
4. 当窗口确认已轮询 OpenAI，打开 [ChatGPT 插件](https://chatgpt.com/plugins)，选择「添加 → 添加自定义 MCP 服务器 → 隧道」。选择同一个隧道并命名为 HealthM。仅在确认没有其他使用者的私人环境中选择「无需身份验证」。阅读风险提示，创建为私人插件并连接。保留写入确认。如果没有隧道选项，请先核对工作区权限。
5. 在普通 ChatGPT 对话里输入 @ 并从菜单选择 HealthM，发送「调用 healthm_ping，只返回原始回执」。确认回复和 Mac 窗口中刚出现的随机码一致。这个检查只读取数据库结构，覆盖保存一个本机测试码到 `.bridge/last-check`，不读写个人记录。

## 日常使用

- 说「查我的档案和最近一次称重」可调用 `healthm_profile`。已有的 `healthm_latest` 也会返回身高、年龄、性别和最近实测。旧体脂估算里的年龄仅代表当初的计算依据。
- 说「按我的档案算昨天的热量缺口」可调用 `healthm_energy`。提供平时活动量或当天包含静息消耗的全天总消耗，并确认饮食是否记全。活动量仅用于本次估算。未确认时，`healthm_diary` 也可查看已记摄入、静息消耗估计和缺少的资料。
- 更新 Mac 上的服务后，如工具列表仍是旧版，在 ChatGPT 插件设置里打开 HealthM，选择「刷新工具」，再在对话中选择 @HealthM。

- 在同一对话发送「这张照片是午饭，先出草稿」「确认记入」「最近一周复盘」。报告工具返回摘要，交互式 HTML 在本地生成。
- 保持 Mac 联网、唤醒、启动窗口打开。按 Control+C 断开。以后只需重启本机程序，不必重复创建插件。
- 要撤销访问，停用插件并在 Platform 撤销专用密钥与隧道。停止隧道不会删除 SQLite 文件。

[OpenAI 私有隧道说明](https://developers.openai.com/api/docs/guides/secure-mcp-tunnels) · [ChatGPT 自定义 MCP 配置](https://developers.openai.com/api/docs/guides/custom-mcp-server)
